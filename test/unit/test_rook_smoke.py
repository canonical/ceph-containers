import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rook_smoke as rook  # noqa: E402


class RookObservationTests(unittest.TestCase):
    def test_label_race_requires_the_missing_worker_in_this_profile(self):
        error = ('error applying worker node "m03" label: apply node labels: '
                 'Error from server (NotFound): nodes "beta-123-m03" '
                 'not found')
        self.assertTrue(rook.worker_label_race(error, "beta-123"))
        self.assertFalse(rook.worker_label_race(error, "beta-456"))
        self.assertFalse(rook.worker_label_race(
            error.replace("m03", "m02", 1), "beta-123"))

    def test_ambiguous_or_mounted_vm_disk_is_rejected(self):
        blank = dict(type="disk", size=8 * rook.GIB, name="/dev/vdb", ro=False,
                     fstype=None, mountpoint=None)
        root = dict(blank, name="/dev/vda", children=[{"mountpoint": "/"}])
        xml = """<domain><devices>
          <disk device="disk"><target dev="hda"/><source file="/boot"/></disk>
          <disk device="disk"><target dev="hdd"/><source file="/data"/></disk>
          </devices></domain>"""
        disk = rook.storage_disk({"blockdevices": [root, blank]}, xml)
        self.assertEqual(disk, ("/dev/vdb", ["/boot", "/data"]))
        for devices in ([root, dict(blank, mountpoint="/var")],
                        [root, blank, dict(root, name="/dev/vdc")],
                        [root, blank, dict(blank, name="/dev/vdc")]):
            with self.assertRaises(AssertionError):
                rook.storage_disk({"blockdevices": devices}, xml)

    def test_wrong_kubelet_digest_fails_with_correct_pod_spec(self):
        status = dict(name="osd", ready=True, restartCount=0,
                      state={"running": {}},
                      imageID="docker-pullable://ceph@b")
        pod = {"metadata": {"name": "osd", "labels": {"app": "rook-ceph-osd"}},
               "spec": {"containers": [{"name": "osd", "image": "ceph@a"}]},
               "status": {"containerStatuses": [status]}}
        with self.assertRaisesRegex(AssertionError, "runs ceph@b"):
            rook.pinned_workloads([pod], [], "ceph@a", "tentacle")

    def test_three_osds_on_two_hosts_fail(self):
        tree = {"nodes": [{"type": "host", "name": "a", "children": [0, 1]},
                          {"type": "host", "name": "b", "children": [2]}]}
        osds = [{"osd": i, "node": n} for i, n in enumerate(("a", "a", "b"))]
        with self.assertRaisesRegex(AssertionError, "CRUSH host map"):
            rook.storage_hosts(tree, osds)

    def test_object_replicas_must_span_all_three_storage_hosts(self):
        hosts = {0: "a", 1: "b", 2: "c"}
        nodes = set(hosts.values())
        rook.verify_replicas({"acting": [2, 0, 1]}, hosts, nodes)
        for acting in ([0, 1], [0, 1, 1], [0, 1, 9]):
            with self.assertRaisesRegex(AssertionError, "Misplaced replicas"):
                rook.verify_replicas({"acting": acting}, hosts, nodes)

    def test_unreadable_or_nonempty_crash_spool_fails(self):
        permissions = dict(directory=True, read=True, write=True, search=True)
        sample = dict(spool=permissions, posted=permissions, crash_files=0,
                      uid=64045, gid=64045, ceph_uid=64045, ceph_gid=64045)
        rook.check_crash_access(sample)
        for bad in (dict(posted=dict(permissions, search=False)),
                    dict(crash_files=1), dict(uid=0)):
            with self.assertRaises(AssertionError):
                rook.check_crash_access({**sample, **bad})

    def test_muted_warnings_prevent_healthy_result(self):
        for code in ("RECENT_CRASH", "AUTH_INSECURE_KEYS_ALLOWED"):
            health = dict(status="HEALTH_OK", checks={},
                          mutes=[{"code": code}])
            with self.assertRaisesRegex(AssertionError, "Ceph health"):
                rook.healthy({"health": health})
