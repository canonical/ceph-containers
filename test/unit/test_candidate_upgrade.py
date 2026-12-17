"""Unit tests for Candidate upgrade input and status validation."""
import argparse
import importlib.util
import json
from pathlib import Path
import unittest


FIXTURE = Path(__file__).resolve().parents[1] / "robot/cephadm_fixture.py"
SPEC = importlib.util.spec_from_file_location("cephadm_fixture", FIXTURE)
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)


DIGEST = "sha256:" + "a" * 64
PUBLIC = f"ghcr.io/canonical/ceph@{DIGEST}"
MIRROR = f"10.0.0.1:5000/canonical/ceph@{DIGEST}"


class CandidateUpgradeHelpersTests(unittest.TestCase):
    def test_beta_target_requires_an_exact_pinned_canonical_reference(self):
        self.assertEqual(fixture.beta_target_digest(PUBLIC), DIGEST)
        for reference in ("ghcr.io/canonical/ceph:tentacle-beta",
                          f"ghcr.io/canonical/ceph:tentacle-beta@{DIGEST}",
                          f"ghcr.io/other/ceph@{DIGEST}"):
            with self.subTest(reference=reference), \
                    self.assertRaises(ValueError):
                fixture.beta_target_digest(reference)
        with self.assertRaises(argparse.ArgumentTypeError):
            fixture.beta_target_digest("ghcr.io/canonical/ceph@sha256:short")

    def test_tentacle_idle_response_is_exact(self):
        self.assertFalse(fixture.upgrade_in_progress(
            "There are no upgrades in progress currently.\n", MIRROR))
        with self.assertRaises(ValueError):
            fixture.upgrade_in_progress("upgrade status unavailable", MIRROR)

    def test_upgrade_status_reports_idle_or_progress_on_the_mirror(self):
        idle = {"in_progress": False, "is_paused": False, "message": "",
                "target_image": None}
        self.assertFalse(fixture.upgrade_in_progress(
            json.dumps(idle), MIRROR))
        rolling = dict(idle, in_progress=True, target_image=MIRROR,
                       message="Currently upgrading mgr daemons")
        self.assertTrue(fixture.upgrade_in_progress(
            json.dumps(rolling), MIRROR))

    def test_upgrade_status_refuses_failures_or_unexpected_targets(self):
        rolling = {"in_progress": True, "is_paused": False, "message": "",
                   "target_image": MIRROR}
        for status, error in (
                (dict(rolling, is_paused=True), "paused"),
                (dict(rolling, message="Error: UPGRADE_FAILED_PULL"),
                 "failed"),
                (dict(rolling, target_image=PUBLIC), "unexpected target"),
                (dict(rolling, in_progress="false"), "Invalid"),
                ({"in_progress": False}, "Invalid")):
            with self.subTest(status=status), \
                    self.assertRaisesRegex(ValueError, error):
                fixture.upgrade_in_progress(json.dumps(status), MIRROR)
