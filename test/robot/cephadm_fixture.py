"""Provision and tear down the three disposable LXD VMs used by Robot."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from threading import Event, Thread
import time
import uuid


GIB = 1024**3
HEARTBEAT_SECONDS = 30
WORK = "/root/ceph-feature-smoke"
# Official curl 8.24.0, pinned to the linux/amd64 manifest.
RGW_CURL_IMAGE = (
    "quay.io/curl/curl@sha256:"
    "dfbd2ed6ce77105eeb4d1311db1b852c8263bc77d14f69bc1324002f1bbfee3a"
)
GUESTS = {"quincy": "ubuntu:22.04", "squid": "ubuntu:24.04",
          "tentacle": "ubuntu:26.04"}


def rgw_tls_spec(series, port, pem=None):
    spec = {"ssl": True, "rgw_frontend_type": "beast",
            "rgw_frontend_port": port}
    if series in {"quincy", "squid"}:
        if not pem:
            raise ValueError("RGW needs a certificate and private key PEM")
        spec["rgw_frontend_ssl_certificate"] = pem
    else:
        spec["generate_cert"] = True
    return spec


def check_capacity(cpus, memory, disk, kvm):
    if cpus < 8 or memory < 24 * GIB or disk < 50 * GIB or not kvm:
        raise RuntimeError(
            "Need 8 CPUs, 24 GiB RAM, 50 GiB free disk and /dev/kvm; "
            f"found cpus={cpus}, ram={memory // GIB} GiB, "
            f"disk={disk // GIB} GiB, kvm={kvm}. No runner-size fallback.")


def image_reference(value):
    """Require registry references without URLs or embedded credentials."""
    error = ("Use a fully qualified image with a tag or sha256 digest, "
             "without credentials or a transport prefix")
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]*", value)
            or "://" in value):
        raise argparse.ArgumentTypeError(error)
    name, separator, digest = value.partition("@")
    registry, slash, path = name.partition("/")
    if (not slash or not path
            or not ("." in registry or ":" in registry
                    or registry == "localhost")):
        raise argparse.ArgumentTypeError(error)
    if separator and not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise argparse.ArgumentTypeError(error)
    leaf = path.rsplit("/", 1)[-1]
    if ":" in leaf:
        repository, tag = leaf.rsplit(":", 1)
        if not repository or not re.fullmatch(r"[\w][\w.-]{0,127}", tag):
            raise argparse.ArgumentTypeError(error)
    elif not separator:
        raise argparse.ArgumentTypeError(error)
    return value


def pinned_reference(value, digest):
    image_reference(value)
    name, separator, explicit = value.partition("@")
    if separator:
        digest = explicit
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise RuntimeError("Registry did not return a sha256 manifest digest")
    # A colon in the registry port is not an image tag separator.
    if ":" in name.rsplit("/", 1)[-1]:
        name = name.rsplit(":", 1)[0]
    return f"{name}@{digest}"


def daemons_ready(daemons, count, image):
    if len(daemons) != count:
        return False
    for daemon in daemons:
        if daemon.get("status_desc") != "running":
            return False
        # container_image_id can represent a config ID or a manifest digest,
        # depending on the engine. RepoDigests identify the actual image.
        digests = daemon.get("container_image_digests")
        if not isinstance(digests, list) or not digests:
            return False
        if image not in digests:
            name = daemon.get("daemon_name", daemon.get("daemon_id"))
            raise RuntimeError(
                f"Daemon is not using the candidate image: {name}")
    return True


def osds_ready(status, count):
    osds = status.get("osdmap", {})
    return all(osds.get(key) == count for key in
               ("num_osds", "num_up_osds", "num_in_osds"))


def python_frames(text):
    # Keep code locations only. Tracebacks can include credentials in source
    # lines, exception messages and local variables.
    return re.findall(
        r'File "(?:[^"\n]*/)?([\w.-]+\.py)", line (\d+), in ([\w<>]+)',
        text)


def crash_summary(report):
    summary = {
        key: report[key] for key in (
            "crash_id", "timestamp", "entity_name", "process_name",
            "mgr_module", "mgr_module_caller", "mgr_python_exception",
            "stack_sig")
        if isinstance(report.get(key), str)
        and re.fullmatch(r"[\w.:+-]{1,160}(?: \w+)?", report[key])
    }
    summary["frames"] = python_frames("\n".join(report.get("backtrace", [])))
    return summary


def wait_for(label, probe, timeout=360, interval=5):
    deadline = time.monotonic() + timeout
    last_error = "not ready"
    while True:
        try:
            value = probe()
            if value:
                return value
        except RuntimeError as error:
            last_error = str(error)
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out: {label}: {last_error}")
        time.sleep(interval)


class Commands:
    def __init__(self, output, progress=None):
        self.output = output
        self.output.mkdir(parents=True, exist_ok=True)
        self.secrets = set()
        self.progress = progress

    @contextmanager
    def activity(self, label):
        if not label or self.progress is None:
            yield
            return
        started = time.monotonic()
        finished = Event()

        def heartbeat():
            while not finished.wait(HEARTBEAT_SECONDS):
                elapsed = int(time.monotonic() - started)
                self.progress(f"[fixture] In progress: {label} ({elapsed}s)")

        self.progress(f"[fixture] {label}")
        worker = Thread(target=heartbeat, daemon=True)
        worker.start()
        try:
            yield
        finally:
            finished.set()
            worker.join()

    def redact(self, text):
        # Service-generated private keys can appear in daemon/monitor logs.
        text = re.sub(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?"
                      r"-----END [A-Z0-9 ]*PRIVATE KEY-----",
                      "[REDACTED PRIVATE KEY]", text)
        for secret in sorted(self.secrets, key=len, reverse=True):
            text = text.replace(secret, "[REDACTED]")
        return text

    def run(self, args, *, input=None, timeout=120, sensitive=False,
            label=None):
        display = ("<sensitive command>" if sensitive
                   else self.redact(shlex.join(args)))
        with (self.output / "commands.log").open("a") as log:
            log.write(f"\n$ {display}\n")
            log.flush()
            try:
                with self.activity(label):
                    result = subprocess.run(args, input=input, text=True,
                                            capture_output=True,
                                            timeout=timeout)
            except subprocess.TimeoutExpired:
                log.write("Command timed out\n")
                raise RuntimeError(f"Command timed out: {display}") from None
            if not sensitive:
                log.write(self.redact(result.stdout + result.stderr))
            if result.returncode:
                detail = ("" if sensitive
                          else self.redact(result.stderr)[-4000:])
                raise RuntimeError(
                    f"Exit {result.returncode}: {display}\n{detail}")
            return result.stdout


class Cluster:
    def __init__(self, rock, output, image=None, progress=None):
        self.rock = rock
        self.requested_image = image
        self.source_metadata = {}
        self.series = "tentacle"
        self.guest_image = GUESTS[self.series]
        self.output = output
        self.cmd = Commands(output, progress=progress)
        suffix = uuid.uuid4().hex[:8]
        self.prefix = f"cfsmoke-{suffix}"
        self.network = f"cfs{suffix}"
        self.nodes = [f"{self.prefix}-{n}" for n in range(3)]
        self.instances = []
        self.volumes = []
        self.rules = []
        self.network_created = False
        self.ips = {}
        self.image = ""

    def lxc(self, *args, **kwargs):
        return self.cmd.run(["lxc", *args], **kwargs)

    def node(self, name, *args, **kwargs):
        return self.lxc("exec", name, "--", *args, **kwargs)

    def script(self, name, text, *args, **kwargs):
        return self.node(name, "bash", "-euo", "pipefail", "-s", "--",
                         *args, input=text, **kwargs)

    def container(self, *args, **kwargs):
        return self.node(self.nodes[0], "cephadm", "--image", self.image,
                         "shell", "--mount", f"{WORK}:/work", "--",
                         *args, **kwargs)

    def rgw_curl(self, *args, credentials):
        # The fixture files are root-owned. Drop capabilities and keep the
        # writable bind mount scoped to this fixture's working directory.
        return self.node(
            self.nodes[0], "docker", "run", "--rm", "-i", "--network=host",
            "--user=0:0", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--read-only", "--volume", f"{WORK}:{WORK}", "--entrypoint",
            "curl", RGW_CURL_IMAGE, "--disable", "--config", "-", *args,
            input=f"user = {json.dumps(credentials)}\n", sensitive=True)

    def ceph(self, *args, **kwargs):
        return self.container("ceph", *args, **kwargs)

    def ceph_json(self, *args):
        return json.loads(self.ceph(*args, "--format=json"))

    def put(self, name, path, text):
        self.node(name, "bash", "-c", 'umask 077; cat > "$1"', "bash",
                  path, input=text, sensitive=True)

    def pin_image(self):
        # NFS and iSCSI are CEPH_IMAGE_TYPES on the supported releases;
        # they use the same container_image option as core and mirror daemons.
        self.ceph("config", "set", "global", "container_image", self.image)

    def configure_stray_checks(self):
        # Tentacle can retain a removed RGW in health for 30 minutes.
        # Recheck more often on these disposable guests. Never mute a check.
        option = "mgr/cephadm/stray_daemon_check_interval"
        if self.series == "tentacle":
            self.ceph("config", "set", "mgr", option, "30")

    def place_core_daemons(self):
        # A registered host is not necessarily schedulable yet. Observe
        # the default crash daemon on each host before naming it in a spec.
        hosts = set(self.nodes)

        def refreshed():
            rows = self.ceph_json("orch", "ps", "--daemon_type", "crash",
                                  "--refresh")
            pending = hosts - {row.get("hostname") for row in rows}
            if pending:
                raise RuntimeError("No crash daemon observed on: " +
                                   ", ".join(sorted(pending)))
            return daemons_ready(rows, len(hosts), self.image)

        with self.cmd.activity("Waiting for Cephadm to refresh every host"):
            # Jammy guests can need over six minutes for both new hosts.
            wait_for("running crash daemons on all fixture hosts", refreshed,
                     timeout=720 if self.series == "quincy" else 360)
        self.ceph("orch", "apply", "mon", "--placement",
                  "3 " + " ".join(self.nodes))
        self.ceph("orch", "apply", "mgr", "--placement",
                  "2 " + " ".join(self.nodes[:2]))

    def service_ready(self, name, count=1):
        wait_for(name, lambda: daemons_ready(self.ceph_json(
            "orch", "ps", "--service_name", name, "--refresh"),
            count, self.image))

    def remove_service(self, name, remove=None):
        if remove:
            remove()
        else:
            self.ceph("orch", "rm", name)
        wait_for(f"remove {name}", lambda: not self.ceph_json(
            "orch", "ps", "--service_name", name, "--refresh"))

    def resolve_source(self):
        if self.requested_image:
            image_reference(self.requested_image)
            source = f"docker://{self.requested_image}"
        else:
            source = f"oci-archive:{self.rock}"
        # Pick the guest and service configuration before creating any VMs.
        info = json.loads(self.cmd.run([
            "rockcraft.skopeo", "--override-arch", "amd64", "inspect",
            "--no-tags", source]))
        if info.get("Architecture") != "amd64" or info.get("Os") != "linux":
            raise RuntimeError("Expected a linux/amd64 candidate image")
        labels = info.get("Labels") or {}
        if labels.get("ceph") != "True":
            raise RuntimeError("Candidate lacks cephadm's ceph=True label")
        version = labels.get("org.opencontainers.image.version", "")
        self.series = {"17": "quincy", "19": "squid"}.get(
            version.partition(".")[0], "tentacle")
        self.guest_image = GUESTS[self.series]
        self.source_metadata = {"platform": "linux/amd64", "version": version}
        if self.requested_image:
            pinned = pinned_reference(self.requested_image, info["Digest"])
            self.source_metadata.update(requested_image=self.requested_image,
                                        source_image=pinned)
            return f"docker://{pinned}"
        manifest = info.get("Digest") or ""
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", manifest):
            raise RuntimeError("ROCK must have a sha256 manifest digest")
        digest = hashlib.sha256()
        with self.rock.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        self.source_metadata.update(rock=self.rock.name,
                                    archive_digest=manifest,
                                    sha256=digest.hexdigest())
        return source

    def mirror_candidate(self, source, tagged):
        copy = ["rockcraft.skopeo", "--insecure-policy", "--override-arch",
                "amd64", "copy", "--dest-tls-verify=false"]
        if source.startswith("oci-archive:"):
            expected_digest = self.source_metadata.get("archive_digest")
        else:
            expected_digest = source.rpartition("@")[2]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest or ""):
            raise RuntimeError("Candidate source must include its digest")
        copy.append("--preserve-digests")
        self.cmd.run([*copy, source, f"docker://{tagged}"], timeout=600,
                     label="Copying the candidate to the fixture registry")
        image_info = json.loads(self.cmd.run([
            "rockcraft.skopeo", "inspect", "--no-tags", "--tls-verify=false",
            f"docker://{tagged}"]))
        if (image_info.get("Labels") or {}).get("ceph") != "True":
            raise RuntimeError("Candidate lacks cephadm's ceph=True label")
        digest = image_info.get("Digest")
        if digest != expected_digest:
            raise RuntimeError(f"Candidate mirror digest {digest!r} does not "
                               f"match source digest {expected_digest}")
        return pinned_reference(tagged, digest or "")

    def prepare_iscsi_guest(self, name):
        # Jammy's minimal KVM kernel can lack target_core_user. Install
        # the generic HWE kernel on the disposable gateway VM only.
        if self.series != "quincy" or name != self.nodes[1]:
            return
        if self.node(name, "sh", "-c",
                     "modprobe -n target_core_user && echo ready || echo no"
                     ).strip() == "ready":
            return
        self.script(name, """
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y linux-generic-hwe-22.04
""", timeout=900, label="Installing the Jammy iSCSI guest kernel")
        self.lxc("restart", name, timeout=300)
        wait_for("restarted iSCSI guest",
                 lambda: self.node(name, "true", timeout=15) == "",
                 timeout=300)
        self.node(name, "cloud-init", "status", "--wait", timeout=300)
        self.node(name, "modprobe", "target_core_user")

    def sync_clocks(self):
        # Internet NTP is unreliable on runners. Use a common clock confined
        # to this fixture. Keep Ceph's normal clock skew checks enabled.
        seed, *peers = self.nodes
        address = self.ips[seed]
        config = f"local stratum 10\nbindaddress {address}\n"
        config += "".join(f"allow {self.ips[peer]}\n" for peer in peers)
        self.put(seed, "/etc/chrony/chrony.conf", config)
        self.node(seed, "systemctl", "restart", "chrony")
        for peer in peers:
            self.put(peer, "/etc/chrony/chrony.conf",
                     f"server {address} iburst minpoll 1 maxpoll 3\n"
                     "makestep 0.01 5\n")
            self.node(peer, "systemctl", "restart", "chrony")
        for peer in peers:
            self.node(peer, "chronyc", "waitsync", "45", "0.01", "0", "2",
                      timeout=100, label=f"Synchronizing {peer} to {seed}")

    def create_bridge(self):
        mode = os.getenv("CEPH_SMOKE_NETWORK", "host")
        if mode not in {"host", "lxd"}:
            raise ValueError("CEPH_SMOKE_NETWORK must be host or lxd")
        if self.lxc("remote", "get-default").strip() != "local":
            raise RuntimeError("Select the local LXD server for this fixture")
        if mode == "host" and os.geteuid() != 0:
            raise RuntimeError(
                "Use sudo or set CEPH_SMOKE_NETWORK=lxd for a managed bridge")
        self.lxc("network", "create", self.network, "ipv4.address=auto",
                 "ipv4.nat=true", "ipv4.firewall=true", "ipv6.address=none")
        self.network_created = True
        if mode == "lxd":
            return
        # CI runners may require additional forwarding rules on this bridge.
        for rule in (["-i", self.network, "-j", "ACCEPT"],
                     ["-o", self.network, "-m", "conntrack", "--ctstate",
                      "RELATED,ESTABLISHED", "-j", "ACCEPT"]):
            self.cmd.run(["iptables", "-I", "FORWARD", *rule])
            self.rules.append(rule)

    def provision(self):
        memory = int(next(
            line.split()[1]
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith("MemTotal:"))) * 1024
        check_capacity(len(os.sched_getaffinity(0)), memory,
                       shutil.disk_usage("/var/snap/lxd/common").free,
                       os.access("/dev/kvm", os.R_OK | os.W_OK))
        # Resolve before creating VMs, and never re-read a mutable source tag.
        with self.cmd.activity("Resolving the candidate image"):
            source = self.resolve_source()
        (self.output / "candidate.json").write_text(
            json.dumps(self.source_metadata, indent=2))
        self.create_bridge()
        for index, name in enumerate(self.nodes):
            self.lxc("init", "--vm", self.guest_image, name,
                     "--network", self.network, "--storage", "default",
                     "-c", "limits.cpu=2", "-c", "limits.memory=6GiB",
                     "-d", "root,size=15GiB", timeout=600,
                     label=f"Preparing VM {name}")
            self.instances.append(name)
            volume = f"{self.prefix}-osd{index}"
            self.lxc("storage", "volume", "create", "default", volume,
                     "size=8GiB", "--type", "block")
            self.volumes.append(volume)
            self.lxc("storage", "volume", "attach", "default", volume, name)
            self.lxc("start", name, label=f"Starting VM {name}")
        for name in self.nodes:
            with self.cmd.activity(f"Waiting for the LXD agent on {name}"):
                wait_for(f"agent {name}", lambda n=name: self.node(
                    n, "true", timeout=15) == "", timeout=300)
            self.node(name, "cloud-init", "status", "--wait", timeout=300,
                      label=f"Waiting for cloud-init on {name}")
            self.prepare_iscsi_guest(name)
            routes = json.loads(self.node(name, "ip", "-4", "-j", "route",
                                          "show", "default"))
            self.ips[name] = routes[0]["prefsrc"]
            self.script(name, """
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y docker.io openssh-server cephadm ceph-common \
  python3-ceph-common lvm2 chrony curl nfs-common kmod
systemctl enable --now docker ssh chrony
install -d -m 700 /root/.ssh /root/ceph-feature-smoke
""", timeout=900, label=f"Installing Ceph and runtime packages on {name}")
        self.sync_clocks()
        seed = self.nodes[0]
        registry = f"{self.ips[seed]}:5000"
        for name in self.nodes:
            self.put(name, "/etc/docker/daemon.json",
                     json.dumps({"insecure-registries": [registry]}))
            self.node(name, "systemctl", "restart", "docker")
        self.node(seed, "docker", "run", "-d", "--restart=always",
                  "--name", "registry", "-p", "5000:5000", "registry:2",
                  timeout=300, label="Starting the fixture registry")
        wait_for("registry", lambda: self.node(
            seed, "curl", "-fsS", f"http://{registry}/v2/") == "{}")
        tagged = f"{registry}/canonical/ceph:candidate"
        self.image = self.mirror_candidate(source, tagged)
        (self.output / "candidate.json").write_text(json.dumps({
            **self.source_metadata, "image": self.image,
            "manifest_digest": self.image.rpartition("@")[2],
            "series": self.series,
            "guest_image": self.guest_image, "nodes": self.ips}, indent=2))
        self.node(seed, "cephadm", "--image", self.image, "bootstrap",
                  "--mon-ip", self.ips[seed], "--skip-dashboard",
                  "--skip-monitoring-stack", timeout=900,
                  label="Bootstrapping Cephadm")
        self.pin_image()
        self.configure_stray_checks()
        # Keep this three-OSD fixture's tiny pools from growing between
        # scenarios. Set the default for service-created pools before turning
        # off autoscaling; leave the monitor's PG safety limit unchanged.
        self.ceph("config", "set", "mon", "osd_pool_default_pg_num", "8")
        self.ceph("osd", "pool", "set", "noautoscale")
        public_key = self.ceph("cephadm", "get-pub-key")
        for name in self.nodes[1:]:
            self.node(name, "bash", "-c",
                      "cat >> /root/.ssh/authorized_keys; "
                      "chmod 600 /root/.ssh/authorized_keys", input=public_key)
            self.ceph("orch", "host", "add", name, self.ips[name])
        self.place_core_daemons()
        # Fixed small-cache budget: these are functional, not throughput tests.
        self.ceph("config", "set", "osd", "osd_memory_target_autotune",
                  "false")
        self.ceph("config", "set", "osd", "osd_memory_target", str(2 * GIB))
        self.ceph("orch", "apply", "osd", "--all-available-devices")
        with self.cmd.activity("Waiting for the monitors and managers"):
            self.service_ready("mon", 3)
            self.service_ready("mgr", 2)
        with self.cmd.activity("Waiting for three candidate OSDs"):
            wait_for("3 OSDs up/in", lambda: osds_ready(
                self.ceph_json("status"), 3), timeout=600)
            wait_for("candidate OSDs", lambda: daemons_ready(self.ceph_json(
                "orch", "ps", "--daemon_type", "osd", "--refresh"),
                3, self.image))
        self.put(seed, f"{WORK}/payload", "ceph-container-feature-smoke\n")

    def pool(self, name):
        self.ceph("osd", "pool", "create", name, "8")
        self.ceph("osd", "pool", "set", name, "size", "3")

    def filesystem(self):
        self.ceph("mgr", "module", "enable", "volumes")
        filesystems = self.ceph_json("fs", "ls")
        if not any(fs["name"] == "smoke-fs" for fs in filesystems):
            self.ceph("fs", "volume", "create", "smoke-fs", "--placement",
                      f"1 {self.nodes[1]}")
        self.service_ready("mds.smoke-fs")
        wait_for("active MDS", lambda: any(
            info["state"] == "up:active" for info in self.ceph_json(
                "fs", "get", "smoke-fs")["mdsmap"]["info"].values()))

    def manager_url(self, module):
        return wait_for(f"{module} endpoint", lambda:
                        self.ceph_json("mgr", "services").get(module))

    def crash_reports(self):
        # ls includes archived crashes and the full metadata. Never log raw
        # crash reports, even in commands.log.
        reports = json.loads(self.ceph("crash", "ls", "--format=json",
                                       timeout=30, sensitive=True))
        if not isinstance(reports, list):
            raise ValueError("Expected a list of Ceph crash reports")
        return [crash_summary(report) for report in reports]

    def health_sample(self):
        health = json.loads(self.ceph("health", "detail", "--format=json",
                                      timeout=30))
        if not isinstance(health["checks"], dict):
            raise ValueError("Expected Ceph health checks keyed by ID")
        # A crash can reach a VM's spool before ceph-crash uploads it. These
        # guests are fresh, so every crash file belongs to this test.
        spools = []
        for name in self.nodes:
            if self.node(name, "find", "/var/lib/ceph", "-path",
                         "*/crash/*/meta", "-print", "-quit", timeout=15):
                spools.append(name)
        sample = {
            "timestamp": time.time(),
            "status": health["status"],
            "checks": sorted(health["checks"]),
            "crashes": len(self.crash_reports()),
            "crash_hosts": spools,
        }
        with (self.output / "ceph-health-samples.jsonl").open("a") as log:
            log.write(json.dumps(sample) + "\n")
        return sample

    def manager_diagnostics(self):
        # The standard journal tail usually misses startup. Extract only
        # exception types and Python frame locations from the initial manager.
        # journalctl --grep exits 1 for no matches, hiding a clean startup.
        # Keep the short-lived guest's journal out of the command log.
        journal = self.node(
            self.nodes[0], "journalctl", "-b", "--no-pager", "--quiet",
            "-o", "cat", "-u", "ceph-*@mgr.*", timeout=30, sensitive=True)
        if not journal.strip():
            raise RuntimeError("No manager journal entries available")
        return {
            "frames": python_frames(journal)[:200],
            "exceptions": re.findall(
                r"\b(\w+(?:Error|Exception)):", journal)[:200],
            "calls": re.findall(
                r"Exception calling (\w+) on ([\w-]+)", journal)[:200],
        }

    def diagnostics(self):
        probes = [("runner-memory", ["free", "-h"]),
                  ("runner-disk", ["df", "-h"]),
                  ("runner-kernel", ["journalctl", "--no-pager", "-k",
                                     "-n", "300"]),
                  ("lxd-instances", ["lxc", "list", self.prefix,
                                     "-c", "ns4t", "--format=csv"])]
        for name in self.instances:
            for label, args in (
                    ("journal", ["journalctl", "--no-pager", "-n", "1500",
                                 "-u", "ceph-*", "-u", "docker"]),
                    ("disks", ["lsblk", "-f"]),
                    ("clock", ["chronyc", "tracking"]),
                    ("kernel", ["journalctl", "--no-pager", "-k",
                                "-n", "300"]),
                    ("containers", ["docker", "ps", "-a"]),
                    ("memory", ["free", "-h"])):
                probes.append((f"{name}-{label}",
                               ["lxc", "exec", name, "--", *args]))
        for label, args in probes:
            try:
                text = self.cmd.run(args, timeout=30)
            except Exception as error:
                text = str(error)
            (self.output / f"{label}.txt").write_text(self.cmd.redact(text))
        if self.image:
            for name, probe in (("crashes", self.crash_reports),
                                ("manager-startup", self.manager_diagnostics)):
                try:
                    result = probe()
                except Exception as error:
                    result = {"unavailable": type(error).__name__}
                (self.output / f"ceph-{name}.json").write_text(
                    json.dumps(result, indent=2))
            for name, args in (
                    ("status", ["status"]), ("health", ["health", "detail"]),
                    ("hosts", ["orch", "host", "ls"]),
                    ("daemons", ["orch", "ps", "--refresh"]),
                    ("pools", ["osd", "pool", "ls", "detail"]),
                    ("modules", ["mgr", "module", "ls"])):
                try:
                    text = self.ceph(*args, "--format=json", timeout=30)
                except Exception as error:
                    text = str(error)
                (self.output / f"ceph-{name}.json").write_text(
                    self.cmd.redact(text))

    def should_retain(self, status, *, retain_on_failure):
        return (retain_on_failure and status == "FAIL"
                and bool(self.cleanup_commands()))

    def cleanup_commands(self):
        commands = []
        for name in reversed(self.instances):
            commands.append(["lxc", "delete", "--force", name])
        for name in reversed(self.volumes):
            commands.append(["lxc", "storage", "volume", "delete",
                             "default", name])
        for rule in self.rules:
            commands.append(["iptables", "-D", "FORWARD", *rule])
        if self.network_created:
            commands.append(["lxc", "network", "delete", self.network])
        return commands

    def write_cleanup_instructions(self):
        path = self.output / "cleanup.txt"
        lines = ["# Review and run on the LXD host after debugging:"]
        for args in self.cleanup_commands():
            # sudo's default PATH need not include LXD installed as a snap.
            if args[0] == "lxc":
                args = [shutil.which("lxc") or "lxc", *args[1:]]
            lines.append(shlex.join(["sudo", *args] if os.geteuid() == 0
                                    else args))
        path.write_text("\n".join(lines) + "\n")
        return path

    def cleanup(self):
        errors = []
        for args in self.cleanup_commands():
            try:
                self.cmd.run(args, timeout=60)
            except Exception as error:
                errors.append(str(error))
        return errors
