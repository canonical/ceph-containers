"""Run the same timed RADOS workload on the two live Beta fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

from robot.api import logger
from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn

from candidate_io import CHECKPOINT, CYCLES, DURATION, WINDOW
from cephadm_fixture import WORK, beta_health_ready

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rook_smoke import TOOLBOX, healthy, require  # noqa: E402


PROGRAM = Path(__file__).with_name("candidate_io.py").read_text()
WORKLOAD_CONTAINER = "candidate-workload"
# BusyBox 1.37.0-musl, linux/amd64. The server never sets the clock.
NTP_IMAGE = (
    "public.ecr.aws/docker/library/busybox@sha256:"
    "47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a")


def clock_ready(status, source):
    status = re.sub(r"\x1b\[[0-9;]*m", "", status)
    packets = re.search(r"Packet count:\s+(\d+)", status)
    offset = re.search(r"Offset:\s+[+-]?(\d+(?:\.\d+)?)(us|ms)?\s", status)
    if not packets or int(packets[1]) < 2 or not offset:
        return False
    limit = {"us": 10000, "ms": 10, None: 0.01}[offset[2]]
    return f"Server: {source} " in status and float(offset[1]) < limit


class Cephadm:
    def __init__(self, cluster):
        self.cluster = cluster

    def inspect(self, phase):
        c = self.cluster
        status = c.ceph_json("status")
        healthy(status)
        require(beta_health_ready(c.health_sample()), "Unhealthy Cephadm")
        rows = c.ceph_json("orch", "ps", "--refresh")
        digest = c.beta_cluster_digest(rows=rows)
        self.daemons = {r["daemon_name"]: (r["container_id"], r["started"])
                        for r in rows
                        if r["daemon_type"] in ("mon", "mgr", "osd")}
        self.disk = status["pgmap"]["bytes_used"]
        return status["fsid"], digest

    @contextmanager
    def workload_session(self):
        c = self.cluster
        seed = c.nodes[0]
        c.node(seed, "docker", "run", "--detach", "--pull=never",
               "--name", WORKLOAD_CONTAINER, "--network", "host",
               "--mount", "type=bind,src=/etc/ceph/ceph.conf,"
               "dst=/etc/ceph/ceph.conf,readonly",
               "--mount", "type=bind,src=/etc/ceph/ceph.client.admin.keyring,"
               "dst=/etc/ceph/ceph.client.admin.keyring,readonly",
               "--entrypoint", "/usr/bin/sleep", c.image, "infinity")
        try:
            yield
        finally:
            c.node(seed, "docker", "rm", "--force", WORKLOAD_CONTAINER)

    def workload(self, fsid, prefix):
        c = self.cluster
        return json.loads(c.node(
            c.nodes[0], "docker", "exec", WORKLOAD_CONTAINER, "python3", "-c",
            PROGRAM, "smoke-rbd", fsid, prefix, timeout=50))

    def remove(self, name):
        self.cluster.container("rados", "-p", "smoke-rbd", "rm", name)

    def write(self, name):
        c = self.cluster
        data = uuid4().hex
        c.put(c.nodes[0], f"{WORK}/probe", data)
        c.container("rados", "-p", "smoke-rbd", "put", name, "/work/probe")
        return data

    def read(self, name):
        c = self.cluster
        c.node(c.nodes[0], "rm", "-f", f"{WORK}/readback")
        c.container("rados", "-p", "smoke-rbd", "get", name, "/work/readback")
        return c.node(c.nodes[0], "cat", f"{WORK}/readback")


class Rook:
    def __init__(self, cluster):
        self.cluster = cluster
        self.write = cluster.write_test_object
        self.read = cluster.read_test_object
        self.placement = cluster.verify_object_placement

    def workload_session(self):
        return nullcontext()

    def workload(self, fsid, prefix):
        return json.loads(self.cluster._kubectl(
            "exec", TOOLBOX, "--", "python3", "-c", PROGRAM,
            "replicapool", fsid, prefix, timeout=50))

    def remove(self, name):
        self.cluster._kubectl("exec", TOOLBOX, "--", "rados", "-p",
                              "replicapool", "rm", name)

    def check_health(self, status, phase):
        c = self.cluster
        if "MON_CLOCK_SKEW" in status["health"]["checks"]:
            try:
                c._save("time-sync-" + phase, c._ceph("time-sync-status"))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                logger.warn(f"Could not record monitor offsets: {error}")
        healthy(status)

    def inspect(self, phase):
        status = self.cluster._ceph("status")
        self.check_health(status, phase)
        digest = self.cluster.inspect_running_cluster(phase)
        self.daemons = self.cluster.core_containers
        self.disk = status["pgmap"]["bytes_used"]
        return status["fsid"], digest


@library(scope="TEST", auto_keywords=False)
class CandidateSoak:
    def _ssh(self, node, command):
        return self.rook._run("minikube", "-p", self.rook.profile, "ssh",
                              "--node", node, "--", command)

    @keyword
    def start_a_private_rook_time_source(self):
        self.rook = r = BuiltIn().get_library_instance("Rook")
        self.source_ip = IPv4Address(r._run(
            "minikube", "-p", r.profile, "ip").decode().strip())
        self.peers = sorted(r.nodes - {r.profile})
        self._ssh(
            r.profile, "sudo systemctl mask --runtime --now systemd-timesyncd"
            " && sudo docker run -d --read-only --cap-drop=ALL"
            " --cap-add=NET_BIND_SERVICE"
            f" -p {self.source_ip}:123:123/udp {NTP_IMAGE} ntpd -nwl")
        for node in self.peers:
            self._ssh(
                node, f"printf '[Time]\\nNTP={self.source_ip}\\nFallbackNTP="
                "\\nPollIntervalMinSec=16\\nPollIntervalMaxSec=16\\n'"
                " | sudo tee /etc/systemd/timesyncd.conf >/dev/null"
                " && sudo systemctl restart systemd-timesyncd")

    @keyword
    def rook_clocks_are_synchronized(self):
        for node in self.peers:
            cmd = ("LC_ALL=C SYSTEMD_COLORS=0 "
                   "timedatectl --no-pager timesync-status")
            status = self._ssh(node, cmd).decode()
            (self.rook.out / f"clock-{node}.txt").write_text(status)
            require(clock_ready(status, self.source_ip),
                    f"{node} not synchronized to {self.source_ip}: {status}")

    @keyword
    def seed_persistent_data(self, client, image, output):
        require(client in ("rook", "cephadm"), "Unknown cluster client")
        self.client = client
        get = BuiltIn().get_library_instance
        self.io = (Rook(get("Rook")) if client == "rook"
                   else Cephadm(get("CephadmSteps").cluster))
        self.samples = Path(output) / "samples.jsonl"
        self.fsid, self.source = self.io.inspect("initial")
        self.daemons = self.io.daemons
        require(self.fsid and self.source == image.split("@")[1],
                "Initial image or cluster identity mismatch")
        self.baseline = self.previous = self._write_and_read()
        self.start = time.monotonic()

    def _write_and_read(self):
        name = "probe-" + uuid4().hex
        data = self.io.write(name)
        require(self.io.read(name) == data, "Fresh RADOS readback failed")
        return name, data

    def _resources(self):
        # CPU counters are cumulative ticks. Keep the raw readings for trends.
        cmd = ("awk '/^cpu / {print $2+$3+$4+$7+$8, $5+$6} "
               "/^MemAvailable:/ {print $2}' /proc/stat /proc/meminfo")
        c = self.io.cluster
        readings = {}
        for node in sorted(c.nodes):
            raw = (self._ssh(node, cmd) if self.client == "rook"
                   else c.node(node, "sh", "-c", cmd))
            busy, idle, avail = map(int, raw.split())
            readings[node] = dict(busy_ticks=busy, idle_ticks=idle,
                                  available_kib=avail)
        return readings

    @keyword
    def verify_cluster_and_data(self, image, phase, cycles=None):
        fsid, digest = self.io.inspect(phase)
        require(fsid == self.fsid, "Cluster identity changed")
        require(digest == image.split("@")[1], "Running digest changed")
        if phase == "upgraded":
            # The rollout replaces daemons. Keep the Stable probe and FSID,
            # but detect subsequent restarts against the new Beta containers.
            self.daemons = self.io.daemons
        else:
            require(self.io.daemons == self.daemons,
                    f"Core daemons restarted or changed at {phase}")
        for name, data in dict([self.baseline, self.previous]).items():
            require(self.io.read(name) == data, f"Data changed for {name}")
        # Keep the last verified object until a replacement is readable.
        previous, self.previous = self.previous, self._write_and_read()
        if previous != self.baseline:
            self.io.remove(previous[0])
        sample = dict(client=self.client, phase=phase, fsid=fsid,
                      source=self.source, digest=digest,
                      health="HEALTH_OK", baseline=self.baseline[0],
                      object=self.previous[0])
        if self.client == "rook":
            sample["acting"] = self.io.placement(sample["object"])
        if phase != "upgraded":
            sample.update(cycles=cycles, nodes=self._resources(),
                          bytes_used=self.io.disk)
        sample.update(time=time.time(), elapsed=time.monotonic() - self.start)
        with self.samples.open("a") as log:
            print(json.dumps(sample), file=log)
        logger.console(f"{phase}: HEALTH_OK, RADOS readback passed")

    @keyword
    def exercise_the_cluster(self, image):
        completed = 0
        prefix = "probe-io-" + uuid4().hex
        # Keep the 30-second batches running during slower Cephadm refreshes.
        # Join the checkpoint worker before the final readback or teardown.
        with (self.io.workload_session(),
              ThreadPoolExecutor(max_workers=1) as worker):
            self.start = time.monotonic()
            checkpoint = None
            for due in range(0, DURATION + 1, WINDOW):
                self._wait_for_window(due)
                if checkpoint is not None and checkpoint.done():
                    checkpoint.result()
                    checkpoint = None
                if due % CHECKPOINT == 0:
                    require(checkpoint is None,
                            f"Checkpoint at {due - CHECKPOINT}s still running "
                            f"at {due}s")
                    if due == DURATION:
                        break
                    checkpoint = worker.submit(
                        self.verify_cluster_and_data, image, f"sample-{due}",
                        completed)
                result = self.io.workload(self.fsid, prefix)
                status = result["status"]
                require(status["fsid"] == self.fsid, "Cluster ID changed")
                if self.client == "rook":
                    self.io.check_health(status, f"health-{due}")
                else:
                    healthy(status)
                count = result["cycles"]
                require(count == CYCLES, f"Short I/O batch at {due}s: {count}")
                completed += count
                elapsed = time.monotonic() - self.start - due
                logger.info(f"{due}s: HEALTH_OK under load, "
                            f"{completed} verified cycles complete "
                            f"({elapsed:.1f}s after scheduled start)")
        self.verify_cluster_and_data(image, f"sample-{DURATION}", completed)
        return time.monotonic() - self.start, completed

    def _wait_for_window(self, due):
        deadline = self.start + due
        time.sleep(max(0, deadline - time.monotonic()))
        require(time.monotonic() < deadline + WINDOW,
                f"Missed a complete sample interval at {due}s")

    @keyword
    def remove_rook_and_check_the_host(self):
        rook = BuiltIn().get_library_instance("Rook")
        work = rook.work
        rook.collect_diagnostics_and_delete_nodes()
        if work:
            domains = subprocess.check_output(
                ["virsh", "-c", "qemu:///system", "list", "--all", "--name"],
                text=True, timeout=60)
            require(not work.exists() and rook.profile not in domains,
                    "Rook VMs or disk directory remain on the runner")
