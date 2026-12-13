"""Exercise the resolver with the Squid publisher's release and run formats."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ceph_release as edge  # noqa: E402


REPO = "canonical/ceph-containers"
REGISTRY = "ghcr.io/canonical/ceph"
DIGEST = "sha256:" + "a" * 64
SOURCE = "b" * 40
REVISION = "19.2.3-amd64-20261209T221411219Z"
TAG = "rock/squid/19.2.3/amd64/20261209T221411219Z"
RUN = "48415973105"
RELEASE = {
    "tag_name": TAG,
    "author": {"login": "github-actions[bot]"},
    "draft": False,
    "prerelease": True,
    "target_commitish": SOURCE,
    "published_at": "2026-12-09T22:15:31Z",
    "assets": [
        {"name": name, "size": 1}
        for name in ("packages.tsv", "sbom.spdx.json", "kubectl.txt")
    ],
    "body": (
        f"Image revision: `{REGISTRY}:{REVISION}`\n\n"
        f"Pull by digest: `{REGISTRY}@{DIGEST}`\n\n"
        f"Source: `{SOURCE}` · [Qualification run]"
        f"(https://github.com/{REPO}/actions/runs/{RUN})\n\nAssets: ..."
    ),
}


class SquidAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.release = deepcopy(RELEASE)
        self.tag = {"type": "commit", "sha": SOURCE}
        self.run = {
            "id": int(RUN),
            "run_attempt": 1,
            "status": "completed",
            "path": ".github/workflows/publish_edge.yaml",
            "event": "push",
            "conclusion": "success",
            "head_branch": "stable/squid",
            "head_sha": SOURCE,
            "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO},
        }
        self.pages = [[], [self.release]]
        self.jobs = [{
            "name": "publish_receipt", "status": "completed",
            "conclusion": "success",
            "run_id": int(RUN), "run_attempt": 1, "head_sha": SOURCE,
            "started_at": "2026-12-09T22:15:30Z",
            "completed_at": "2026-12-09T22:15:32Z",
            "steps": [{
                "name": "Publish the inventory as a prerelease (never Latest)",
                "status": "completed", "conclusion": "success",
                "started_at": "2026-12-09T22:15:30Z",
                "completed_at": "2026-12-09T22:15:32Z",
            }],
        }]
        self.registry = Mock(repo=REGISTRY)
        self.reads = []
        self.registry.manifest.side_effect = self.manifest
        self.check = self.registry.config
        self.check.return_value = {
            "os": "linux",
            "architecture": "amd64",
            "config": {
                "Labels": {
                    "ceph": "True",
                    "org.opencontainers.image.version": "19.2.3",
                }
            },
        }

    def manifest(self, ref, optional=False):
        self.reads.append(ref)
        if optional:
            return None
        return DIGEST, next(iter(edge.IMAGE_MEDIA_TYPES))

    def resolve(self):
        return edge.resolve(self.registry, self.api, "squid")

    def api(self, path, paginate=False):
        if path == "releases?per_page=100" and paginate:
            return self.pages
        if path == f"actions/runs/{RUN}/attempts/1":
            return self.run
        jobs_url = f"actions/runs/{RUN}/jobs?filter=all&per_page=100"
        if path == jobs_url and paginate:
            return [{"jobs": self.jobs}]
        if unquote(path) == "git/ref/tags/" + TAG:
            return {"object": self.tag}
        self.fail(f"unexpected GitHub request: {path}")

    def test_subject_is_one_verified_public_admission(self):
        self.assertEqual(
            self.resolve(),
            {
                "image": REGISTRY + "@" + DIGEST,
                "digest": DIGEST,
                "revision": REVISION,
                "source": SOURCE,
                "edge_run": RUN,
                "line": "squid",
                "rook": "v1.19.11",
                "kubernetes": "v1.35.0",
                "state": "qualify",
                "previous": "absent",
            },
        )
        self.assertEqual(
            self.reads,
            [
                "squid-beta-amd64",
                "squid-beta",
                "squid-edge-amd64",
                "squid-edge",
                REVISION,
                DIGEST,
            ],
        )
        self.check.assert_called_once_with(DIGEST)
        self.registry.tag.assert_not_called()

    def test_edge_aliases_and_immutable_revision_must_agree(self):
        for wrong in ("squid-edge", REVISION):

            def manifest(ref, optional=False):
                if ref == wrong:
                    return "sha256:" + "e" * 64, "wrong"
                return self.manifest(ref, optional)

            self.registry.manifest.side_effect = manifest
            with (
                self.subTest(wrong=wrong),
                self.assertRaises(edge.PromotionError),
            ):
                self.resolve()
        self.check.assert_not_called()

    def test_missing_or_invalid_release_is_rejected(self):
        for change in [
            {"tag_name": TAG.replace("squid", "tentacle")},
            {"tag_name": TAG.replace("219Z", "220Z")},
            {"body": RELEASE["body"].replace(DIGEST, "sha256:" + "0" * 64)},
            {"body": RELEASE["body"].replace(REGISTRY, "example.com/a")},
            {"draft": True},
            {"prerelease": False},
            {"published_at": None},
            {"author": {"login": "other"}},
            {"target_commitish": "main"},
            {
                "assets": [
                    *RELEASE["assets"][:2],
                    {"name": "kubectl.txt", "size": 0},
                ]
            },
        ]:
            self.pages = [[dict(RELEASE, **change)]]
            with (
                self.subTest(change=change),
                self.assertRaises(edge.PromotionError),
            ):
                self.resolve()
        self.check.assert_not_called()

    def test_requires_a_successful_canonical_squid_edge_run(self):
        valid_run = self.run
        for change in [
            {"id": 123},
            {"path": ".github/workflows/build_and_test.yaml"},
            {"event": "pull_request"},
            {"conclusion": "failure"},
            {"head_branch": "main"},
            {"head_sha": "c" * 40},
            {"repository": {"full_name": "fork/ceph-containers"}},
            {"head_repository": {"full_name": "fork/ceph-containers"}},
        ]:
            self.run = dict(valid_run, **change)
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(
                    edge.PromotionError, "untrusted edge workflow run"
                ),
            ):
                self.resolve()
        self.check.assert_not_called()

    def test_inventory_git_tag_must_point_to_the_receipted_commit(self):
        for change in ({"type": "tree"}, {"sha": "d" * 40}):
            self.tag = dict(type="commit", sha=SOURCE) | change
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(edge.PromotionError, "inventory tag"),
            ):
                self.resolve()
        self.check.assert_not_called()

    def test_stale_successful_run_with_skipped_receipt_is_rejected(self):
        self.jobs[0]["conclusion"] = "skipped"
        with self.assertRaisesRegex(edge.PromotionError, "did not publish"):
            self.resolve()
        self.check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
