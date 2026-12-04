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
                             image_reference, osds_ready, wait_for)
from rotation_images import (CANONICAL, SERIES, baseline_reference,
                             point_release, resolve_upgrade_image)


CORE = {"mon": 3, "mgr": 2, "osd": 3}
WORKLOADS = {"mds": 1, "rgw": 1, "nfs": 1, "iscsi": 1,
             "rbd-mirror": 2, "cephfs-mirror": 1}
CLIENT_DAEMONS = set(WORKLOADS) - {"mds"} | {"crash", "ceph-exporter"}
UPGRADE_TIMEOUT = 2700
BOOTSTRAP_GUESTS = {"squid": "ubuntu:24.04", "tentacle": "ubuntu:26.04"}


def guest_image_for(version, series=None):
    detected = point_release(version)
    if detected:
        series = SERIES.get(detected[0], series)
    return BOOTSTRAP_GUESTS.get(series, "ubuntu:26.04")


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
    @keyword("Provision From Image")
    def provision_from(self, from_image, to_image, output):
        if from_image:
            image_reference(from_image)
        image_reference(to_image)
        if os.geteuid() != 0:
            raise RuntimeError("The live LXD fixture needs sudo")
        meminfo = Path("/proc/meminfo").read_text().splitlines()
        available = int(next(line.split()[1] for line in meminfo
                             if line.startswith("MemAvailable:"))) * 1024
        if available < 20 * GIB:
            raise RuntimeError("The three-VM lab needs 20 GiB available RAM")
        # Resolve both images before touching LXD. Explicit pairs are passed
        # through to Cephadm without the automatic selection constraints.
        target = Cluster(None, Path(output), image=to_image)
        self.target_source = resolve_upgrade_image(target)
        target_version = target.source_metadata.get("source_version")
        selected_by = "explicit"
        if not from_image:
            from_image, selected_by = self._automatic_baseline(
                target, target_version)
        self.cluster = Cluster(None, Path(output), image=from_image,
                               require_label=False, progress=logger.console)
        source = resolve_upgrade_image(self.cluster)
        meta = self.cluster.source_metadata
        source_version = meta.get("source_version")
        if selected_by != "explicit":
            start = point_release(source_version)
            end = point_release(target_version)
            if not start or not end or start[:2] != end[:2] or start >= end:
                raise RuntimeError("Resolved baseline is not an older point "
                                   "release in the candidate series")
        meta["selected_by"] = selected_by
        guest = guest_image_for(source_version, meta.get("source_series"))
        self.cluster.guest_image = guest
        logger.console(f"[fixture] {selected_by}: {source}; guest {guest}")
        self.cluster.provision(source=source)
        self.provisioned = True
        c = self.cluster
        self.fsid = c.ceph_json("status")["fsid"]
        self.clients = {"rbd": "client.rotation-rbd",
                        "cephfs": "client.rotation-cephfs"}
        self.rotation = []
        self.expected = set()
        self.test_id = uuid.uuid4().hex[:12]
        self.start_scenario()

    def _automatic_baseline(self, target, target_version):
        point = point_release(target_version)
        if not point or point[0] not in SERIES:
            raise RuntimeError("Unknown candidate series; set from_image")
        raw = target.cmd.run(["rockcraft.skopeo", "list-tags", "--retry-times",
                              "3", f"docker://{CANONICAL}"])
        tags = json.loads(raw)["Tags"]
        alias = SERIES[point[0]]
        alias_version = None
        if alias in tags:
            stable = Cluster(None, target.output, image=f"{CANONICAL}:{alias}",
                             require_label=False)
            resolve_upgrade_image(stable)
            alias_version = stable.source_metadata.get("source_version")
        return baseline_reference(target_version, tags, alias_version)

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
        if {row["daemon_name"] for row in rows} != required:
            return False
        return all(row.get("status_desc") == "running" and
                   c.image in (row.get("container_image_digests") or [])
                   for row in rows)

    def _settle(self):
        c = self.cluster
        self.monitor_quorum()
        self.manager_available()

        def clean():
            status = c.ceph_json("status")
            pgs = status["pgmap"]
            rows = pgs.get("pgs_by_state", [])
            return (osds_ready(status, 3) and pgs["num_pgs"] > 0
                    and sum(row["count"] for row in rows
                            if {"active", "clean"} <= set(
                                row["state_name"].split("+"))
                            and set(row["state_name"].split("+")) <= {
                                "active", "clean", "scrubbing", "deep"})
                    == pgs["num_pgs"])

        wait_for("all OSDs up/in and all PGs active+clean", clean, timeout=600)

    def _deploy_rgw(self):
        # Explicit PEM works on Squid, which predates this fixture's
        # Tentacle certmgr interface. Keep TLS and endpoint checks enabled.
        c = self.cluster
        cert, key = self._fixture_certificate("RGW")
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
        self._validate()

    @keyword("Cephadm upgrades the cluster to the candidate image")
    def upgrade(self):
        c = self.cluster
        target = c.stage_image(self.target_source, "upgrade")
        (c.output / "upgrade-images.json").write_text(json.dumps({
            "from": c.image, "to": target, "remote_target": self.target_source,
            "fsid": self.fsid}, indent=2))
        c.ceph("orch", "upgrade", "start", "--image", target)

        def complete():
            status = c.ceph_json("orch", "upgrade", "status")
            if status.get("is_paused"):
                # wait_for retries transient command errors, not a paused
                # upgrade requiring an operator decision.
                raise ValueError("Cephadm paused the upgrade")
            return status.get("in_progress") is False

        with c.cmd.activity("Waiting for the Cephadm rolling upgrade"):
            wait_for("Cephadm upgrade completion", complete,
                     timeout=UPGRADE_TIMEOUT, interval=15)
        c.image = target
        with c.cmd.activity("Checking every daemon uses the candidate digest"):
            wait_for("all baseline daemons on the candidate image", lambda:
                     self._converged(self.baseline_daemons), timeout=600)
        if c.ceph_json("status")["fsid"] != self.fsid:
            raise RuntimeError("Cluster identity changed during upgrade")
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
        # Connect with the actual installed keyring, not client.admin."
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
