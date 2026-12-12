"""Check the immutable image and health gates without a cluster."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "robot"))

from cephadm_fixture import Cluster, upgrade_cluster_healthy  # noqa: E402
from rotation_images import (  # noqa: E402
    ceph_version, check_upgrade_path, inspect_upgrade_image, source_guest,
    upgrade_reference,
)


REFERENCE = "ghcr.io/canonical/ceph@sha256:" + "a" * 64
MANIFEST = {"mediaType": "application/vnd.oci.image.manifest.v1+json"}


class UpgradeImageTests(unittest.TestCase):
    def test_pinned_reference_required(self):
        self.assertEqual(upgrade_reference(REFERENCE), REFERENCE)
        for ref in ("", "ghcr.io/canonical/ceph:squid",
                    REFERENCE.replace("ceph@", "ceph:squid@")):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                upgrade_reference(ref)

    def test_index_is_not_substituted_with_a_platform_digest(self):
        cmd = Mock()
        cmd.run.return_value = json.dumps({
            "mediaType": "application/vnd.oci.image.index.v1+json"})
        with self.assertRaisesRegex(ValueError, "platform manifest digest"):
            inspect_upgrade_image(cmd, REFERENCE, require_label=True)
        cmd.run.assert_called_once()

    def inspect(self, info, require_label=True):
        cmd = Mock()
        cmd.run.side_effect = [json.dumps(MANIFEST), json.dumps(info)]
        labels = inspect_upgrade_image(cmd, REFERENCE,
                                       require_label=require_label)
        for call in cmd.run.call_args_list:
            self.assertEqual(call.args[0][-1], f"docker://{REFERENCE}")
        return labels

    def test_platform_and_digest_must_match(self):
        info = {"Digest": REFERENCE.rpartition("@")[2], "Os": "linux",
                "Architecture": "amd64", "Labels": {"ceph": "True"}}
        self.assertEqual(self.inspect(info), info["Labels"])
        for mismatch, message in (({"Architecture": "arm64"}, "linux/amd64"),
                                  ({"Os": "windows"}, "linux/amd64"),
                                  ({"Digest": "sha256:other"}, "digest")):
            with self.subTest(mismatch=mismatch), self.assertRaisesRegex(
                    ValueError, message):
                self.inspect({**info, **mismatch})

    def test_legacy_source_can_lack_the_target_image_label(self):
        labels = {"org.opencontainers.image.version": "19.2.1"}
        info = {"Digest": REFERENCE.rpartition("@")[2], "Os": "linux",
                "Architecture": "amd64", "Labels": labels}
        self.assertEqual(self.inspect(info, require_label=False), labels)
        self.assertEqual(source_guest(labels), "ubuntu:24.04")
        self.assertEqual(source_guest({"CEPH_REF": "tentacle"}),
                         "ubuntu:26.04")
        with self.assertRaisesRegex(ValueError, "ceph=True"):
            self.inspect(info)

    def test_default_mirror_preserves_digest_without_writing_a_tag(self):
        digest = REFERENCE.rpartition("@")[2]
        destination = f"10.0.0.1:5000/canonical/ceph@{digest}"
        with TemporaryDirectory() as output:
            cluster = Cluster(None, Path(output))
            cluster.ips[cluster.nodes[0]] = "10.0.0.1"
            cluster.cmd = Mock()
            cluster.cmd.run.side_effect = ["", json.dumps({
                "Digest": digest, "Labels": {"ceph": "True"}})]
            self.assertEqual(cluster.mirror_candidate(f"docker://{REFERENCE}"),
                             destination)
            copy, inspect = cluster.cmd.run.call_args_list
            self.assertIn("--preserve-digests", copy.args[0])
            self.assertEqual(copy.args[0][-1], f"docker://{destination}")
            self.assertEqual(inspect.args[0][-1], f"docker://{destination}")

    def test_runtime_versions_prevent_unsupported_upgrades(self):
        squid = ceph_version("ceph version 19.2.7 (build) squid (stable)")
        check_upgrade_path(squid, "20.2.5")
        check_upgrade_path("20.2.3", "20.2.4")
        for source, target in ((squid, "20.2.3"), ("20.2.5", "20.2.4"),
                               ("17.2.9", "20.2.5"), (squid, "21.2.0")):
            with self.subTest(source=source, target=target), self.assertRaises(
                    ValueError):
                check_upgrade_path(source, target)


class UpgradeHealthTests(unittest.TestCase):
    def test_health_requires_full_quorum_osds_and_clean_pgs(self):
        status = {
            "health": {"status": "HEALTH_OK"},
            "quorum_names": ["mon1", "mon2", "mon3"],
            "mgrmap": {"available": True},
            "osdmap": {"num_osds": 3, "num_up_osds": 3, "num_in_osds": 3},
            "pgmap": {"num_pgs": 2, "pgs_by_state": [
                {"count": 1, "state_name": "active+clean"},
                {"count": 1, "state_name": "active+clean+scrubbing+deep"}]},
        }
        self.assertTrue(upgrade_cluster_healthy(status))
        bad_states = (
            {"health": {"status": "HEALTH_WARN"}},
            {"quorum_names": ["mon1", "mon2"]},
            {"mgrmap": {"available": False}},
            {"osdmap": {**status["osdmap"], "num_in_osds": 2}},
            {"pgmap": {"num_pgs": 0}},
            {"pgmap": {"num_pgs": 2, "pgs_by_state": [
                {"count": 2, "state_name": "active+clean+remapped"}]}},
        )
        for bad in bad_states:
            with self.subTest(bad=bad):
                self.assertFalse(upgrade_cluster_healthy({**status, **bad}))
