"""Unit checks of individual Quincy resolver inputs and receipt bindings."""

import copy
from io import BytesIO
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "promotion"))
from quincy_fixture import (ReceiptFixture, edge, fixture,  # noqa: E402
                            publisher_logs, resolver, zip_files)


class ReceiptTests(ReceiptFixture, unittest.TestCase):
    def setUp(self):
        self.reset()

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
        with self.assertRaisesRegex(ValueError,
                                    "inventory archive digest mismatch"):
            self.execute()
        original_digest = self.case["artifact"]["digest"]
        archive = zip_files(self.downloaded)
        self.case["artifact"]["digest"] = resolver.digest(archive)
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            self.execute()
        self.downloaded = None
        self.case["artifact"]["digest"] = original_digest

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
        data = publisher_logs(self.case, 1, artifact_id=7770)
        with ZipFile(BytesIO(data)) as archive:
            stage = resolver.job_log(archive, resolver.STAGE)
        with self.assertRaisesRegex(ValueError, "did not upload"):
            resolver.verify_stage_log(stage, subject, 777)

    def test_other_steps_cannot_supply_the_expected_digest(self):
        header, _ = resolver.run_step(
            "##[group]Run inventory\n##[endgroup]\n"
            "##[group]Run unrelated\n  DIGEST: abc\n##[endgroup]\n",
            "inventory",
        )
        self.assertEqual(header, ["inventory"])

    def test_publisher_failure_and_receipt_tag_mismatch_are_rejected(self):
        self.case["jobs"][1]["conclusion"] = "failure"
        with self.assertRaisesRegex(ValueError, "successful Quincy admit job"):
            self.execute()
        self.case["jobs"][1]["conclusion"] = "success"
        self.case["release"]["target_commitish"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "release receipt"):
            self.execute()


if __name__ == "__main__":
    unittest.main()
