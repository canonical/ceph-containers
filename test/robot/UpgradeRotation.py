"""Upgrade and rotate CephX keys on one disposable cluster."""
import json
import os
from pathlib import Path
import re
import uuid

from robot.api import logger
from robot.api.deco import keyword, library

from CephadmSteps import CephadmSteps
from cephadm_fixture import (Cluster, GIB, WORK, daemons_ready,
                             upgrade_cluster_healthy, wait_for)
from rotation_images import (ceph_version, check_upgrade_path,
                             inspect_upgrade_image, source_guest,
                             upgrade_reference)


CORE = {"mon": 3, "mgr": 2, "osd": 3}
WORKLOADS = {"mds": 1, "rgw": 1, "nfs": 1, "iscsi": 1,
             "rbd-mirror": 2, "cephfs-mirror": 1}
CLIENT_DAEMONS = set(WORKLOADS) - {"mds"} | {"crash", "ceph-exporter"}
UPGRADE_TIMEOUT = 2700


def entity_for(row):
    kind, daemon = row["daemon_type"], row["daemon_id"]
    if kind == "mon":
        return "mon."
    if kind in {"mgr", "osd", "mds"}:
        return f"{kind}.{daemon}"
    if kind in CLIENT_DAEMONS:
        suffix = row["hostname"] if kind == "crash" else daemon
        return f"client.{kind}.{suffix}"
    raise RuntimeError(f"No CephX rotation procedure for daemon type {kind}")


@library(scope="SUITE", auto_keywords=False)
class UpgradeRotation(CephadmSteps):
    def __init__(self):
        super().__init__()
        self.result = None
        self.fsid = None

    @keyword("Provision From Image")
    def provision_from(self, from_image, to_image, output, rotate):
        if rotate not in {"true", "false"}:
            raise ValueError("CEPH_ROTATE_CEPHX must be true or false")
        source, target = map(upgrade_reference, (from_image, to_image))
        self.result = {
            "source": source, "target": target, "platform": "linux/amd64",
            "upgrade": "not_run", "rotation": "not_run",
            "rotation_requested": rotate == "true", "suite": "running",
        }
        self.result_path = Path(output) / "upgrade-result.json"
        self._write_result()
        if source.rpartition("@")[2] == target.rpartition("@")[2]:
            raise ValueError("Source and target digests must differ")
        if os.geteuid() != 0:
            raise RuntimeError("The live LXD fixture needs sudo")
        meminfo = Path("/proc/meminfo").read_text().splitlines()
        available = int(next(line.split()[1] for line in meminfo
                             if line.startswith("MemAvailable:"))) * 1024
        if available < 20 * GIB:
            raise RuntimeError("The three-VM lab needs 20 GiB available RAM")
        c = self.cluster = Cluster(None, Path(output), progress=logger.console)
        with c.cmd.activity("Inspecting both pinned platform manifests"):
            source_labels = inspect_upgrade_image(c.cmd, source,
                                                  require_label=False)
            inspect_upgrade_image(c.cmd, target, require_label=True)
        guest = source_guest(source_labels)
        c.source_metadata = {"source_image": source, "platform": "linux/amd64",
                             "guest_image": guest}
        logger.console(f"[upgrade] {source} -> {target}; guest {guest}")
        c.provision(f"docker://{source}", guest_image=guest,
                    require_label=False)
        self.fsid = c.ceph_json("status")["fsid"]
        self.result["fsid"] = self.fsid
        self.result["source_version"] = ceph_version(c.ceph("--version"))
        self.target_image = c.mirror_candidate(f"docker://{target}")
        version = c.node(c.nodes[0], "docker", "run", "--rm",
                         "--network=none", "--entrypoint", "ceph",
                         self.target_image, "--version",
                         timeout=600, label="Reading the target Ceph version")
        self.result["target_version"] = ceph_version(version)
        self._write_result()
        check_upgrade_path(self.result["source_version"],
                           self.result["target_version"])
        self.provisioned = True
        self.clients = {"rbd": "client.rotation-rbd",
                        "cephfs": "client.rotation-cephfs"}
        self.rotation = []
        self.expected = set()
        self.test_id = uuid.uuid4().hex[:12]
        self.start_scenario()

    def _write_result(self):
        pending = self.result_path.with_suffix(".tmp")
        pending.write_text(json.dumps(self.result, indent=2) + "\n")
        pending.replace(self.result_path)

    @keyword("Finalize Upgrade")
    def finish_upgrade(self, status):
        try:
            if status == "FAIL" and self.fsid:
                c = self.cluster
                for name in c.instances:
                    unit = f"ceph-{self.fsid}@mon.{name}.service"
                    try:
                        c.node(name, "journalctl", "--no-pager", "-u", unit,
                               "-n", "300", timeout=30)
                    except RuntimeError:
                        # Commands already logs the redacted diagnostics.
                        pass
        finally:
            try:
                super().finish(status)
            except Exception:
                status = "FAIL"
                raise
            finally:
                if self.result is not None:
                    for phase in ("upgrade", "rotation"):
                        if self.result[phase] == "running":
                            self.result[phase] = "failed"
                    self.result["suite"] = ("passed" if status == "PASS"
                                            else "failed")
                    self._write_result()
                    logger.console("[upgrade] " + json.dumps(self.result))

    def _ceph_private(self, *args):
        return self.cluster.ceph(*args, sensitive=True)

    def _auth(self, entity):
        response = self._ceph_private("auth", "get", entity, "-f", "json")
        data = json.loads(response)
        record, = data
        key = record.get("key")
        if record.get("entity") != entity or not key:
            raise RuntimeError(f"Missing active CephX key for {entity}")
        self.cluster.cmd.secrets.add(key)
        return record

    def _rotate(self, entity):
        before = self._auth(entity)
        keyring = self._ceph_private("auth", "rotate", entity)
        after = self._auth(entity)
        if before["key"] == after["key"] or before["caps"] != after["caps"]:
            raise RuntimeError(f"Key did not change or caps changed: {entity}")
        return keyring

    def _client_path(self, kind, old=False):
        return f"rotation-{kind}{'-old' if old else ''}.keyring"

    def _rbd(self, *args, **kwargs):
        keyring = f"/work/{self._client_path('rbd')}"
        return self.cluster.container("rbd", "--name", self.clients["rbd"],
                                      "--keyring", keyring, *args, **kwargs)

    def _cephfs_io(self, action, name):
        c = self.cluster
        # Each operation mounts with a fresh client process and connection.
        c.node(c.nodes[0], "modprobe", "fuse")
        c.node(c.nodes[0], "docker", "run", "--rm", "--privileged",
               "--network=host", "-v", "/etc/ceph:/etc/ceph:ro",
               "-v", f"{WORK}:/work", "--entrypoint", "bash", c.image,
               "-euc", '''
mkdir /mnt/rotation
ceph-fuse --name "$1" --keyring "$2" --client_fs smoke-fs /mnt/rotation
trap 'umount /mnt/rotation' EXIT
if [ "$3" = write ]; then
    test ! -e "/mnt/rotation/$4"
    cp /work/payload "/mnt/rotation/$4"
    sync "/mnt/rotation/$4"
else
    cmp /work/payload "/mnt/rotation/$4"
fi
''', "--", self.clients["cephfs"], f"/work/{self._client_path('cephfs')}",
               action, name)

    def _read_rbd(self, name):
        c = self.cluster
        self._rbd("export", f"smoke-rbd/{name}", "/work/rotation-rbd-out")
        try:
            c.script(c.nodes[0], '''
size=$(stat -c %s /root/ceph-feature-smoke/payload)
cmp -n "$size" /root/ceph-feature-smoke/payload \
  /root/ceph-feature-smoke/rotation-rbd-out
''')
        finally:
            c.node(c.nodes[0], "rm", "-f", f"{WORK}/rotation-rbd-out")

    def _verify_fresh_write(self, kind, name):
        if kind == "rbd":
            self._rbd("import", "/work/payload", f"smoke-rbd/{name}")
            self._read_rbd(name)
            self._rbd("rm", f"smoke-rbd/{name}")
        else:
            self._cephfs_io("write", name)
            self._cephfs_io("read", name)

    def _rows(self):
        c = self.cluster
        rows = c.ceph_json("orch", "ps", "--refresh")
        for row in rows:
            fields = (row.get("daemon_name", ""), row.get("daemon_id", ""))
            if (row.get("hostname") not in c.nodes or any(
                    not re.fullmatch(r"[A-Za-z0-9_.-]+", field)
                    for field in fields)):
                raise RuntimeError("Unexpected daemon in the disposable lab")
            entity_for(row)
        return rows

    def _converged(self, required):
        c = self.cluster
        rows = self._rows()
        if (len(rows) != len(required)
                or {row["daemon_name"] for row in rows} != required):
            return False
        return daemons_ready(rows, len(required), c.image)

    def _settle(self):
        c = self.cluster
        self.manager_available()

        def clean():
            status = c.ceph_json("status")
            if status["fsid"] != self.fsid:
                raise ValueError("Cluster FSID changed during qualification")
            if not upgrade_cluster_healthy(status):
                checks = ", ".join(sorted(status["health"].get("checks", {})))
                raise RuntimeError(f"{status['health']['status']}: {checks}; "
                                   "expected full quorum, three OSDs up/in "
                                   "and all PGs active+clean")
            hosts = c.ceph_json("orch", "host", "ls")
            return (len(hosts) == 3 and {host["hostname"] for host in hosts
                    if host.get("status") == ""} == set(c.nodes))

        wait_for("HEALTH_OK and all three hosts online", clean, timeout=600)

    def _deploy_rgw(self):
        # Explicit PEM works on Squid, which predates this fixture's
        # Tentacle certmgr interface. Keep TLS and endpoint checks enabled.
        c = self.cluster
        # Squid's explicit certificate is imported by Tentacle certmgr.
        # Keep it outside that release's expiration warning window.
        cert, key = self._fixture_certificate("RGW", days=90)
        spec = {"service_type": "rgw", "service_id": "smoke",
                "placement": {"hosts": [c.nodes[2]]},
                "config": {"debug_rgw": "2"},
                "spec": {"ssl": True, "rgw_frontend_port": 8443,
                         "rgw_frontend_type": "beast",
                         "rgw_frontend_ssl_certificate": key + cert}}
        c.put(c.nodes[0], f"{WORK}/rotation-rgw.json", json.dumps(spec))
        try:
            c.ceph("orch", "apply", "-i", "/work/rotation-rgw.json",
                   sensitive=True)
        finally:
            c.node(c.nodes[0], "rm", "-f", f"{WORK}/rotation-rgw.json")
        c.service_ready("rgw.smoke")
        return cert

    @keyword("the stable cluster has settled and all workloads have "
             "baseline data")
    def baseline(self):
        c = self.cluster
        self._settle()
        c.put(c.nodes[0], f"{WORK}/payload", f"upgrade-{self.test_id}\n")
        self.rbd_pool()
        self.filesystem()
        self._ceph_private("auth", "get-or-create", self.clients["rbd"],
                           "mon", "profile rbd", "osd",
                           "profile rbd pool=smoke-rbd")
        self._ceph_private("fs", "authorize", "smoke-fs",
                           self.clients["cephfs"], "/", "rw")
        for kind, entity in self.clients.items():
            self._auth(entity)
            c.put(c.nodes[0], f"{WORK}/{self._client_path(kind)}",
                  self._ceph_private("auth", "get", entity))
        self._rbd("import", "/work/payload", "smoke-rbd/baseline")
        self._cephfs_io("write", "baseline")
        self.s3_bucket()
        self.upload_s3()
        self.nfs_export()
        self.write_nfs()
        c.node(c.nodes[2], "sync", "/mnt/nfs-smoke/nfs-probe")
        self.dashboard_user()
        self.enable_prometheus()
        self.rbd_mirror_pool()
        c.ceph("orch", "apply", "rbd-mirror", "--placement",
               "2 " + " ".join(c.nodes[1:]))
        self.cephfs_snapshot_mirroring()
        self.deploy_cephfs_mirror()
        self.iscsi_pool()
        self.deploy_iscsi()
        for service, count in (CORE | WORKLOADS).items():
            wait_for(f"baseline {service}", lambda s=service, n=count:
                     daemons_ready([row for row in self._rows()
                                    if row["daemon_type"] == s], n, c.image))
        self.baseline_daemons = {row["daemon_name"] for row in self._rows()}
        wait_for("all baseline daemons on the source image", lambda:
                 self._converged(self.baseline_daemons), timeout=600)
        self._validate()
        self.result["source_health"] = "HEALTH_OK"
        self._write_result()

    @keyword("Cephadm upgrades the cluster to the candidate image")
    def upgrade(self):
        c = self.cluster
        self._settle()
        self.result["upgrade"] = "running"
        self._write_result()
        c.ceph("orch", "upgrade", "start", "--image", self.target_image)
        status_path = c.output / "upgrade-status.json"

        def complete():
            status = c.ceph_json("orch", "upgrade", "status")
            status_path.write_text(json.dumps(status, indent=2) + "\n")
            if status.get("is_paused"):
                # wait_for retries transient command errors, not a paused
                # upgrade requiring an operator decision.
                message = status.get("message", "")
                raise ValueError(f"Cephadm paused the upgrade: {message}")
            return status.get("in_progress") is False

        with c.cmd.activity("Waiting for the Cephadm rolling upgrade"):
            wait_for("Cephadm upgrade completion", complete,
                     timeout=UPGRADE_TIMEOUT, interval=15)
        c.image = self.target_image
        with c.cmd.activity("Checking every daemon uses the candidate digest"):
            wait_for("all baseline daemons on the candidate image", lambda:
                     self._converged(self.baseline_daemons), timeout=600)
        self._settle()

    @keyword("Record Upgrade Result")
    def record_upgrade(self):
        self.result["upgrade"] = "passed"
        self.result["target_health"] = "HEALTH_OK"
        self._write_result()

    @keyword("Prepare Rotation Inventory")
    def prepare_rotation_inventory(self):
        self.result["rotation"] = "running"
        self._write_result()
        self.expected = {entity_for(row) for row in self._rows()}
        self.expected.update(self.clients.values())
        export = json.loads(self._ceph_private("nfs", "export", "get", "smoke",
                                               "/smoke", "-f", "json"))
        self.nfs_client = f"client.{export['fsal']['user_id']}"
        self.expected.add(self.nfs_client)
        # Tentacle creates a second NFS key for its RGW integration, even
        # when the fixture exports only CephFS. Redeploy refreshes both.
        inventory = self._auth_entities()
        self.expected.update(f"{entity}-rgw" for entity in self.expected.copy()
                             if entity.startswith("client.nfs.")
                             and f"{entity}-rgw" in inventory)

    def _auth_entities(self):
        data = json.loads(self._ceph_private("auth", "ls", "-f", "json"))
        return {row["entity"] for row in data["auth_dump"]}

    def _validate(self):
        self._settle()
        self._read_rbd("baseline")
        self._cephfs_io("read", "baseline")
        self.verify_s3()
        self._mount_nfs_fresh()
        self.verify_nfs()
        self.dashboard_login()
        self.verify_dashboard()
        self.scrape_prometheus()
        self.verify_metrics()
        self.verify_iscsi()

    def _mount_nfs_fresh(self):
        c = self.cluster
        client, mountpoint = c.nodes[2], "/mnt/nfs-smoke"
        if c.node(client, "findmnt", "-rn", "--mountpoint", mountpoint,
                  sensitive=True) == "":
            raise RuntimeError("Expected the NFS workload mount")
        c.node(client, "umount", mountpoint, timeout=45)
        wait_for("fresh NFS mount", lambda: c.node(
            client, "mount", "-t", "nfs", "-o", "vers=4.1,proto=tcp,retry=0",
            f"{c.ips[c.nodes[1]]}:/smoke", mountpoint, timeout=30) == "")

    @keyword("the upgraded cluster and workloads are healthy")
    def validate(self):
        self._validate()
        suffix = f"probe-{uuid.uuid4().hex[:12]}"
        for kind in self.clients:
            self._verify_fresh_write(kind, suffix)
        self._verify_fresh_nfs_write(suffix)
        url = f"{self.s3_url}/{suffix}"
        c = self.cluster
        self._s3("PUT", url, "-H", "Content-Type: application/octet-stream",
                 "--data-binary", f"@{WORK}/payload")
        try:
            self._s3("GET", url, "-o", f"{WORK}/rotation-s3-out")
            c.node(c.nodes[0], "cmp", f"{WORK}/payload",
                   f"{WORK}/rotation-s3-out")
        finally:
            self._s3("DELETE", url)
        self._settle()

    def _verify_fresh_nfs_write(self, name):
        c = self.cluster
        client = c.nodes[2]
        probe = f"/mnt/nfs-smoke/{name}"
        c.node(client, "cp", f"{WORK}/nfs-expected", probe)
        c.node(client, "sync", probe)
        self._mount_nfs_fresh()
        c.node(client, "cmp", f"{WORK}/nfs-expected", probe)
        c.node(client, "rm", probe)

    @keyword("the shared monitor key is rotated with quorum preserved")
    def rotate_monitors(self):
        c = self.cluster
        monitors = [row for row in self._rows() if row["daemon_type"] == "mon"]
        self.monitor_quorum()
        if "mon." not in self._auth_entities():
            raise RuntimeError("Upgrade did not create the mon. auth entry")
        self._rotate("mon.")
        # Follow Ceph's monitor procedure: retain the static fallback keyrings
        # and restart in-quorum monitors sequentially, never all at once.
        for row in monitors:
            c.node(row["hostname"], "systemctl", "restart",
                   f"ceph-{self.fsid}@{row['daemon_name']}.service")
            self.monitor_quorum()
            self._settle()
        self._record("mon.")

    def _record(self, entity):
        self.rotation.append(entity)
        path = self.cluster.output / "rotation-progress.json"
        path.write_text(json.dumps({
            "required": sorted(self.expected), "validated": self.rotation},
            indent=2) + "\n")

    @keyword("the service keys are rotated and validated one at a time")
    def rotate_services(self):
        c = self.cluster
        rows = self._rows()
        for row in rows:
            name, entity = row["daemon_name"], entity_for(row)
            if entity == "mon." or entity in self.rotation:
                continue
            if row["daemon_type"] == "rbd-mirror":
                c.service_ready("rbd-mirror", 2)
            entities = [entity]
            if f"{entity}-rgw" in self.expected:
                entities.append(f"{entity}-rgw")
            for key in entities:
                logger.console(f"[rotation] {key} on {row['hostname']}")
                self._rotate(key)
                # Redeploy reads the new auth entry and refreshes the unit's
                # persisted keyring; current cephadm also updates BlueStore.
                previous = next(item for item in self._rows()
                                if item["daemon_name"] == name)["container_id"]
                if not previous:
                    raise RuntimeError(f"No active container for {name}")
                c.ceph("orch", "daemon", "redeploy", name)

                def ready():
                    updated = [item for item in self._rows()
                               if item["daemon_name"] == name]
                    stale = {None, "", previous}
                    return (daemons_ready(updated, 1, c.image) and
                            updated[0].get("container_id") not in stale)

                wait_for(f"{name} redeployed with the candidate", ready,
                         timeout=600)
                self._check_service_key(row, key, alternate=key != entity)
                self._validate()
                if row["daemon_type"] == "rbd-mirror":
                    self._verify_mirror_key(row, entity)
                self._record(key)

    def _check_service_key(self, row, entity, alternate=False):
        c = self.cluster
        filename = "keyring.rgw" if alternate else "keyring"
        directory = f"/var/lib/ceph/{self.fsid}/{row['daemon_name']}"
        key = c.node(row["hostname"], "docker", "run", "--rm",
                     "--network=none", "-v", f"{directory}:/daemon:ro",
                     "--entrypoint",
                     "ceph-authtool", c.image, f"/daemon/{filename}",
                     "--name", entity, "--print-key", sensitive=True).strip()
        if key != self._auth(entity)["key"]:
            raise RuntimeError(f"Daemon keyring did not update for {entity}")

    def _verify_mirror_key(self, row, entity):
        c = self.cluster
        directory = f"/var/lib/ceph/{self.fsid}/{row['daemon_name']}"
        # Connect with the actual installed keyring.
        c.node(row["hostname"], "docker", "run", "--rm", "--network=host",
               "-v", f"{directory}:/daemon:ro", "--entrypoint", "python3",
               c.image, "-c", '''
import rados, sys
with rados.Rados(name=sys.argv[1], conffile='/daemon/config',
                 conf={'keyring': '/daemon/keyring'}):
    pass
''', entity, sensitive=True)

    @keyword("the workload client keys are rotated and validated "
             "one at a time")
    def rotate_clients(self):
        c = self.cluster
        for kind, entity in self.clients.items():
            old = f"{WORK}/{self._client_path(kind, old=True)}"
            c.put(c.nodes[0], old, self._ceph_private("auth", "get", entity))
            c.put(c.nodes[0], f"{WORK}/{self._client_path(kind)}",
                  self._rotate(entity))
            self._reject_old_key(entity, f"/work/{Path(old).name}")
            self._validate()
            self._verify_fresh_write(kind, f"rotated-{self.test_id}-{kind}")
            self._record(entity)

        old = "rotation-nfs-old.keyring"
        c.put(c.nodes[0], f"{WORK}/{old}",
              self._ceph_private("auth", "get", self.nfs_client))
        export = self._ceph_private("nfs", "export", "get", "smoke", "/smoke",
                                    "-f", "json")
        self._rotate(self.nfs_client)
        c.put(c.nodes[0], f"{WORK}/rotation-nfs-export.json", export)
        self._ceph_private("nfs", "export", "apply", "smoke", "-i",
                           "/work/rotation-nfs-export.json")
        self._reject_old_key(self.nfs_client, f"/work/{old}")
        self._validate()
        self._verify_fresh_nfs_write(f"rotated-{self.test_id}")
        self._record(self.nfs_client)

    def _reject_old_key(self, entity, keyring):
        # Fresh librados connect only: object ACL errors cannot satisfy
        # this assertion. Print only the explicit denial marker.
        probe = self.cluster.container("python3", "-c", '''
import rados, sys
client = rados.Rados(name=sys.argv[1], conffile='/etc/ceph/ceph.conf',
                     conf={'keyring': sys.argv[2]})
try:
    client.connect(timeout=10)
except (rados.PermissionDeniedError, rados.PermissionError):
    print('connection authentication denied')
else:
    raise SystemExit('Old key connected')
finally:
    client.shutdown()
''', entity, keyring, sensitive=True)
        if probe.strip() != "connection authentication denied":
            raise RuntimeError(f"Old key not rejected at connect: {entity}")

    @keyword("every required key rotation is accounted for")
    def verify_inventory(self):
        if (set(self.rotation) != self.expected
                or len(self.rotation) != len(self.expected)):
            missing = ", ".join(sorted(self.expected - set(self.rotation)))
            raise RuntimeError(f"Rotation inventory mismatch: {missing}")
        self.result["rotation"] = "passed"
        self._write_result()
