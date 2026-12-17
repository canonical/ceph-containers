"""Three-VM Rook Beta fixture. Run through test/robot/beta.robot."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from ceph_release import (  # noqa: E402
    DIGEST, IMAGE_MEDIA_TYPES, IMAGE_REPO, RELEASES, Registry,
)

ROBOT_DIR = Path(__file__).resolve().parents[1] / "robot"
GIB = 1024 ** 3
ROLES = {"mon": "mon", "mgr": "mgr", "osd": "osd", "tools": "rook-ceph-tools",
         "crashcollector": "ceph-crash", "exporter": "ceph-exporter"}
TOOLBOX = "deploy/rook-ceph-tools"
EXPORTER_PROBE = """from urllib.request import urlopen
for line in urlopen("http://127.0.0.1:9926/metrics", timeout=5):
    if line.startswith(b"ceph_daemon_socket_up{"):
        print(line.decode().strip())
"""


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def worker_label_race(log, profile):
    return any(f'error applying worker node "{node}" label:' in log and
               f'NotFound): nodes "{profile}-{node}" not found' in log
               for node in ("m02", "m03"))


def storage_disk(devices, domain):
    """Select the blank guest disk and list both of the VM's backing files."""
    candidates = [d["name"] for d in devices["blockdevices"]
                  if d["type"] == "disk" and d["ro"] in (False, "0")
                  and not d.get("children") and not d["fstype"]
                  and not d["mountpoint"] and int(d["size"]) >= 5 * GIB]
    require(len(candidates) == 1, f"Ambiguous free disks: {candidates}")
    device = candidates[0]
    require(re.fullmatch(r"/dev/[a-z]+[0-9]*", device), f"Bad disk: {device}")
    xml = ElementTree.fromstring(domain)
    disks = xml.findall("./devices/disk[@device='disk']")
    files = [disk.find("source").get("file") for disk in disks]
    # Libvirt hda/hdd appear as vda/vdb in Linux. Check every backing file.
    count = sum(d["type"] == "disk" for d in devices["blockdevices"])
    require(len(files) == count == 2 and
            all(f and Path(f).is_absolute() for f in files),
            "Expected two file-backed VM disks")
    return device, files


def running_container(pod, container):
    spec, = [c for c in pod["spec"]["containers"] if c["name"] == container]
    statuses = pod["status"].get("containerStatuses", [])
    status, = [c for c in statuses if c["name"] == container]
    name = pod["metadata"]["name"]
    require(not pod["metadata"].get("deletionTimestamp") and status["ready"]
            and "running" in status["state"] and status["restartCount"] == 0,
            f"{name}/{container} is terminating, unready or restarted")
    return spec["image"], status["imageID"].removeprefix("docker-pullable://")


def pinned_workloads(pods, nodes, image, line):
    roles = {role: [] for role in ROLES}
    for pod in pods:
        labels = pod["metadata"].get("labels", {})
        role = labels.get("app", "").removeprefix("rook-ceph-")
        if role not in roles:
            continue
        name = pod["metadata"]["name"]
        requested, observed = running_container(pod, ROLES[role])
        require(requested == observed == image, f"{name} runs {observed}, "
                f"requested {requested}, expected {image}")
        roles[role].append({"pod": name, "node": pod["spec"]["nodeName"],
                            "osd": labels.get("ceph-osd-id"),
                            "imageID": observed})
    per_node = ["mon", "osd", "crashcollector"]
    if line == "tentacle":
        per_node.append("exporter")
    for role in per_node:
        require(sorted(p["node"] for p in roles[role]) == sorted(nodes),
                f"Expected one {role} per node: {roles[role]}")
    for role in ("mgr", "tools"):
        require(len(roles[role]) == 1, f"Expected one {role}: {roles[role]}")
    if line == "squid":
        require(not roles["exporter"], "Unexpected Squid exporter")
    return roles


def storage_hosts(tree, osds):
    entries = [(osd, node["name"]) for node in tree["nodes"]
               if node["type"] == "host" for osd in node["children"]]
    hosts = dict(entries)
    observed = {int(p["osd"]): p["node"] for p in osds}
    require(len(entries) == len(hosts) == len(set(hosts.values())) == 3
            and hosts == observed, f"CRUSH host map {hosts}, pods {observed}")
    return hosts


def verify_replicas(mapping, hosts, nodes):
    acting = mapping["acting"]
    require(len(acting) == 3 and {hosts.get(n) for n in acting} == nodes,
            f"Misplaced replicas: {mapping}")


def check_crash_access(access):
    require(access["uid"] == access["ceph_uid"] != 0
            and access["gid"] == access["ceph_gid"]
            and all(access[d][k] for d in ("spool", "posted")
                    for k in ("directory", "read", "write", "search"))
            and access["crash_files"] == 0, f"Unverified crash spool {access}")


def healthy(status):
    health = status["health"]
    require(health["status"] == "HEALTH_OK" and not health["mutes"]
            and not health["checks"], f"Ceph health: {health}")
    require(len(set(status["quorum"])) == 3 and status["mgrmap"]["available"],
            "Expected three monitors in quorum and an available manager")
    osds = status["osdmap"]
    require(all(osds[k] == 3 for k in ("num_osds", "num_up_osds",
                                       "num_in_osds")), f"OSD counts: {osds}")
    pgs = status["pgmap"]["pgs_by_state"]
    require(pgs and all(pg["state_name"] == "active+clean" for pg in pgs),
            f"Unclean PGs: {pgs}")


class RookBeta:
    ROBOT_LIBRARY_SCOPE = "TEST"
    ROBOT_AUTO_KEYWORDS = True

    def __init__(self):
        self.work = None
        self.started = False

    def _save(self, name, value):
        path = self.out / f"{name}.json"
        path.write_text(json.dumps(value, indent=2) + "\n")
        return value

    def _run(self, *args, timeout=60, data=None, log=None):
        opts = dict(cwd=self.work, env=self.env, input=data, timeout=timeout,
                    check=True)
        if log:
            with (self.out / log).open("w") as stream:
                subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT,
                               **opts)
            return
        return subprocess.run(args, stdout=subprocess.PIPE, **opts).stdout

    def _kubectl(self, *args, **kwargs):
        return self._run("kubectl", "--context", self.profile, "-n",
                         "rook-ceph", *args, **kwargs)

    def _get(self, resource):
        return json.loads(self._kubectl("get", resource, "-o", "json"))

    def _ceph(self, *args):
        return json.loads(self._kubectl("exec", TOOLBOX, "--", "ceph",
                                        *args, "-f", "json"))

    def _nodes(self, phase):
        nodes = self._save("nodes-" + phase, self._get("nodes"))["items"]
        names = {node["metadata"]["name"] for node in nodes}
        expected = {self.profile + suffix for suffix in ("", "-m02", "-m03")}
        require(names == expected, f"Unexpected Kubernetes nodes: {names}")
        boot_ids = set()
        for node in nodes:
            status = node["status"]
            info = status["nodeInfo"]
            require(info["kubeletVersion"] == self.policy.kubernetes
                    and any(c["type"] == "Ready" and c["status"] == "True"
                            for c in status["conditions"]),
                    f"Node not ready: {node['metadata']['name']}")
            boot_ids.add(info["bootID"])
        require(len(boot_ids) == 3 and "" not in boot_ids, "Shared VM boot ID")
        return names

    def start_nodes(self, line, image, output):
        Path(output, "rook.digest").unlink(missing_ok=True)
        self.out = Path(tempfile.mkdtemp(prefix="rook-", dir=output)).resolve()
        self.line, self.image, self.policy = line, image, RELEASES[line]
        digest = image.removeprefix(IMAGE_REPO + "@")
        require(image == f"{IMAGE_REPO}@{digest}" and DIGEST.fullmatch(digest),
                "Expected a pinned canonical image")
        registry = Registry(IMAGE_REPO)
        observed, media = registry.manifest(digest)
        config = registry.config(digest)
        labels = config["config"]["Labels"]
        self.version = labels["org.opencontainers.image.version"]
        require(observed == digest and media in IMAGE_MEDIA_TYPES
                and config["os"] == "linux"
                and config["architecture"] == "amd64"
                and labels["ceph"] == "True"
                and re.fullmatch(self.policy.version, self.version),
                "Manifest, platform or release mismatch")
        self._save("preflight", dict(
            line=line, image=image, version=self.version,
            rook=self.policy.rook, kubernetes=self.policy.kubernetes))

        self.work = Path(tempfile.mkdtemp(prefix="rook-beta-"))
        self.profile = "beta-" + uuid4().hex[:10]
        self._save("fixture", dict(profile=self.profile, work=str(self.work)))
        self.env = dict(os.environ, MINIKUBE_HOME=str(self.work),
                        KUBECONFIG=str(self.work / "kubeconfig"))
        meminfo = Path("/proc/meminfo").read_text()
        kib = int(re.search(r"^MemTotal:\s+(\d+)", meminfo, re.M)[1])
        require(len(os.sched_getaffinity(0)) >= 8 and kib * 1024 >= 24 * GIB
                and shutil.disk_usage(self.work).free >= 50 * GIB
                and os.access("/dev/kvm", os.R_OK | os.W_OK),
                "Need 8 CPUs, 24 GiB RAM, 50 GiB free and writable /dev/kvm")
        self._run("virsh", "-c", "qemu:///system", "list")
        version = self._run("minikube", "version", "--short").decode().strip()
        require(version == "v1.38.1", f"Unexpected Minikube {version}")
        self.started = True
        start = ("minikube", "-p", self.profile, "start", "--driver=kvm2",
                 "--nodes=3", "--extra-disks=1", "--cpus=2", "--memory=6144",
                 "--container-runtime=docker", "--cni=kindnet",
                 f"--kubernetes-version={self.policy.kubernetes}",
                 "--extra-config=apiserver.feature-gates="
                 "MutatingAdmissionPolicy=true",
                 "--extra-config=apiserver.runtime-config="
                 "admissionregistration.k8s.io/v1beta1=true")
        try:
            self._run(*start, timeout=1200, log="minikube.log")
        except subprocess.CalledProcessError:
            # kubernetes/minikube#24133: the label can precede registration.
            log = (self.out / "minikube.log").read_text()
            if not worker_label_race(log, self.profile):
                raise
            self._run("minikube", "-p", self.profile, "delete",
                      timeout=300, log="reset.log")
            self._run(*start, timeout=1200, log="minikube-retry.log")
        versions = json.loads(self._kubectl("version", "-o", "json"))
        self._save("kubernetes", versions)
        require(all(versions[k]["gitVersion"] == self.policy.kubernetes
                    for k in ("clientVersion", "serverVersion")),
                "Kubernetes client/server version mismatch")
        # Minikube returns while the workers are still installing the CNI.
        self._kubectl("wait", "--for=condition=Ready", "nodes", "--all",
                      "--timeout=3m", timeout=200)
        self.nodes = self._nodes("start")
        self._identify_disks()

    def _identify_disks(self):
        disks, files = {}, []
        for node in sorted(self.nodes):
            ssh = ("minikube", "-p", self.profile, "ssh", "--node", node, "--")
            raw = self._run(*ssh, "sudo lsblk -Jbp "
                            "-o NAME,TYPE,SIZE,FSTYPE,MOUNTPOINT,RO")
            domain = self._run("virsh", "-c", "qemu:///system",
                               "dumpxml", node)
            devices = self._save("devices-" + node, json.loads(raw))
            device, attached = storage_disk(devices, domain)
            identities = {f: self._run("sudo", "-n", "stat", "-Lc", "%d:%i",
                                       "--", f).decode().strip()
                          for f in attached}
            disks[node] = {"device": device, "vm_files": identities}
            files.extend(identities[f] for f in attached)
            # blkid -p exits 2 without output for a disk with no signature.
            probe = f"sudo blkid -p {device} 2>&1; test $? = 2"
            result = self._run(*ssh, probe)
            require(not result.strip(), f"Disk probe on {node}: {result}")
        self._save("disks", disks)
        require(len(set(files)) == 6, "Shared VM disk backing file")

    def deploy_cluster(self, pg_count: int = 0):
        self._run("bash", str(ROBOT_DIR / "deploy-rook-beta"), str(self.out),
                  self.image, self.line, self.policy.rook, self.profile,
                  str(pg_count), timeout=1800, log="deploy.log")
        self.object = "qualification-" + uuid4().hex

    def _pull_image(self, node, role, image):
        """Retry only a Docker TLS handshake timeout, on the same VM."""
        ssh = ("minikube", "-p", self.profile, "ssh", "--node", node, "--")
        command = shlex.join(("sudo", "docker", "pull", image))
        deadline = time.monotonic() + 900
        for attempt, delay in enumerate((5, 15, 0), start=1):
            suffix = "" if attempt == 1 else f"-attempt-{attempt}"
            log = f"image-pull-{node}-{role}{suffix}.log"
            try:
                self._run(*ssh, command, timeout=deadline - time.monotonic(),
                          log=log)
                return
            except subprocess.CalledProcessError:
                if not delay or time.monotonic() + delay >= deadline:
                    raise
                # Minikube appends its SSH exit status after Docker's error.
                timeout = "net/http: TLS handshake timeout"
                with (self.out / log).open(errors="replace") as stream:
                    if not any(s.rstrip().endswith(timeout) for s in stream):
                        raise
                time.sleep(delay)

    def preload_ceph_and_operator_images(self):
        images = {"ceph": self.image,
                  "rook": f"docker.io/rook/ceph:{self.policy.rook}"}

        def pull_on_node(node):
            for role, image in images.items():
                self._pull_image(node, role, image)

        with ThreadPoolExecutor(max_workers=len(self.nodes)) as workers:
            list(workers.map(pull_on_node, sorted(self.nodes)))

    def fixed_placement_groups_are_ready(self, pg_count: int):
        props = self._ceph("osd", "pool", "get", "replicapool", "all")
        observed = self._save("pool-placement-groups", {
            key: props.get(key)
            for key in ("pg_num", "pgp_num", "pg_autoscale_mode")
        })
        expected = dict(pg_num=pg_count, pgp_num=pg_count,
                        pg_autoscale_mode="off")
        require(observed == expected,
                f"Expected fixed PG layout {expected}, got {observed}")

    def storage_is_ready(self, phase):
        healthy(self._save("ceph-status-" + phase, self._ceph("status")))

    def inspect_running_cluster(self, phase):
        nodes = self._nodes(phase)
        spec = self._get("cephcluster/my-cluster")["spec"]
        require(spec["cephVersion"]["image"] == self.image, "Wrong CR image")
        pods = self._get("pods")["items"]
        roles = pinned_workloads(pods, nodes, self.image, self.line)
        self.core_containers = {
            p["metadata"]["name"]: p["metadata"]["uid"] for p in pods
            if p["metadata"].get("labels", {}).get("app") in
            ("rook-ceph-mon", "rook-ceph-mgr", "rook-ceph-osd")}
        self._save("images-" + phase, roles)
        operator, = [p for p in pods if p["metadata"].get("labels", {}).get(
            "app") == "rook-ceph-operator"]
        requested, _ = running_container(operator, "rook-ceph-operator")
        require(requested.removeprefix("docker.io/") ==
                f"rook/ceph:{self.policy.rook}", "Wrong Rook operator image")
        version = self._kubectl("exec", operator["metadata"]["name"], "-c",
                                "rook-ceph-operator", "--", "rook", "version")
        require(f"rook: {self.policy.rook}" in version.decode().splitlines(),
                f"Unexpected Rook version: {version}")
        versions = self._save("versions-" + phase, self._ceph("versions"))
        actual, = versions["overall"]
        counts = {"mon": 3, "mgr": 1, "osd": 3}
        require(actual.startswith("ceph version " + self.version + " ") and
                all(versions[k] == {actual: n} for k, n in counts.items()),
                f"Unexpected daemon versions: {versions}")
        tree = self._save("crush-" + phase, self._ceph("osd", "tree"))
        self.hosts = storage_hosts(tree, roles["osd"])
        self._save("osd-hosts-" + phase, self.hosts)
        crashes = self._ceph("crash", "ls")
        self._save("crashes-" + phase, [r["crash_id"] for r in crashes])
        require(crashes == [], "Ceph has new or archived crash reports")
        probe = Path(__file__).with_name("rook_crash_access.py").read_text()
        for pod in roles["crashcollector"]:
            result = self._kubectl("exec", pod["pod"], "-c", "ceph-crash",
                                   "--", "python3", "-c", probe)
            access = self._save(f"collector-{phase}-{pod['node']}",
                                json.loads(result))
            check_crash_access(access)
        if self.line == "tentacle":
            for pod in roles["exporter"]:
                self._check_exporter(pod, phase)
        return roles["osd"][0]["imageID"].split("@")[1]

    def _check_exporter(self, pod, phase):
        osd, = [n for n, host in self.hosts.items() if host == pod["node"]]
        metrics = self._kubectl("exec", pod["pod"], "-c", "ceph-exporter",
                                "--", "python3", "-c", EXPORTER_PROBE)
        (self.out / f"exporter-{phase}-{osd}.txt").write_bytes(metrics)
        label = rf'\bceph_daemon="(?:ceph-)?osd\.{osd}"'
        pattern = r'^ceph_daemon_socket_up\{[^}]*' + label + r'[^}]*\}\s+(\S+)'
        values = re.findall(pattern, metrics.decode(), re.M)
        require(len(values) == 1 and float(values[0]) == 1,
                f"Exporter missing live socket for osd.{osd}")

    def write_test_object(self, name=None):
        payload = os.urandom(64)
        self._kubectl("exec", "-i", TOOLBOX, "--", "rados", "-p",
                      "replicapool", "put", name or self.object, "-",
                      data=payload)
        return payload

    def read_test_object(self, name=None):
        return self._kubectl("exec", TOOLBOX, "--", "rados", "-p",
                             "replicapool", "get", name or self.object, "-")

    def verify_object_placement(self, name=None):
        pool = self._get("cephblockpool/replicapool")["spec"]
        require(pool["failureDomain"] == "host"
                and pool["replicated"]["size"] == 3, "Wrong pool policy")
        name = name or self.object
        mapping = self._ceph("osd", "map", "replicapool", name)
        self._save("object-placement", mapping)
        require(mapping["objname"] == name, "Placement for a different object")
        verify_replicas(mapping, self.hosts, self.nodes)
        return mapping["acting"]

    def collect_diagnostics_and_delete_nodes(self):
        if self.work is None:
            return
        if self.started:
            try:
                columns = ("custom-columns=NAME:.metadata.name,"
                           "NODE:.spec.nodeName,"
                           "IMAGES:.spec.containers[*].image,"
                           "IDS:.status.containerStatuses[*].imageID")
                self._kubectl("get", "pods", "-o", columns,
                              "--request-timeout=10s", log="final-pods.txt")
                self._kubectl("get", "events", "--request-timeout=10s",
                              log="events.txt")
            except (subprocess.SubprocessError, OSError) as error:
                print(f"Could not collect final diagnostics: {error}")
            finally:
                self._run("minikube", "-p", self.profile, "delete",
                          timeout=300, log="delete.log")
        shutil.rmtree(self.work)
        self.work = None
