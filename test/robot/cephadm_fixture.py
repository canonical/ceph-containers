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
# Official registry:2, linux/amd64. Both mirrors serve this exact manifest.
REGISTRY = ("registry@sha256:"
            "46faa9a1ae6813194b53921a370f2f4f8c5e1aae228a89bceafef5847a6a3278")
BETA_RELEASES = {"quincy": ("17.2.", "ubuntu:22.04"),
                 "squid": ("19.2.", "ubuntu:24.04"),
                 "tentacle": ("20.2.", "ubuntu:26.04")}
IMAGE_MANIFESTS = {"application/vnd.oci.image.manifest.v1+json",
                   "application/vnd.docker.distribution.manifest.v2+json"}
TRANSIENT_HEALTH = {"MON_CLOCK_SKEW", "PG_AVAILABILITY", "PG_DEGRADED",
                    "CEPHADM_STRAY_DAEMON"}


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


def beta_target_digest(reference):
    repository, _, digest = image_reference(reference).partition("@")
    if repository != "ghcr.io/canonical/ceph" or not digest:
        raise ValueError("Use a pinned ghcr.io/canonical/ceph Beta manifest")
    return digest


def upgrade_in_progress(output, target):
    # Tentacle returns text when idle even with --format=json.
    if output.strip() == "There are no upgrades in progress currently.":
        return False
    status = json.loads(output)
    if (not isinstance(status, dict)
            or not isinstance(status.get("in_progress"), bool)
            or not isinstance(status.get("is_paused"), bool)
            or not isinstance(status.get("message"), str)):
        raise ValueError(f"Invalid Cephadm upgrade status: {status!r}")
    message = status["message"]
    if status["is_paused"] or message.startswith("Error:"):
        raise ValueError(f"Cephadm upgrade paused or failed: {message}")
    if status["in_progress"] and status.get("target_image") != target:
        raise ValueError("Cephadm upgrade reported an unexpected target: "
                         f"{status.get('target_image')!r}")
    return status["in_progress"]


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


def beta_core_ready(rows, hosts, image):
    for kind, count in (("mon", 3), ("mgr", 2), ("osd", 3)):
        placement = [row.get("hostname") for row in rows
                     if row.get("daemon_type") == kind]
        if len(placement) != count or len(set(placement)) != count:
            return False
    return (all(row.get("hostname") in hosts for row in rows)
            and daemons_ready(rows, len(rows), image))


def beta_health_ready(sample):
    if sample["crashes"] or sample["crash_hosts"]:
        raise ValueError(f"Cephadm recorded crashes: {sample}")
    if sample["status"] == "HEALTH_OK" and not sample["checks"]:
        return True
    if (sample["status"] == "HEALTH_WARN" and sample["checks"]
            and set(sample["checks"]) <= TRANSIENT_HEALTH):
        return False
    raise ValueError(f"Unexpected Cephadm health: {sample}")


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
        # An older Ceph CLI can echo the entire admin key on a parse error.
        text = re.sub(r"(type=key val=)[^\s:]+", r"\1[REDACTED]", text)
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
    vm_root = 15
    osd_size = 8

    def __init__(self, rock, output, image=None, progress=None, *,
                 beta_line=""):
        self.rock = rock
        self.requested_image = image
        self.beta_line = beta_line
        self.guest_image = "ubuntu:26.04"
        self.source_metadata = {}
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

    def ceph(self, *args, **kwargs):
        return self.container("ceph", *args, **kwargs)

    def ceph_json(self, *args):
        return json.loads(self.ceph(*args, "--format=json"))

    def put(self, name, path, text):
        self.node(name, "bash", "-c", 'umask 077; cat > "$1"', "bash",
                  path, input=text, sensitive=True)

    def pin_image(self):
        # Ceph 20.2 includes NFS and iSCSI in CEPH_IMAGE_TYPES; they use the
        # same container_image option as the core and mirror daemons.
        self.ceph("config", "set", "global", "container_image", self.image)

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
        if self.beta_line:
            if self.beta_line not in BETA_RELEASES:
                raise ValueError(f"Unsupported Beta release: {self.beta_line}")
            image = image_reference(self.requested_image)
            name, at, _ = image.partition("@")
            if not at or ":" in name.rsplit("/", 1)[-1]:
                raise ValueError("Beta requires a pinned manifest reference")
            manifest = json.loads(self.cmd.run([
                "rockcraft.skopeo", "inspect", "--raw", f"docker://{image}"]))
            if manifest.get("mediaType") not in IMAGE_MANIFESTS:
                raise ValueError("Beta requires a single image manifest")
        if self.requested_image:
            image_reference(self.requested_image)
            info = json.loads(self.cmd.run([
                "rockcraft.skopeo", "--override-arch", "amd64", "inspect",
                "--no-tags", f"docker://{self.requested_image}"]))
            if (info.get("Architecture") != "amd64"
                    or info.get("Os") != "linux"):
                raise RuntimeError("Expected a linux/amd64 candidate image")
            labels = info.get("Labels") or {}
            if labels.get("ceph") != "True":
                raise RuntimeError("Candidate lacks cephadm's ceph=True label")
            pinned = pinned_reference(self.requested_image, info["Digest"])
            self.source_metadata = {"requested_image": self.requested_image,
                                    "source_image": pinned,
                                    "platform": "linux/amd64"}
            if self.beta_line:
                prefix, self.guest_image = BETA_RELEASES[self.beta_line]
                version = labels.get("org.opencontainers.image.version") or ""
                if not re.fullmatch(re.escape(prefix) + r"[0-9]+", version):
                    raise ValueError(
                        f"{self.beta_line} image has version {version!r}")
                if info["Digest"] != pinned.rpartition("@")[2]:
                    raise ValueError("Registry returned a different digest")
                self.source_metadata.update(series=self.beta_line,
                                            version=version,
                                            guest_image=self.guest_image)
            return f"docker://{pinned}"
        digest = hashlib.sha256()
        with self.rock.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        self.source_metadata = {"rock": self.rock.name,
                                "sha256": digest.hexdigest()}
        return f"oci-archive:{self.rock}"

    def mirror_candidate(self, source, tagged):
        copy = ["rockcraft.skopeo", "--insecure-policy", "--override-arch",
                "amd64", "copy", "--dest-tls-verify=false"]
        expected_digest = None
        if source.startswith("docker://"):
            expected_digest = source.rpartition("@")[2]
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest):
                raise RuntimeError("Registry source must include its digest")
            copy.append("--preserve-digests")
        self.cmd.run([*copy, source, f"docker://{tagged}"], timeout=600,
                     label="Copying the candidate to the fixture registry")
        image_info = json.loads(self.cmd.run([
            "rockcraft.skopeo", "inspect", "--no-tags", "--tls-verify=false",
            f"docker://{tagged}"]))
        if (image_info.get("Labels") or {}).get("ceph") != "True":
            raise RuntimeError("Candidate lacks cephadm's ceph=True label")
        digest = image_info.get("Digest")
        if expected_digest is not None and digest != expected_digest:
            raise RuntimeError(f"Candidate mirror digest {digest!r} does not "
                               f"match source digest {expected_digest}")
        return pinned_reference(tagged, digest or "")

    def start_registry(self):
        seed = self.nodes[0]
        image = "public.ecr.aws/docker/library/" + REGISTRY
        try:
            self.node(seed, "docker", "pull", image, timeout=90)
        except RuntimeError:
            image = "mirror.gcr.io/library/" + REGISTRY
            self.node(seed, "docker", "pull", image, timeout=90)
        # Only a pull can fall back. Start the registry exactly once.
        self.node(seed, "docker", "run", "--pull=never", "-d",
                  "--restart=always", "--name", "registry", "-p", "5000:5000",
                  image, timeout=300, label="Starting the fixture registry")

    def create_guests(self):
        for index, name in enumerate(self.nodes):
            self.lxc("init", "--vm", self.guest_image, name,
                     "--network", self.network, "--storage", "default",
                     "-c", "limits.cpu=2", "-c", "limits.memory=6GiB",
                     "-d", f"root,size={self.vm_root}GiB", timeout=600,
                     label=f"Preparing VM {name}")
            self.instances.append(name)
            volume = f"{self.prefix}-osd{index}"
            self.lxc("storage", "volume", "create", "default", volume,
                     f"size={self.osd_size}GiB", "--type", "block")
            self.volumes.append(volume)
            self.lxc("storage", "volume", "attach", "default", volume, name,
                     f"osd{index}")
            self.lxc("start", name, label=f"Starting VM {name}")

    def deploy_osds(self):
        self.ceph("orch", "apply", "osd", "--all-available-devices")

    def prepare_guest(self, name):
        with self.cmd.activity(f"Waiting for the LXD agent on {name}"):
            wait_for(f"agent {name}", lambda: self.node(
                name, "true", timeout=15) == "", timeout=300)
        self.node(name, "cloud-init", "status", "--wait", timeout=300,
                  label=f"Waiting for cloud-init on {name}")

    def bootstrap(self, *options):
        seed = self.nodes[0]
        self.node(seed, "cephadm", "--image", self.image, "bootstrap",
                  "--mon-ip", self.ips[seed], "--skip-dashboard",
                  "--skip-monitoring-stack", *options, timeout=900,
                  label="Bootstrapping Cephadm")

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
        if self.beta_line:
            if self.lxc("remote", "get-default").strip() != "local":
                raise RuntimeError("Select the local LXD server for Beta")
        (self.output / "candidate.json").write_text(
            json.dumps(self.source_metadata, indent=2))
        self.lxc("network", "create", self.network, "ipv4.address=auto",
                 "ipv4.nat=true", "ipv6.address=none")
        self.network_created = True
        # Scope firewall changes to our bridge; never flush the host firewall.
        for rule in (["-i", self.network, "-j", "ACCEPT"],
                     ["-o", self.network, "-m", "conntrack", "--ctstate",
                      "RELATED,ESTABLISHED", "-j", "ACCEPT"]):
            self.cmd.run(["iptables", "-w", "30", "-I", "FORWARD", *rule])
            self.rules.append(rule)
        self.create_guests()
        for name in self.nodes:
            self.prepare_guest(name)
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
        seed = self.nodes[0]
        if self.beta_line:
            self.sync_clocks()
        registry = f"{self.ips[seed]}:5000"
        for name in self.nodes:
            self.put(name, "/etc/docker/daemon.json",
                     json.dumps({"insecure-registries": [registry]}))
            self.node(name, "systemctl", "restart", "docker")
        self.start_registry()
        wait_for("registry", lambda: self.node(
            seed, "curl", "-fsS", f"http://{registry}/v2/") == "{}")
        tagged = f"{registry}/canonical/ceph:candidate"
        self.image = self.mirror_candidate(source, tagged)
        (self.output / "candidate.json").write_text(json.dumps({
            **self.source_metadata, "image": self.image,
            "manifest_digest": self.image.rpartition("@")[2],
            "nodes": self.ips}, indent=2))
        self.bootstrap()
        self.pin_image()
        if self.beta_line == "tentacle":
            self.ceph("config", "set", "mgr",
                      "mgr/cephadm/stray_daemon_check_interval", "30")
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
        if self.beta_line:
            # A registered host may still need a Cephadm refresh to schedule.
            with self.cmd.activity("Waiting for the Cephadm host refresh"):
                wait_for("running crash daemons on all fixture hosts",
                         self.crash_daemons_ready,
                         timeout=720 if self.beta_line == "quincy" else 360)
        self.ceph("orch", "apply", "mon", "--placement",
                  "3 " + " ".join(self.nodes))
        self.ceph("orch", "apply", "mgr", "--placement",
                  "2 " + " ".join(self.nodes[:2]))
        # Fixed small-cache budget: these are functional, not throughput tests.
        self.ceph("config", "set", "osd", "osd_memory_target_autotune",
                  "false")
        self.ceph("config", "set", "osd", "osd_memory_target", str(2 * GIB))
        self.deploy_osds()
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

    def sync_clocks(self):
        # Synchronize over the private bridge without weakening skew checks.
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

    def crash_daemons_ready(self):
        rows = self.ceph_json("orch", "ps", "--daemon_type", "crash",
                              "--refresh")
        return ({row.get("hostname") for row in rows} == set(self.nodes)
                and daemons_ready(rows, len(self.nodes), self.image))

    def beta_cluster_digest(self, image=None, *, rows=None):
        image = image or self.image
        if rows is None:
            rows = self.ceph_json("orch", "ps", "--refresh")
        if not beta_core_ready(rows, self.nodes, image):
            raise RuntimeError("Core daemons are not ready on three hosts")
        monitors = {row["daemon_id"] for row in rows
                    if row["daemon_type"] == "mon"}
        quorum = self.ceph_json("quorum_status")["quorum_names"]
        if len(monitors) != 3 or len(quorum) != 3 or set(quorum) != monitors:
            raise RuntimeError(
                f"Expected three monitors in quorum, got {quorum}")
        if not osds_ready(self.ceph_json("status"), len(self.nodes)):
            raise RuntimeError("Expected three OSDs up and in")
        return image.rpartition("@")[2]

    def health_sample(self):
        health = json.loads(self.ceph("health", "detail", "--format=json",
                                      timeout=30))
        # Include archived reports, and keep full crash metadata out of logs.
        reports = json.loads(self.ceph("crash", "ls", "--format=json",
                                       timeout=30, sensitive=True))
        if (not isinstance(health.get("checks"), dict)
                or not isinstance(reports, list)):
            raise ValueError("Unexpected Ceph health or crash report format")
        crash_hosts = [name for name in self.nodes if self.node(
            name, "find", "/var/lib/ceph", "-type", "f", "-path",
            "*/crash/*", "-print", "-quit", timeout=15, sensitive=True)]
        sample = {"timestamp": time.time(), "status": health["status"],
                  "checks": sorted(health["checks"]), "crashes": len(reports),
                  "crash_hosts": crash_hosts}
        with (self.output / "ceph-health-samples.jsonl").open("a") as log:
            log.write(json.dumps(sample) + "\n")
        return sample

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

    def cleanup_commands(self):
        commands = []
        for name in reversed(self.instances):
            commands.append(["lxc", "delete", "--force", name])
        for name in reversed(self.volumes):
            commands.append(["lxc", "storage", "volume", "delete",
                             "default", name])
        for rule in self.rules:
            commands.append(["iptables", "-w", "30", "-D", "FORWARD", *rule])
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
            lines.append(shlex.join(["sudo", *args]))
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
