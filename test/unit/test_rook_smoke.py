import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rook_crash_access  # noqa: E402
import rook_smoke  # noqa: E402


def manifest_ref(raw):
    return "ghcr.io/canonical/ceph@sha256:" + hashlib.sha256(raw).hexdigest()


class RookImageTests(unittest.TestCase):
    def test_only_accepts_canonical_digest_references(self):
        image = manifest_ref(b"example")
        for invalid in ("ghcr.io/canonical/ceph:tentacle-edge",
                        image.replace("canonical", "other"), image[:-1],
                        image.replace("@", ":tentacle-edge@"), image + "\n"):
            with self.subTest(image=invalid), self.assertRaises(ValueError):
                rook_smoke.check_image(invalid)

    def test_checks_single_manifest_bytes_before_config_lookup(self):
        raw = b'{"mediaType":"application/vnd.oci.image.index.v1+json"}'
        for image in (manifest_ref(raw), manifest_ref(b"other")):
            with self.subTest(image=image), patch(
                    "subprocess.check_output", return_value=raw) as crane:
                with self.assertRaises(ValueError):
                    rook_smoke.check_image(image)
                crane.assert_called_once_with(
                    ["crane", "manifest", image], timeout=60)

    def test_legacy_versions_are_bound_to_their_release(self):
        raw = b'{"mediaType":"application/vnd.oci.image.manifest.v1+json"}'
        for line, version in [("squid", "19.2.3"), ("quincy", "17.2.9")]:
            config = {"os": "linux", "architecture": "amd64", "config": {
                "Labels": {"org.opencontainers.image.version": version,
                           "ceph": "True"}}}
            with self.subTest(line=line), patch(
                    "subprocess.check_output",
                    side_effect=[raw, json.dumps(config)] * 2):
                image = manifest_ref(raw)
                self.assertEqual(rook_smoke.check_image(image, line), version)
                with self.assertRaises(ValueError):
                    rook_smoke.check_image(image, "tentacle")

    def test_checks_platform_and_supported_ceph_version(self):
        raw = b'{"mediaType":"application/vnd.oci.image.manifest.v1+json"}'
        image = manifest_ref(raw)
        for platform, version, valid in [
                ("amd64", "20.2.1", True), ("amd64", "20.2.10", True),
                ("arm64", "20.2.1", False), ("amd64", "20.2.0", False),
                ("amd64", "19.2.6", False), ("amd64", "20.2.1-rc1", False)]:
            config = {"os": "linux", "architecture": platform, "config": {
                "Labels": {"org.opencontainers.image.version": version,
                           "ceph": "True"}}}
            with self.subTest(platform=platform, version=version), patch(
                    "subprocess.check_output",
                    side_effect=[raw, json.dumps(config)]) as crane:
                if valid:
                    self.assertEqual(rook_smoke.check_image(image), version)
                else:
                    with self.assertRaises(ValueError):
                        rook_smoke.check_image(image)
                crane.assert_called_with(["crane", "config", image],
                                         timeout=60)


class RookWorkloadTests(unittest.TestCase):
    def setUp(self):
        self.image = manifest_ref(b"example")
        self.pods = {"items": []}
        for index, app in enumerate([*rook_smoke.CONTAINERS, "rook-ceph-osd"]):
            container = rook_smoke.CONTAINERS[app]
            status = {"name": container, "state": {"running": {}},
                      "ready": True, "imageID": self.image}
            self.pods["items"].append({
                "metadata": {"name": f"{app}-{index}", "labels": {"app": app}},
                "spec": {"containers": [{"name": container,
                                         "image": self.image}]},
                "status": {"containerStatuses": [status]},
            })

    def test_records_pod_and_running_digest_for_each_role(self):
        pod = self.pods["items"][0]
        image_id = "docker-pullable://" + self.image
        pod["status"]["containerStatuses"][0]["imageID"] = image_id
        results = rook_smoke.check_pods(self.image, self.pods)
        self.assertEqual(len(results), 5)
        self.assertEqual(results[0]["imageID"], image_id)
        self.assertEqual(results[0]["pod"], pod["metadata"]["name"])

    def test_rejects_wrong_running_image_even_if_pod_requests_pin(self):
        status = self.pods["items"][-1]["status"]["containerStatuses"][0]
        for wrong in ("", manifest_ref(b"other"), self.image.split("@")[1]):
            status["imageID"] = wrong
            with self.subTest(image_id=wrong), self.assertRaises(ValueError):
                rook_smoke.check_pods(self.image, self.pods)

    def test_rejects_tag_even_if_it_currently_matches_the_pin(self):
        spec = self.pods["items"][1]["spec"]["containers"][0]
        spec["image"] = "ghcr.io/canonical/ceph:tentacle-edge"
        with self.assertRaises(ValueError):
            rook_smoke.check_pods(self.image, self.pods)

    def test_missing_or_unready_osd_cannot_pass(self):
        osd = self.pods["items"][-1]
        osd["status"]["containerStatuses"][0]["ready"] = False
        with self.assertRaises(ValueError):
            rook_smoke.check_pods(self.image, self.pods)
        self.pods["items"].pop()
        with self.assertRaises(ValueError):
            rook_smoke.check_pods(self.image, self.pods)


class DirectoryMetadataTests(unittest.TestCase):
    def test_reports_directory_owner_and_mode(self):
        directory = Path(__file__).parent
        meta = directory.stat()
        result = rook_crash_access.directory(directory)
        self.assertTrue(result["directory"])
        self.assertEqual(result["uid"], meta.st_uid)
        self.assertEqual(result["gid"], meta.st_gid)
        self.assertEqual(result["mode"], f"{meta.st_mode & 0o7777:04o}")

    def test_missing_path_has_no_invented_owner(self):
        missing = Path(__file__) / "not-a-directory"
        result = rook_crash_access.directory(missing)
        self.assertFalse(result["directory"])
        self.assertFalse(result["search"])
        self.assertIn("error", result)
        self.assertNotIn("uid", result)


class RookHealthTests(unittest.TestCase):
    def test_classifies_recovery_warnings_as_pending(self):
        health = {"status": "HEALTH_WARN", "mutes": [], "checks": {
            "PG_AVAILABILITY": {"severity": "HEALTH_WARN", "muted": False},
            "PG_DEGRADED": {"severity": "HEALTH_WARN", "muted": False},
        }}
        self.assertEqual(rook_smoke.pending_health_checks(health),
                         ["PG_AVAILABILITY", "PG_DEGRADED"])

    def test_allows_only_warning_severity_for_permitted_checks(self):
        for code, muted in [("PG_AVAILABILITY", False),
                            ("AUTH_INSECURE_KEYS_ALLOWED", True)]:
            health = {
                "status": "HEALTH_OK" if muted else "HEALTH_ERR",
                "mutes": [{"code": code}] if muted else [],
                "checks": {code: {"severity": "HEALTH_ERR", "muted": muted}},
            }
            with self.subTest(code=code), self.assertRaisesRegex(
                    ValueError, code):
                rook_smoke.pending_health_checks(health)

    def test_refuses_unexplained_health_warning(self):
        health = {"status": "HEALTH_WARN", "mutes": [], "checks": {}}
        with self.assertRaisesRegex(ValueError, "Unexpected Ceph health"):
            rook_smoke.pending_health_checks(health)

    def test_crash_health_codes_fail_even_when_muted(self):
        for code in ("RECENT_CRASH", "RECENT_MGR_MODULE_CRASH",
                     "MGR_MODULE_ERROR"):
            health = {
                "status": "HEALTH_OK", "mutes": [{"code": code}],
                "checks": {code: {"severity": "HEALTH_WARN", "muted": True}},
            }
            with self.subTest(code=code), self.assertRaisesRegex(
                    ValueError, code):
                rook_smoke.pending_health_checks(health)

    def test_crash_evidence_omits_raw_crash_data(self):
        reports = [{"crash_id": "report", "entity_name": "mgr.a",
                    "mgr_module": "dashboard", "backtrace": ["raw"]}]
        with patch.object(rook_smoke, "kubectl_json", return_value=reports):
            self.assertEqual(rook_smoke.ceph_crashes(), [{
                "crash_id": "report", "entity_name": "mgr.a",
                "mgr_module": "dashboard",
            }])
