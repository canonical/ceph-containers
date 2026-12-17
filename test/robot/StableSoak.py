"""One Testflinger reservation, three isolated guests and one Ceph FSID."""
from collections import Counter
from ipaddress import IPv4Address, IPv4Interface
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from uuid import UUID, uuid4

from robot.api import logger
from robot.api.deco import keyword, library

from CandidateSoak import CandidateSoak
from CandidateUpgrade import CandidateUpgrade
from CephadmSteps import CephadmSteps
from candidate_io import CYCLES, DURATION, WINDOW
from cephadm_fixture import (BETA_RELEASES, GIB, IMAGE_MANIFESTS, WORK,
                             Cluster, beta_target_digest, wait_for)
from soak_log import SoakLog
from run_candidate import verify_samples


class SoakCluster(Cluster):
    # Allow for both container images and a week of logs.
    vm_root = 20

    def bootstrap(self):
        if self.beta_line != "quincy":
            return super().bootstrap()
        # Jammy can list the LXD gateway's /32 route before the shared
        # subnet. Quincy can then report every OSD as unreachable.
        bridge = self.lxc("network", "get", self.network, "ipv4.address")
        network = IPv4Interface(bridge.strip()).network
        if any(IPv4Address(self.ips[n]) not in network for n in self.nodes):
            raise ValueError("Guest outside the LXD bridge subnet")
        path = f"{WORK}/bootstrap.conf"
        self.put(self.nodes[0], path,
                 f"[global]\npublic_network = {network}\n")
        super().bootstrap("--config", path)

    def deploy_osds(self):
        # Resolve all three managed volumes before asking Ceph to use any.
        targets = {}
        for index, host in enumerate(self.nodes):
            disks = json.loads(self.node(
                host, "lsblk", "--json", "--bytes", "--output",
                "NAME,PATH,SERIAL,TYPE,SIZE,RO,FSTYPE,MOUNTPOINT"))
            matches = [d for d in disks["blockdevices"]
                       if d["serial"] == f"lxd_osd{index}"]
            if len(matches) != 1:
                raise ValueError(f"{host}: expected one LXD osd{index} disk")
            disk = matches[0]
            if (disk["type"] != "disk" or disk["size"] != self.osd_size * GIB
                    or disk["ro"] or disk["fstype"] or disk["mountpoint"]
                    or disk.get("children")):
                raise ValueError(f"{host}: need an unused writable OSD disk")
            targets[host] = disk["path"]
        for host, path in targets.items():
            self.ceph("orch", "daemon", "add", "osd", f"{host}:{path}",
                      timeout=600)

    def prepare_guest(self, name):
        super().prepare_guest(name)
        if self.source_metadata.get("version") == "20.2.4":
            # The ROCK manager sends a plain Python script. It imports
            # cephadmlib from the guest. Resolute's 20.2.0 lacks OSD rotation.
            self.script(name, """
fp=ADB101EC932F9AEA3800EF9E8871F59B071C7CC2
key=/etc/apt/keyrings/ceph-soak.asc
ppa=lmlogiudice/ceph-lp2166817-updates
curl -fsSL --retry 3 --max-time 30 -o "$key" \\
    "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x$fp"
chmod 644 "$key"
cat > /etc/apt/sources.list.d/ceph-soak.sources <<EOF
Types: deb
URIs: https://ppa.launchpadcontent.net/$ppa/ubuntu
Suites: resolute
Components: main
Signed-By: $key $fp
EOF
""", label="Configuring the Tentacle ROCK package source")
        if self.beta_line != "quincy" or name != self.nodes[1]:
            return
        # Jammy KVM images can lack the iSCSI target driver. Reboot only the
        # disposable gateway, before collecting addresses or starting Ceph.
        probe = ("modprobe -n target_core_user && "
                 "modprobe -n iscsi_target_mod || echo missing")
        if self.node(name, "sh", "-c", probe).strip():
            self.script(name, """
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 update
apt-get -o Acquire::Retries=3 install -y \\
    --no-install-recommends linux-image-virtual-hwe-22.04
""", timeout=900, label="Installing the Jammy iSCSI kernel")
            self.lxc("restart", name, timeout=300)
            super().prepare_guest(name)
        self.node(name, "modprobe", "target_core_user")
        self.node(name, "modprobe", "iscsi_target_mod")

    def resolve_source(self):
        # Apply the Beta label, series and platform checks to the ROCK.
        super().resolve_source()
        uri = "docker://" + self.upstream
        inspect = ["rockcraft.skopeo", "inspect", "--retry-times", "3"]
        manifest = json.loads(self.cmd.run([*inspect, "--raw", uri]))
        info = json.loads(self.cmd.run([*inspect, "--no-tags", uri]))
        if (manifest.get("mediaType") not in IMAGE_MANIFESTS
                or info["Architecture"] != "amd64" or info["Os"] != "linux"
                or info["Digest"] != self.upstream.split("@")[1]
                or info["Labels"].get("ceph") != "True"
                or info["Labels"].get("CEPH_REF", self.beta_line)
                != self.beta_line):
            raise ValueError("Expected the upstream linux/amd64 point release")
        self.source_metadata.update(rock=self.requested_image,
                                    requested_image=self.upstream,
                                    source_image=self.upstream)
        return uri


@library(scope="SUITE", auto_keywords=False)
class StableSoak(CephadmSteps):
    journal = None

    @keyword
    def open_soak(self, line, upstream, rock, job, expires, output):
        if line not in BETA_RELEASES or not re.fullmatch(
                r"quay\.io/ceph/ceph@sha256:[0-9a-f]{64}", upstream):
            raise ValueError("Specify a release and pinned upstream image")
        if beta_target_digest(rock) == upstream.split("@")[1]:
            raise ValueError("The two images must differ")
        self.journal = SoakLog(output, job, expires, line, upstream, rock)
        self.cluster = SoakCluster(None, Path(output), image=rock,
                                   progress=logger.console, beta_line=line)
        self.cluster.upstream = upstream

    @keyword
    def provision_upstream(self):
        if os.geteuid() != 0:
            raise ValueError("Use sudo on a disposable Testflinger host")
        c = self.cluster
        c.provision()
        self.provisioned = True
        self.start_scenario()
        self.journal.run["fsid"] = c.ceph_json("status")["fsid"]
        self.journal.run["version"] = c.source_metadata["version"]
        self._check_version(c.ceph("--version"), upstream=True)
        c.put(c.nodes[0], f"{WORK}/payload", uuid4().hex + "\n")

    def _check_version(self, version, upstream=False):
        actual = re.search(r"^ceph version (\d+\.\d+\.\d+)\b", version, re.M)
        expected = self.journal.run["version"]
        if not actual:
            raise ValueError("No Ceph point version in the image")
        if upstream:
            # Some upstream series end one patch earlier than Ubuntu.
            source = tuple(map(int, actual[1].split(".")))
            target = tuple(map(int, expected.split(".")))
            if source[:2] != target[:2] or source > target:
                raise ValueError("Cross-series migration or downgrade")
            self.journal.run["source_version"] = actual[1]
        elif actual[1] != expected:
            raise ValueError("ROCK binary and version label disagree")

    def _deploy_rgw(self):
        # Explicit TLS material also works on releases without orch certmgr.
        c = self.cluster
        cert, key = self._fixture_certificate("RGW", days=90)
        spec = {"service_type": "rgw", "service_id": "smoke",
                "placement": {"hosts": [c.nodes[2]]},
                "spec": {"ssl": True, "rgw_frontend_port": 8443,
                         "rgw_frontend_type": "beast",
                         "rgw_frontend_ssl_certificate": key + cert}}
        c.put(c.nodes[0], f"{WORK}/rgw.json", json.dumps(spec))
        try:
            c.ceph("orch", "apply", "-i", "/work/rgw.json", sensitive=True)
        finally:
            c.node(c.nodes[0], "rm", "-f", f"{WORK}/rgw.json")
        c.service_ready("rgw.smoke")
        return cert

    def _s3_request(self, method, url, *args):
        c = self.cluster
        if c.beta_line != "quincy":
            return super()._s3_request(method, url, *args)
        # Jammy curl omits the payload hash from SignedHeaders. Noble's
        # curl signs the full request. Use the same client on both images.
        with TemporaryDirectory() as tmp:
            cmd = [*self.s3_curl, "--noproxy", "*", "-X", method, *args, url]
            download = None
            for flag in ("--cacert", "--data-binary", "-o"):
                if flag not in cmd:
                    continue
                i = cmd.index(flag) + 1
                path = Path(cmd[i].removeprefix("@"))
                if path.parent != Path(WORK):
                    raise ValueError("Expected a fixture file")
                guest = c.nodes[0] + str(path)
                local = str(Path(tmp) / path.name)
                cmd[i] = ("@" if flag == "--data-binary" else "") + local
                if flag == "-o":
                    download = local, guest
                else:
                    c.lxc("file", "pull", guest, local)
            response = c.cmd.run(cmd, sensitive=True)
            if download:
                local, guest = download
                if response.rpartition("\n")[2].startswith("2"):
                    c.lxc("file", "push", local, guest)
                else:
                    response = Path(local).read_text() + response
            return response

    def _record_service_drift(self, rows):
        expected = self.journal.run["digest"]
        actual = {r["daemon_name"]: r["hostname"] for r in rows
                  if r.get("status_desc") == "running"
                  and any(ref.endswith("@" + expected)
                          for ref in r.get("container_image_digests") or [])}
        changed = actual.items() ^ self.daemons.items()
        if changed:
            self.journal.active["service_drift"] = sorted(
                {name.partition(".")[0] for name, _ in changed})

    def _inventory(self):
        c = self.cluster
        rows = c.ceph_json("orch", "ps", "--refresh")
        if self.journal.active["phase"] != "upstream":
            self._record_service_drift(rows)
        digest = c.beta_cluster_digest(rows=rows)
        source = self.journal.active["phase"] == "upstream"
        expected = (c.upstream.split("@")[1] if source
                    else self.journal.run["digest"])
        if digest != expected:
            raise ValueError("Daemon digest differs from the pinned manifest")
        counts = Counter(row["daemon_type"] for row in rows)
        required = {"crash": 3, "mon": 3, "mgr": 2, "osd": 3, "mds": 1,
                    "rgw": 1, "nfs": 1, "iscsi": 1, "rbd-mirror": 1,
                    "cephfs-mirror": 1}
        if any(counts[name] != n for name, n in required.items()):
            raise RuntimeError(f"Unexpected Ceph service counts: {counts}")
        inventory = {row["daemon_name"]: row["hostname"] for row in rows}
        if len(inventory) != len(rows):
            raise RuntimeError("Duplicate Ceph daemon")
        self.journal.active.update(daemons=inventory, running_digest=digest)
        return inventory

    @keyword
    def seed_and_inventory_upstream_services(self):
        c = self.cluster
        c.node(c.nodes[2], "sync", "/mnt/nfs-smoke/nfs-probe")
        self._fuse("seed")
        self.beta_health()
        self.daemons = wait_for("upstream services", self._inventory)
        self.soak = CandidateSoak()
        self.soak.seed_persistent_data("cephadm", c.upstream, c.output)
        self._same_cluster()

    def _same_cluster(self):
        fsid = self.cluster.ceph_json("status")["fsid"]
        if fsid != self.journal.run["fsid"]:
            raise ValueError("Ceph cluster identity changed")

    def _tentacle_ciphers(self):
        mon = self.cluster.ceph_json("mon", "dump")
        if (mon["fsid"] != self.journal.run["fsid"]
                or mon["auth_service_cipher"]["name"] != "aes256k"
                or mon["auth_preferred_cipher"]["name"] != "aes256k"):
            raise ValueError("Unexpected Tentacle monitor policy or cluster")
        return {entry["name"] for entry in mon["auth_allowed_ciphers"]}

    def _restore_tentacle_policy(self):
        # Cephadm 20.2.4 enables legacy authentication during the roll.
        # Restore only the original policy of this fresh, same-version lab.
        allowed = self._tentacle_ciphers()
        if allowed == {"aes256k"}:
            return
        health = self.cluster.ceph_json("health", "detail")
        checks = health["checks"]
        if (allowed != {"aes", "aes256k"} or health["mutes"]
                or health["status"] != "HEALTH_WARN"
                or set(checks) != {"AUTH_INSECURE_KEYS_ALLOWED",
                                   "AUTH_INSECURE_KEYS_CREATABLE"}
                or any(v["muted"] for v in checks.values())):
            raise ValueError("Cannot safely restore Tentacle authentication")
        self.cluster.ceph("mon", "set", "auth_allowed_ciphers", "aes256k")
        if self._tentacle_ciphers() != {"aes256k"}:
            raise ValueError("Tentacle authentication policy did not apply")
        self.journal.active["restored_auth_allowed_ciphers"] = "aes256k"

        def policy_applied():
            detail = self.cluster.ceph_json("health", "detail")
            return (detail["status"] == "HEALTH_OK" and not detail["mutes"]
                    and not detail["checks"])

        # The monitor map changes before the next health refresh.
        wait_for("unmuted Tentacle health", policy_applied, timeout=60)

    def _check_target(self, image):
        c = self.cluster
        version = c.node(c.nodes[0], "docker", "run", "--rm", "--network=none",
                         "--entrypoint", "ceph", image, "--version",
                         timeout=600)
        self._check_version(version)
        if self.journal.run["version"] == "20.2.4":
            checksum = c.node(c.nodes[0], "docker", "run", "--rm",
                              "--network=none", "--entrypoint", "sha256sum",
                              image, "/usr/sbin/cephadm").split()[0]
            for host in c.nodes:
                c.script(host, """
echo "$1  /usr/sbin/cephadm" | sha256sum -c -
python3 - <<'PY'
from cephadmlib.daemons.ceph import OSD
print(OSD.rotate_osd_lv_keyring.__name__)
PY
""", checksum, label=f"Checking the ROCK Cephadm library on {host}")
            # The packaged Cephadm changes the guest ceph UID to match
            # each image. usermod recursively changes ownership in its
            # home, including live daemons from the other image. Leave
            # the data where it is and let each redeploy own its files.
            for host in c.nodes:
                c.node(host, "usermod", "--home", "/nonexistent", "ceph")
        self._prepare_monitors(image)

    def _prepare_monitors(self, image):
        # Match cephadm's extract_uid_gid. A redeploy changes the daemon
        # directory owner, but not the existing RocksDB files beneath it.
        c = self.cluster

        def owner(ref):
            ids = c.node(c.nodes[0], "docker", "run", "--rm", "--network=none",
                         "--entrypoint", "stat", ref, "-c", "%u:%g",
                         "/var/lib/ceph").strip()
            if not re.fullmatch(r"[1-9]\d*:[1-9]\d*", ids):
                raise ValueError("Unexpected Ceph data directory owner")
            return ids

        old, new = owner(c.image), owner(image)
        self.journal.active.update(upstream_owner=old, rock_owner=new)
        if old == new:
            return
        uid, gid = new.split(":")
        fsid = str(UUID(self.journal.run["fsid"]))
        for host in c.nodes:
            mon = f"mon.{host}"
            if self.daemons.get(mon) != host:
                raise ValueError("Expected one named monitor per guest")
            # systemd invokes this only after stopping the previous monitor.
            # Never cross mount points or follow links to block devices.
            directory = f"/var/lib/ceph/{fsid}/{mon}"
            dropin = f"/run/systemd/system/ceph-{fsid}@{mon}.service.d"
            script = f"{WORK}/migrate-monitor"
            c.put(host, script, f"""set -eu
cd {directory}
if grep -Fq -- '@{self.journal.run["digest"]}' unit.run; then
    test -d store.db && test ! -L store.db || exit 1
    set -- store.db
    for f in kv_backend min_mon_release external_log_to keyring; do
        test ! -L "$f" || exit 1
        if test -f "$f"; then set -- "$@" "$f"; fi
    done
    find -P "$@" -xdev -exec chown -h --from={old} {new} {{}} +
    # Quincy writes "leveldb" if it cannot read this private marker.
    setpriv --reuid={uid} --regid={gid} --clear-groups \\
        grep -Fxq rocksdb kv_backend
fi
""")
            c.node(host, "mkdir", "-p", dropin)
            path = f"{dropin}/soak.conf"
            c.put(host, path, f"[Service]\nExecStartPre=/bin/bash {script}\n")
            c.node(host, "systemctl", "daemon-reload")
            self.hooks.append((host, path, script))

    @keyword
    def roll_all_daemons_to_the_rock(self):
        self._same_cluster()
        run = self.journal.run
        self.restore_policy = (run["source_version"] == run["version"]
                               == "20.2.4")
        if self.restore_policy and self._tentacle_ciphers() != {"aes256k"}:
            raise ValueError("Expected a fresh AES256K-only Tentacle cluster")
        # No client may retain an NFS session across the Ganesha restart.
        self.cluster.node(self.cluster.nodes[2], "umount", "/mnt/nfs-smoke",
                          timeout=45)
        self.hooks = []
        CandidateUpgrade.roll_to_image(self.cluster, self.journal.run["rock"],
                                       self._check_target)
        for host, path, script in self.hooks:
            self.cluster.node(host, "rm", "-f", path, script)
            self.cluster.node(host, "systemctl", "daemon-reload")

    @keyword
    def verify_migrated_cluster_and_original_data(self):
        self._same_cluster()
        if self._inventory() != self.daemons:
            raise RuntimeError("Migration changed the upstream daemon set")
        if self.restore_policy:
            self._restore_tentacle_policy()
        self.beta_health()
        self.soak.verify_cluster_and_data(self.journal.run["rock"], "upgraded")
        # Only the controlled migration is allowed to restart the core daemons.
        self.soak.daemons = self.soak.io.daemons

    @keyword("Verify Final Identity And Health")
    def verify_final(self):
        self.verify_cluster()

    @keyword("Verify Cluster Identity And Health")
    def verify_cluster(self):
        self._same_cluster()
        self.manager_available()
        self.rbd_replicas()
        if self._inventory() != self.daemons:
            raise RuntimeError("Service inventory changed since migration")
        self.soak.verify_cluster_and_data(self.journal.run["rock"], "round")

    @keyword("Verify RBD Data")
    def check_rbd(self):
        c = self.cluster
        c.node(c.nodes[0], "rm", "-f", f"{WORK}/rbd-out")
        self.verify_rbd()
        c.put(c.nodes[0], f"{WORK}/fresh", uuid4().hex + "\n")
        c.container("rbd", "import", "/work/fresh", "smoke-rbd/fresh")
        try:
            c.node(c.nodes[0], "rm", "-f", f"{WORK}/fresh-out")
            c.container("rbd", "export", "smoke-rbd/fresh", "/work/fresh-out")
            c.script(c.nodes[0], 'cmp -n "$(stat -c %s "$1")" "$1" "$2"',
                     f"{WORK}/fresh", f"{WORK}/fresh-out")
        finally:
            c.container("rbd", "rm", "smoke-rbd/fresh")

    def _fuse(self, action):
        c = self.cluster
        c.node(c.nodes[0], "modprobe", "fuse")
        c.node(c.nodes[0], "docker", "run", "--rm", "--privileged",
               "--network=host", "-v", "/etc/ceph:/etc/ceph:ro",
               "-v", f"{WORK}:/work", "--entrypoint", "bash", c.image,
               "-euc", """
mkdir -p /mnt/soak
ceph-fuse --client_fs smoke-fs /mnt/soak
trap 'umount /mnt/soak' EXIT
if [ "$1" = seed ]; then
    cp /work/payload /mnt/soak/baseline
    sync /mnt/soak/baseline
else
    trap 'rm -f /mnt/soak/fresh; umount /mnt/soak' EXIT
    cp /work/fresh /mnt/soak/fresh
    sync /mnt/soak/fresh
    cp /mnt/soak/fresh /work/cephfs-out
fi
cp /mnt/soak/baseline /work/cephfs-baseline
""", "--", action)
        c.node(c.nodes[0], "cmp", f"{WORK}/payload", f"{WORK}/cephfs-baseline")
        if action == "read":
            c.node(c.nodes[0], "cmp", f"{WORK}/fresh", f"{WORK}/cephfs-out")

    @keyword("Verify CephFS Data")
    def check_cephfs(self):
        self.cluster.put(self.cluster.nodes[0], f"{WORK}/fresh", uuid4().hex)
        self._fuse("read")

    @keyword("Verify S3 Data")
    def check_s3(self):
        self.verify_s3()
        c = self.cluster
        c.put(c.nodes[0], f"{WORK}/fresh", uuid4().hex)
        url = f"{self.s3_url}/fresh"
        self._s3("PUT", url, "-H", "Content-Type: application/octet-stream",
                 "--data-binary", f"@{WORK}/fresh")
        try:
            self._s3("GET", url, "-o", f"{WORK}/s3-out")
            c.node(c.nodes[0], "cmp", f"{WORK}/fresh", f"{WORK}/s3-out")
        finally:
            self._s3("DELETE", url)

    @keyword("Verify NFS Data")
    def check_nfs(self):
        c = self.cluster
        node, mount = c.nodes[2], "/mnt/nfs-smoke"
        c.put(node, f"{WORK}/fresh", uuid4().hex)
        c.script(node, '''
mount=$1
if ! mountpoint -q "$mount"; then
    mount -t nfs -o vers=4.1,retry=0 "$2" "$mount"
fi
trap 'if mountpoint -q "$mount"; then rm -f "$mount/fresh"; fi' EXIT
cp "$3" "$mount/fresh"
sync "$mount/fresh"
umount "$mount"
mount -t nfs -o vers=4.1,retry=0 "$2" "$mount"
cmp "$3" "$mount/fresh"
''', mount, f"{c.ips[c.nodes[1]]}:/smoke", f"{WORK}/fresh")
        self.verify_nfs()

    @keyword("Exercise Candidate RADOS Workload")
    def exercise(self):
        if self.journal.remaining() < DURATION + 1800:
            raise ValueError("Insufficient lease for I/O and cleanup")
        run = self.journal.run
        elapsed, cycles = self.soak.exercise_the_cluster(run["rock"])
        self.journal.active.update(seconds=elapsed, cycles=cycles)
        if elapsed < DURATION or cycles != DURATION // WINDOW * CYCLES:
            raise RuntimeError("Incomplete Candidate workload")
        with self.soak.samples.open() as stream:
            rows = [json.loads(s) for s in stream]
        expected = dict(client="cephadm", fsid=run["fsid"], health="HEALTH_OK",
                        source=run["upstream"].split("@")[1],
                        digest=run["digest"])
        evidence = verify_samples([r for r in rows if r["phase"] != "round"],
                                  expected, self.journal.started_at)
        self.journal.active.update(samples=evidence["samples"])

    @keyword
    def start_phase(self, name):
        self.journal.begin(name)

    @keyword
    def record_check(self, check, status):
        self.journal.active["checks"][check] = status

    @keyword
    def require_successful_phase(self):
        result = self.journal.finish()
        if result["status"] != "PASS":
            raise AssertionError(f"{result['phase']}: {result['checks']}")

    @keyword
    def start_next_round(self):
        if not self.journal.next_round():
            return False
        self._same_cluster()
        name = f"round-{self.journal.rounds}.jsonl"
        self.soak.samples = self.cluster.output / name
        logger.console(f"Starting round {self.journal.rounds}")
        return True

    @keyword
    def finish_round(self):
        result = self.journal.finish(failed=self.journal.remaining() < 900)
        logger.console(f"Round {result['round']} {result['status']}")
        if result["status"] == "FAIL":
            # A fast failure must not flood the board or the cluster.
            time.sleep(max(0, 300 - (time.monotonic() - self.journal.started)))

    @keyword
    def require_all_rounds_passed(self):
        if not self.journal.rounds or self.journal.failures:
            raise AssertionError(f"{self.journal.rounds} rounds, "
                                 f"{self.journal.failures} failures")

    @keyword
    def close_soak(self, status):
        if not self.journal:
            return
        if self.journal.active:
            # A stalled upgrade can fail before the first ROCK inventory.
            if (self.journal.active["phase"] == "migration"
                    and "service_drift" not in self.journal.active):
                try:
                    self._same_cluster()
                    self._record_service_drift(
                        self.cluster.ceph_json("orch", "ps", "--refresh"))
                except Exception:
                    logger.warn("No final migration inventory available")
            self.journal.finish(failed=True)
        self.journal.begin("cleanup")
        self.journal.active.update(rounds=self.journal.rounds, overall="FAIL")
        try:
            # All service resources are inside the disposable VMs.
            self.finish(status)
        except Exception:
            self.journal.finish(failed=True)
            raise
        self.journal.active.update(overall=status)
        self.journal.finish()
