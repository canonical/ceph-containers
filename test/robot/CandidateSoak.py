"""Run the same timed RADOS probes on the two live Beta fixtures."""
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

from cephadm_fixture import WORK, beta_health_ready

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rook_smoke import healthy, require  # noqa: E402


# BusyBox 1.37.0-musl, linux/amd64. The server never sets the clock.
NTP_IMAGE = (
    "docker.io/library/busybox@sha256:"
    "47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a")


def clock_ready(status, source):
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
        return status["fsid"], c.beta_cluster_digest()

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

    def inspect(self, phase):
        c = self.cluster
        status = c._ceph("status")
        if "MON_CLOCK_SKEW" in status["health"]["checks"]:
            try:
                c._save("time-sync-" + phase, c._ceph("time-sync-status"))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                logger.warn(f"Could not record monitor offsets: {error}")
        healthy(status)
        return status["fsid"], c.inspect_running_cluster(phase)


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
            cmd = "LC_ALL=C timedatectl timesync-status"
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
        require(self.fsid and self.source == image.split("@")[1],
                "Initial image or cluster identity mismatch")
        self.baseline = self.previous = self._write_and_read()
        self.start = time.monotonic()

    def _write_and_read(self):
        name = "probe-" + uuid4().hex
        data = self.io.write(name)
        require(self.io.read(name) == data, "Fresh RADOS readback failed")
        return name, data

    @keyword
    def verify_cluster_and_data(self, image, phase):
        fsid, digest = self.io.inspect(phase)
        require(fsid == self.fsid, "Cluster identity changed")
        require(digest == image.split("@")[1], "Running digest changed")
        for name, data in dict([self.baseline, self.previous]).items():
            require(self.io.read(name) == data, f"Data changed for {name}")
        self.previous = self._write_and_read()
        sample = dict(client=self.client, phase=phase, fsid=fsid,
                      source=self.source, digest=digest,
                      health="HEALTH_OK", object=self.previous[0])
        if self.client == "rook":
            sample["acting"] = self.io.placement(sample["object"])
        sample.update(time=time.time(), elapsed=time.monotonic() - self.start)
        with self.samples.open("a") as log:
            print(json.dumps(sample), file=log)
        logger.console(f"{phase}: HEALTH_OK, RADOS readback passed")

    @keyword
    def observe_the_cluster(self, image, seconds: int, interval: int):
        require(0 < interval <= seconds, "Invalid sampling interval")
        self.start = time.monotonic()
        for due in range(0, seconds + interval, interval):
            deadline = self.start + min(due, seconds)
            time.sleep(max(0, deadline - time.monotonic()))
            require(time.monotonic() < deadline + interval,
                    "Missed a complete sample interval")
            self.verify_cluster_and_data(image, f"sample-{min(due, seconds)}")
        return time.monotonic() - self.start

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
