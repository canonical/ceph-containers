"""Check dynamic admission, cross-evidence binding and fail-closed behavior."""

import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ceph_release as edge  # noqa: E402
import quincy_inventory as resolver  # noqa: E402


def fixture(version, stamp, hex_digit, source_digit, run, attempt):
    pinned = "sha256:" + hex_digit * 64
    source = source_digit * 40
    revision = f"{version}-amd64-{stamp}"
    tag = f"rock/quincy/{version}/amd64/{stamp}"
    package = f"{version}-0ubuntu0.22.04.4"
    assets = {
        "kubectl.txt": b"kubectl metadata",
        "sbom.spdx.json": b"SBOM",
        "packages.tsv": (
            f"package\tversion\tarchitecture\nceph-common\t{package}\tamd64\n"
        ).encode(),
    }
    body = (
        f"Image revision: `{resolver.IMAGE_REPO}:{revision}`\n\n"
        f"Pull by digest: `{resolver.IMAGE_REPO}@{pinned}`\n\n"
        "Built on Ubuntu 22.04 (Jammy) for `linux/amd64`; "
        f"installed `ceph-common` version: `{package}`.\n\n"
        f"Source: [{source}](https://github.com/{resolver.REPO}/commit/"
        f"{source}) · "
        f"[Qualification run](https://github.com/{resolver.REPO}/actions/"
        f"runs/{run}/attempts/{attempt})\n\n"
        "Assets from the tested digest: SPDX SBOM, Ubuntu package inventory "
        "and kubectl binary/build metadata.\n"
    )
    release = {
        "tag_name": tag,
        "target_commitish": source,
        "draft": False,
        "prerelease": True,
        "author": {"login": "github-actions[bot]"},
        "published_at": "2026-12-12T10:00:00Z",
        "body": body,
        "assets": [
            {
                "name": n,
                "state": "uploaded",
                "size": len(data),
                "digest": resolver.digest(data),
            }
            for n, data in assets.items()
        ],
    }
    run_data = {
        "id": run,
        "run_attempt": attempt,
        "path": ".github/workflows/publish_edge.yaml",
        "head_branch": "stable/quincy",
        "head_sha": source,
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "head_repository": {"full_name": resolver.REPO},
        "repository": {"full_name": resolver.REPO},
    }
    jobs = [
        {"name": n, "status": "completed", "conclusion": "success"}
        for n in (
            "Stage and qualify a permanent Quincy revision",
            "admit",
            "publish_receipt",
        )
    ]
    artifact = {
        "id": 777,
        "name": f"inventory-{revision}",
        "expired": False,
        "workflow_run": {"id": run},
    }
    return dict(
        pinned=pinned,
        source=source,
        revision=revision,
        tag=tag,
        version=version,
        package=package,
        run=run,
        attempt=attempt,
        assets=assets,
        release=release,
        run_data=run_data,
        jobs=jobs,
        artifact=artifact,
    )


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture("17.2.9", "20261212T093654718Z", "a", "b", 100, 1)
        self.downloaded = None
        self.manifests = []
        self.api_paths = []
        self.actual_command = resolver.command
        self.registry = Mock(repo=resolver.IMAGE_REPO)
        self.registry.manifest.side_effect = self.manifest

    def manifest(self, ref, optional=False):
        self.manifests.append(ref)
        if optional:
            return None
        return self.case["pinned"], next(iter(edge.IMAGE_MEDIA_TYPES))

    def api(self, path, paginate=False):
        self.api_paths.append((path, paginate))
        c = self.case
        responses = {
            "releases?per_page=100": [[c["release"]]],
            "git/ref/tags/" + c["tag"].replace("/", "%2F"): {
                "object": {"type": "commit", "sha": c["source"]}
            },
            f"actions/runs/{c['run']}/attempts/{c['attempt']}": c["run_data"],
            (
                f"actions/runs/{c['run']}/attempts/"
                f"{c['attempt']}/jobs?per_page=100"
            ): [{"jobs": c["jobs"]}],
            f"actions/runs/{c['run']}/artifacts?per_page=100": [
                {"artifacts": [c["artifact"]]}
            ],
        }
        return responses[path]

    def command(self, *args, **kwargs):
        c = self.case
        if args[0] == "bash":
            return self.actual_command(*args, **kwargs)
        if args[:3] == ("gh", "run", "view"):
            assert args[args.index("--attempt") + 1] == str(c["attempt"])
            return (
                f"Inventory the tested image DIGEST: {c['pinned']}\n"
                f"Prepare inventory release DIGEST: {c['pinned']}\n"
                "Hand inventory to the publisher Artifact "
                f"inventory-{c['revision']}.zip successfully finalized. "
                "Artifact ID 777\n"
            ).encode()
        if args[:3] in (
            ("gh", "release", "download"),
            ("gh", "run", "download"),
        ):
            target = Path(args[args.index("--dir") + 1])
            files = (
                c["assets"]
                if args[1] == "release" or self.downloaded is None
                else self.downloaded
            )
            for name, data in files.items():
                (target / name).write_bytes(data)
            return b""
        raise AssertionError(args)

    def execute(self):
        labels = {
            "ceph": "True",
            "org.opencontainers.image.version": self.case["version"],
        }
        self.registry.config.return_value = {
            "os": "linux",
            "architecture": "amd64",
            "config": {"Labels": labels},
        }
        with patch.object(resolver, "command", side_effect=self.command):
            return edge.resolve(self.registry, self.api, "quincy")

    def test_two_revisions_use_their_own_digest_source_run_and_attempt(self):
        for case in (
            self.case,
            fixture("17.2.10", "20270101T123456789Z", "c", "d", 200, 2),
        ):
            with self.subTest(version=case["version"]):
                self.case = case
                self.manifests.clear()
                self.api_paths.clear()
                subject = self.execute()
                self.assertEqual(subject["digest"], case["pinned"])
                self.assertEqual(subject["source"], case["source"])
                self.assertEqual(subject["edge_run"], str(case["run"]))
                self.assertEqual(subject["edge_attempt"], str(case["attempt"]))
                self.assertEqual(
                    subject["image"],
                    resolver.IMAGE_REPO + "@" + case["pinned"],
                )
                self.assertEqual(
                    self.manifests,
                    [
                        "quincy-beta",
                        "quincy-edge",
                        case["revision"],
                        case["pinned"],
                    ],
                )
                self.assertIn(
                    (
                        f"actions/runs/{case['run']}/attempts/"
                        f"{case['attempt']}",
                        False,
                    ),
                    self.api_paths,
                )

    def test_wrong_attempt_or_digest_and_changed_inventory_fail_closed(self):
        self.execute()
        self.case["run_data"]["run_attempt"] = 2
        with self.assertRaisesRegex(ValueError, "attempt"):
            self.execute()
        self.registry.tag.assert_not_called()
        self.case["run_data"]["run_attempt"] = 1
        self.downloaded = copy.deepcopy(self.case["assets"])
        self.downloaded["packages.tsv"] = b"tampered"
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            self.execute()
        self.downloaded = None

        def wrong(ref, optional=False):
            if ref == self.case["revision"]:
                return "sha256:" + "f" * 64, "wrong"
            return self.manifest(ref, optional)

        self.registry.manifest.side_effect = wrong
        with self.assertRaisesRegex(edge.PromotionError, "revision digest"):
            self.execute()

    def test_receipt_and_package_disagreement_are_rejected(self):
        self.case["release"]["body"] = self.case["release"]["body"].replace(
            "17.2.9-0ubuntu0", "17.2.8-0ubuntu0"
        )
        with self.assertRaisesRegex(ValueError, "package version"):
            self.execute()

    def test_artifact_must_be_uploaded_in_selected_attempt(self):
        subject = resolver.verify_receipt(
            self.case["release"], self.case["pinned"]
        )
        log = (
            f"Inventory the tested image DIGEST: {subject['digest']}\n"
            f"Prepare inventory release DIGEST: {subject['digest']}\n"
            "Hand inventory to the publisher Artifact "
            f"inventory-{subject['revision']}.zip successfully finalized. "
            "Artifact ID 778\n"
        )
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
