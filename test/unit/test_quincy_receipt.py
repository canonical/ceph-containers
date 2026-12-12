"""Check dynamic admission, cross-evidence binding and fail-closed behavior."""
import copy
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
loader = importlib.machinery.SourceFileLoader("quincy_receipt", str(ROOT / "scripts/verify-quincy-receipt"))
spec = importlib.util.spec_from_loader(loader.name, loader)
resolver = importlib.util.module_from_spec(spec)
loader.exec_module(resolver)


def fixture(version, stamp, hex_digit, source_digit, run, attempt):
    pinned = "sha256:" + hex_digit * 64
    source = source_digit * 40
    revision = f"{version}-amd64-{stamp}"
    tag = f"rock/quincy/{version}/amd64/{stamp}"
    package = f"{version}-0ubuntu0.22.04.4"
    assets = {"kubectl.txt": b"kubectl metadata", "sbom.spdx.json": b"SBOM",
              "packages.tsv": f"package\tversion\tarchitecture\nceph-common\t{package}\tamd64\n".encode()}
    body = (f"Image revision: `{resolver.IMAGE_REPO}:{revision}`\n\n"
            f"Pull by digest: `{resolver.IMAGE_REPO}@{pinned}`\n\n"
            f"Built on Ubuntu 22.04 (Jammy) for `linux/amd64`; installed `ceph-common` version: `{package}`.\n\n"
            f"Source: [{source}](https://github.com/{resolver.REPO}/commit/{source}) · "
            f"[Qualification run](https://github.com/{resolver.REPO}/actions/runs/{run}/attempts/{attempt})\n\n"
            "Assets from the tested digest: SPDX SBOM, Ubuntu package inventory and kubectl binary/build metadata.\n")
    release = {"tag_name": tag, "target_commitish": source, "draft": False, "prerelease": True,
               "author": {"login": "github-actions[bot]"}, "published_at": "2026-12-12T10:00:00Z", "body": body,
               "assets": [{"name": n, "state": "uploaded", "size": len(data), "digest": resolver.digest(data)}
                          for n, data in assets.items()]}
    run_data = {"id": run, "run_attempt": attempt, "path": ".github/workflows/publish_edge.yaml",
                "head_branch": "stable/quincy", "head_sha": source, "event": "push", "status": "completed",
                "conclusion": "success", "head_repository": {"full_name": resolver.REPO},
                "repository": {"full_name": resolver.REPO}}
    jobs = [{"name": n, "status": "completed", "conclusion": "success"} for n in
            ("Stage and qualify a permanent Quincy revision", "admit", "publish_receipt")]
    artifact = {"id": 777, "name": f"inventory-{revision}", "expired": False, "workflow_run": {"id": run}}
    return dict(pinned=pinned, source=source, revision=revision, tag=tag, version=version,
                package=package, run=run, attempt=attempt, assets=assets, release=release,
                run_data=run_data, jobs=jobs, artifact=artifact)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture("17.2.9", "20261212T093654718Z", "a", "b", 100, 1)
        self.downloaded = None
        self.manifests = []
        self.api_paths = []
        self.actual_command = resolver.command
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "evidence"

    def manifest(self, ref):
        self.manifests.append(ref)
        return self.case["pinned"]

    def api(self, path, pages=False):
        self.api_paths.append((path, pages))
        c = self.case
        responses = {"releases?per_page=100": [[c["release"]]],
                     "git/ref/tags/" + c["tag"].replace("/", "%2F"): {"object": {"type": "commit", "sha": c["source"]}},
                     f"actions/runs/{c['run']}/attempts/{c['attempt']}": c["run_data"],
                     f"actions/runs/{c['run']}/attempts/{c['attempt']}/jobs?per_page=100": [{"jobs": c["jobs"]}],
                     f"actions/runs/{c['run']}/artifacts?per_page=100": [{"artifacts": [c["artifact"]]}]}
        return responses[path]

    def command(self, *args, **kwargs):
        c = self.case
        if args[:2] == ("bash", "scripts/quincy-version"):
            return self.actual_command(*args, **kwargs)
        if args[:2] == ("crane", "config"):
            return json.dumps({"os": "linux", "architecture": "amd64", "config": {"Labels": {
                "ceph": "True", "org.opencontainers.image.version": c["version"]}}}).encode()
        if args[:3] == ("gh", "run", "view"):
            assert args[args.index("--attempt") + 1] == str(c["attempt"])
            return (f"Inventory the tested image DIGEST: {c['pinned']}\n"
                    f"Prepare inventory release DIGEST: {c['pinned']}\n"
                    f"Hand inventory to the publisher Artifact inventory-{c['revision']}.zip successfully finalized. Artifact ID 777\n").encode()
        if args[:3] in (("gh", "release", "download"), ("gh", "run", "download")):
            target = Path(args[args.index("--dir") + 1])
            files = c["assets"] if args[1] == "release" or self.downloaded is None else self.downloaded
            for name, data in files.items():
                (target / name).write_bytes(data)
            return b""
        raise AssertionError(args)

    def execute(self):
        with patch.object(resolver, "manifest", side_effect=self.manifest), \
             patch.object(resolver, "api", side_effect=self.api), \
             patch.object(resolver, "command", side_effect=self.command):
            resolver.resolve(self.out)

    def test_two_revisions_use_their_own_digest_source_run_and_attempt(self):
        for case in (self.case, fixture("17.2.10", "20270101T123456789Z", "c", "d", 200, 2)):
            with self.subTest(version=case["version"]):
                self.case = case
                self.manifests.clear()
                self.api_paths.clear()
                self.execute()
                subject = json.loads((self.out / "subject.json").read_text())
                self.assertEqual(subject["digest"], case["pinned"])
                self.assertEqual(subject["source"], case["source"])
                self.assertEqual(subject["run"], str(case["run"]))
                self.assertEqual(subject["attempt"], str(case["attempt"]))
                self.assertEqual((self.out / "image").read_text().strip(), resolver.IMAGE_REPO + "@" + case["pinned"])
                self.assertEqual(self.manifests, [resolver.IMAGE_REPO + ":quincy-edge",
                                                 resolver.IMAGE_REPO + "@" + case["pinned"],
                                                 resolver.IMAGE_REPO + ":" + case["revision"]])
                self.assertIn((f"actions/runs/{case['run']}/attempts/{case['attempt']}", False), self.api_paths)

    def test_wrong_attempt_or_digest_and_changed_inventory_fail_closed(self):
        self.execute()
        self.case["run_data"]["run_attempt"] = 2
        with self.assertRaisesRegex(ValueError, "attempt"):
            self.execute()
        self.assertFalse((self.out / "image").exists())
        self.case["run_data"]["run_attempt"] = 1
        self.downloaded = copy.deepcopy(self.case["assets"])
        self.downloaded["packages.tsv"] = b"tampered"
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            self.execute()
        self.downloaded = None
        original = self.manifest
        def wrong_revision(ref):
            return "sha256:" + "f" * 64 if ref.endswith(self.case["revision"]) else original(ref)
        with patch.object(self, "manifest", side_effect=wrong_revision), self.assertRaisesRegex(ValueError, "revision manifest"):
            self.execute()

    def test_receipt_and_package_disagreement_are_rejected(self):
        self.case["release"]["body"] = self.case["release"]["body"].replace("17.2.9-0ubuntu0", "17.2.8-0ubuntu0")
        with self.assertRaisesRegex(ValueError, "package version"):
            self.execute()

    def test_manifest_is_hashed_and_multi_platform_indexes_are_rejected(self):
        raw = b'{"mediaType":"application/vnd.oci.image.manifest.v1+json"}'
        with patch.object(resolver, "command", return_value=raw) as crane:
            self.assertEqual(resolver.manifest("example"), resolver.digest(raw))
            crane.assert_called_once_with("crane", "manifest", "example")
        with patch.object(resolver, "command", return_value=b'{"mediaType":"application/vnd.oci.image.index.v1+json"}'):
            with self.assertRaisesRegex(ValueError, "single-platform"):
                resolver.manifest("example")

    def test_artifact_must_be_uploaded_in_selected_attempt(self):
        subject = resolver.verify_receipt(self.case["release"], self.case["pinned"])
        log = (f"Inventory the tested image DIGEST: {subject['digest']}\n"
               f"Prepare inventory release DIGEST: {subject['digest']}\n"
               f"Hand inventory to the publisher Artifact inventory-{subject['revision']}.zip successfully finalized. Artifact ID 778\n")
        with self.assertRaisesRegex(ValueError, "did not upload"):
            resolver.verify_logs(log, subject, 777)

    def test_publisher_failure_and_receipt_tag_mismatch_are_rejected(self):
        self.case["jobs"][1]["conclusion"] = "failure"
        with self.assertRaisesRegex(ValueError, "jobs"):
            self.execute()
        self.case["jobs"][1]["conclusion"] = "success"
        self.case["release"]["target_commitish"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "release receipt"):
            self.execute()


if __name__ == "__main__":
    unittest.main()
