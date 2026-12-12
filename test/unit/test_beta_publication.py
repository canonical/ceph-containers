"""Exercise the shared publication boundary without any network access."""

from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
loader = SourceFileLoader("publisher", str(SCRIPTS / "promote-beta"))
writer = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(writer)

DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
LINES = {
    "quincy": ("17.2.9", ["quincy-beta"]),
    "squid": ("19.2.3", ["squid-beta-amd64", "squid-beta"]),
    "tentacle": ("20.2.4", ["tentacle-beta-amd64", "tentacle-beta"]),
}


class PublicationTests(unittest.TestCase):
    def prepare(self, line):
        version, aliases = LINES[line]
        self.subject = {
            "line": line, "image": f"{writer.IMAGE_REPO}@{DIGEST}",
            "revision": f"{version}-amd64-20261212T093654718Z",
            "source": "d" * 40, "digest": DIGEST, "edge_run": "123",
            "previous": "absent", "state": "qualify",
        }
        self.tags = {name.replace("-beta", "-edge"): DIGEST
                     for name in aliases}
        self.tags[self.subject["revision"]] = DIGEST
        self.registry = Mock(repo=writer.IMAGE_REPO)
        self.registry.manifest.side_effect = self.manifest
        self.registry.tag.side_effect = self.write

    def manifest(self, ref, optional=False):
        if optional and ref not in self.tags:
            return None
        return self.tags[ref], "application/vnd.oci.image.manifest.v1+json"

    def write(self, digest, alias):
        self.tags[alias] = digest

    def publish(self, cephadm="success", rook="success"):
        with patch.object(writer, "verify_receipt",
                          return_value={"digest": DIGEST}):
            return writer.publish(self.registry, Mock(), self.subject,
                                  cephadm, rook)

    def test_writes_and_verifies_exact_aliases_on_each_line(self):
        for line, (_, aliases) in LINES.items():
            with self.subTest(line=line):
                self.prepare(line)
                result = self.publish()
                self.assertEqual(result["aliases"], aliases)
                self.assertTrue(result["verified"])
                self.assertEqual(self.publish(), result)
                self.assertEqual([c.args for c in
                                  self.registry.tag.call_args_list],
                                 [(DIGEST, name) for name in aliases])

    def test_stale_edge_and_beta_fail_closed_for_each_line(self):
        for line in LINES:
            for channel in ("edge", "beta"):
                with self.subTest(line=line, channel=channel):
                    self.prepare(line)
                    self.tags[f"{line}-{channel}"] = OTHER
                    with self.assertRaises(writer.PromotionError):
                        self.publish()
                    self.registry.tag.assert_not_called()

    def test_rejects_cross_line_receipt_and_mismatched_image(self):
        for key, value in (("line", "squid"), ("image", "other"),
                           ("state", "no-change"), ("line", "latest")):
            with self.subTest(key=key, value=value):
                self.prepare("quincy")
                self.subject[key] = value
                with self.assertRaises(writer.PromotionError):
                    self.publish()
                self.registry.tag.assert_not_called()

    def test_only_main_and_an_explicit_dispatch_can_publish_quincy(self):
        self.prepare("quincy")
        env = {
            "GITHUB_REPOSITORY": writer.GITHUB_REPO,
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "LINE": "quincy", "SUBJECT": json.dumps(self.subject),
            "CEPHADM_RESULT": "success", "ROOK_RESULT": "success",
            "GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "123",
            "GITHUB_RUN_ATTEMPT": "2", "GITHUB_STEP_SUMMARY": "summary",
        }
        for key, value in (("GITHUB_REF", "refs/heads/stable/quincy"),
                           ("GITHUB_REPOSITORY", "other/ceph-containers"),
                           ("GITHUB_EVENT_NAME", "schedule"),
                           ("GITHUB_EVENT_NAME", "pull_request"),
                           ("LINE", "squid")):
            with patch.dict(os.environ, env | {key: value}), \
                    self.assertRaises(writer.PromotionError):
                writer.main()
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, env), \
                patch.object(writer, "github", Mock()), \
                patch.object(writer, "verify_receipt", return_value={}), \
                patch.object(writer, "Registry", return_value=self.registry):
            cwd = os.getcwd()
            try:
                os.chdir(directory)
                writer.main()
                proof = json.loads(Path("publication.json").read_text())
            finally:
                os.chdir(cwd)
        self.assertEqual(proof["aliases"], ["quincy-beta"])
        self.assertEqual(proof["digest"], DIGEST)
        self.assertEqual(proof["workflow_sha"], env["GITHUB_SHA"])
        self.assertEqual((proof["run_id"], proof["attempt"]), ("123", "2"))
        self.assertTrue(proof["verified"])
