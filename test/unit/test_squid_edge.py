"""Exercise the resolver with the Squid publisher's release and run formats."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import call, patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import squid_edge as edge  # noqa: E402


REPO = "canonical/ceph-containers"
REGISTRY = "ghcr.io/canonical/ceph"
DIGEST = "sha256:" + "a" * 64
SOURCE = "b" * 40
REVISION = "19.2.3-amd64-20261209T221411219Z"
TAG = "rock/squid/19.2.3/amd64/20261209T221411219Z"
RUN = "48415973105"
RELEASE = {
    "tag_name": TAG, "author": {"login": "github-actions[bot]"},
    "draft": False, "prerelease": True, "target_commitish": SOURCE,
    "published_at": "2026-12-09T22:15:31Z",
    "assets": [{"name": name, "size": 1} for name in
               ("packages.tsv", "sbom.spdx.json", "kubectl.txt")],
    "body": (f"Image revision: `{REGISTRY}:{REVISION}`\n\n"
             f"Pull by digest: `{REGISTRY}@{DIGEST}`\n\n"
             f"Source: `{SOURCE}` · [Qualification run]"
             f"(https://github.com/{REPO}/actions/runs/{RUN})\n\nAssets: ..."),
}


class SquidAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.release = deepcopy(RELEASE)
        self.tag = {"type": "commit", "sha": SOURCE}
        self.run = {
            "id": int(RUN), "path": ".github/workflows/publish_edge.yaml",
            "event": "push", "conclusion": "success",
            "head_branch": "stable/squid", "head_sha": SOURCE,
            "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO},
        }
        self.pages = [[], [self.release]]
        self.jobs = [{"name": "publish_receipt", "conclusion": "success"}]
        self.enter_patch("github", side_effect=self.api)
        self.manifest = self.enter_patch("manifest", return_value=DIGEST)
        self.check = self.enter_patch("check_image", return_value="19.2.3")

    def enter_patch(self, name, **kwargs):
        patcher = patch.object(edge, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def api(self, path, paginate=False):
        if path == "releases?per_page=100" and paginate:
            return self.pages
        if path == "actions/runs/" + RUN:
            return self.run
        if path == f"actions/runs/{RUN}/jobs?per_page=100" and paginate:
            return [{"jobs": self.jobs}]
        if unquote(path) == "git/ref/tags/" + TAG:
            return {"object": self.tag}
        self.fail(f"unexpected GitHub request: {path}")

    def test_subject_is_one_verified_public_admission(self):
        self.assertEqual(edge.resolve(), {
            "image": REGISTRY + "@" + DIGEST, "digest": DIGEST,
            "revision": REVISION, "source": SOURCE,
            "edge_run": RUN, "receipt": TAG,
        })
        self.assertEqual(self.manifest.call_args_list, [
            call(REGISTRY + ":squid-edge-amd64"),
            call(REGISTRY + ":squid-edge"), call(REGISTRY + ":" + REVISION)])
        self.check.assert_called_once_with(REGISTRY + "@" + DIGEST)

    def test_edge_aliases_and_immutable_revision_must_agree(self):
        wrong = "sha256:" + "e" * 64
        for reads in ([DIGEST, wrong], [DIGEST, DIGEST, wrong]):
            with self.subTest(reads=reads), self.assertRaises(ValueError):
                self.manifest.side_effect = reads
                edge.resolve()
        self.check.assert_not_called()

    def test_missing_or_invalid_release_is_rejected(self):
        for change in [
                {"tag_name": TAG.replace("squid", "tentacle")},
                {"tag_name": TAG.replace("219Z", "220Z")},
                {"body": RELEASE["body"].replace(DIGEST, "sha256:" + "0"*64)},
                {"body": RELEASE["body"].replace(REGISTRY, "example.com/a")},
                {"draft": True}, {"prerelease": False}, {"published_at": None},
                {"author": {"login": "other"}}, {"target_commitish": "main"},
                {"assets": [*RELEASE["assets"][:2],
                            {"name": "kubectl.txt", "size": 0}]}]:
            self.pages = [[dict(RELEASE, **change)]]
            with self.subTest(change=change), self.assertRaises(ValueError):
                edge.resolve()
        self.check.assert_not_called()

    def test_requires_a_successful_canonical_squid_edge_run(self):
        valid_run = self.run
        for change in [
                {"id": 123}, {"path": ".github/workflows/build_and_test.yaml"},
                {"event": "pull_request"}, {"conclusion": "failure"},
                {"head_branch": "main"}, {"head_sha": "c" * 40},
                {"repository": {"full_name": "fork/ceph-containers"}},
                {"head_repository": {"full_name": "fork/ceph-containers"}}]:
            self.run = dict(valid_run, **change)
            with self.subTest(change=change), self.assertRaisesRegex(
                    ValueError, "untrusted Squid edge workflow run"):
                edge.resolve()
        self.check.assert_not_called()

    def test_inventory_git_tag_must_point_to_the_receipted_commit(self):
        for change in ({"type": "tree"}, {"sha": "d" * 40}):
            self.tag = dict(type="commit", sha=SOURCE) | change
            with self.subTest(change=change), self.assertRaisesRegex(
                    ValueError, "inventory tag"):
                edge.resolve()
        self.check.assert_not_called()

    def test_stale_successful_run_with_skipped_receipt_is_rejected(self):
        self.jobs[0]["conclusion"] = "skipped"
        with self.assertRaisesRegex(ValueError, "did not publish"):
            edge.resolve()
        self.check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
