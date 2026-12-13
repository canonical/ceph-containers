"""Verify the registry subject and kubelet's images for the Rook smoke."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from collections import Counter


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from ceph_release import IMAGE_MEDIA_TYPES, RELEASES  # noqa: E402

IMAGE = re.compile(r"ghcr\.io/canonical/ceph@(sha256:[0-9a-f]{64})")
CONTAINERS = {
    "rook-ceph-mon": "mon",
    "rook-ceph-mgr": "mgr",
    "rook-ceph-osd": "osd",
    "rook-ceph-tools": "rook-ceph-tools",
}
OPERATOR = "rook-ceph-operator"
# These sticky CephX compatibility mutes are set by the Rook fixture.
FIXTURE_MUTES = {
    "AUTH_INSECURE_CLIENT_KEY_TYPE",
    "AUTH_INSECURE_KEYS_ALLOWED",
    "AUTH_INSECURE_KEYS_CREATABLE",
    "AUTH_INSECURE_ROTATING_SERVICE_KEY_TYPE",
}
RECOVERY_WARNINGS = {"PG_AVAILABILITY", "PG_DEGRADED"}
CRASH_CHECKS = {"RECENT_CRASH", "RECENT_MGR_MODULE_CRASH", "MGR_MODULE_ERROR"}


def release_policy(line):
    return RELEASES[line]


def requested_digest(image):
    match = IMAGE.fullmatch(image)
    if not match:
        raise ValueError("expected ghcr.io/canonical/ceph@sha256:<64 hex>")
    return match[1]


def read_manifest(image):
    return subprocess.check_output(["crane", "manifest", image], timeout=60)


def verify_manifest(raw, digest):
    if digest != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError("manifest bytes differ from the input digest")
    if json.loads(raw)["mediaType"] not in IMAGE_MEDIA_TYPES:
        raise ValueError("expected a single-platform image manifest")


def checked_image_version(image, line):
    config = json.loads(subprocess.check_output(
        ["crane", "config", image], timeout=60))
    if (config["os"], config["architecture"]) != ("linux", "amd64"):
        raise ValueError("expected a linux/amd64 manifest")
    labels = config["config"]["Labels"]
    version = labels["org.opencontainers.image.version"]
    if (labels.get("ceph") != "True" or
            not re.fullmatch(RELEASES[line].version, version)):
        raise ValueError(f"expected {line} Ceph, got {version}")
    return version


def check_image(image, line="tentacle"):
    digest = requested_digest(image)
    verify_manifest(read_manifest(image), digest)
    return checked_image_version(image, line)


def _running_container(pod, container):
    name = pod["metadata"]["name"]
    spec = {c["name"]: c for c in pod["spec"]["containers"]}[container]
    statuses = pod["status"].get("containerStatuses", [])
    status = {c["name"]: c for c in statuses}.get(container, {})
    if restarts := status.get("restartCount", 0):
        raise ValueError(f"{name}/{container} restarted {restarts} time(s)")
    if (pod["metadata"].get("deletionTimestamp") or not status.get("ready")
            or "running" not in status.get("state", {})):
        raise ValueError(f"{name}/{container} is not running and ready")
    return name, spec["image"], status


def check_operator_pod(image, pods):
    if len(pods["items"]) != 1:
        raise ValueError("expected one Rook operator pod")
    name, requested, status = _running_container(pods["items"][0], OPERATOR)
    image_id = status.get("imageID", "")
    running = status.get("image", "")
    short_image = image.removeprefix("docker.io/")
    if (requested != image or not image_id
            or running.removeprefix("docker.io/") != short_image):
        raise ValueError(f"{name}/{OPERATOR}: expected {image}, requested "
                         f"{requested}, running {running} ({image_id})")
    return {"pod": name, "image": running, "imageID": image_id}


def check_collector(image, pods):
    return _check_single_pod(image, pods, "ceph-crash", "crash collector")


def check_exporter(image, pods):
    return _check_single_pod(image, pods, "ceph-exporter", "exporter")


def _check_single_pod(image, pods, container, role):
    if len(pods["items"]) != 1:
        raise ValueError(f"expected one Rook {role}")
    pod = pods["items"][0]
    name, requested, status = _running_container(pod, container)
    image_id = status.get("imageID", "")
    observed = image_id.removeprefix("docker-pullable://")
    if requested != image or observed != image:
        raise ValueError(f"{name}: {role} image mismatch")
    return {"pod": name, "image": requested, "imageID": image_id}


def exporter_socket_samples(pod):
    # Only keep socket gauges. The full metrics response can be very large.
    script = (
        "from urllib.request import urlopen\n"
        "with urlopen('http://127.0.0.1:9926/metrics', timeout=5) as reply:\n"
        "    for line in reply:\n"
        "        if line.startswith(b'ceph_daemon_socket_up{'):\n"
        "            print(line.decode().strip())"
    )
    result = kubectl("exec", f"pod/{pod}", "-c", "ceph-exporter", "--",
                     "python3", "-c", script, timeout=12)
    sockets = {}
    for line in result.splitlines():
        labels, value = line.split("}", 1)
        match = re.search(r'(?:[{]|,)ceph_daemon="(?:ceph-)?(osd[.]\d+)"'
                          r'(?:,|$)', labels)
        if match:
            osd = match.group(1)
            if osd in sockets:
                raise ValueError(f"duplicate exporter sample for {osd}")
            sockets[osd] = float(value)
    return sockets


def check_pods(image, pods):
    observations = []
    counts = Counter()
    for pod in pods["items"]:
        app = pod["metadata"]["labels"]["app"]
        container = CONTAINERS[app]
        name, requested, status = _running_container(pod, container)
        image_id = status.get("imageID", "")
        # cri-dockerd prefixes the pullable reference with its transport.
        observed = image_id.removeprefix("docker-pullable://")
        if requested != image or observed != image:
            raise ValueError(f"{name}/{container}: expected {image}, "
                             f"requested {requested}, running {image_id}")
        counts[container] += 1
        observations.append({"pod": name, "container": container,
                             "image": requested, "imageID": image_id})
    if counts != {"mon": 1, "mgr": 1, "osd": 2, "rook-ceph-tools": 1}:
        raise ValueError(f"incomplete Rook workload: {dict(counts)}")
    return observations


def pending_health_checks(health):
    checks = health["checks"]
    status = health["status"]
    mutes = {mute["code"] for mute in health["mutes"]}
    crashes = CRASH_CHECKS.intersection(checks.keys() | mutes)
    if crashes:
        raise ValueError("Ceph daemon or module crash checks: "
                         + ", ".join(sorted(crashes)))
    if unexpected_mutes := mutes - FIXTURE_MUTES:
        raise ValueError("Unexpected Ceph health mutes: "
                         + ", ".join(sorted(unexpected_mutes)))

    pending = []
    unexpected = []
    for code, check in checks.items():
        if (code in mutes and check.get("muted") is True
                and check["severity"] == "HEALTH_WARN"):
            continue
        if (code in RECOVERY_WARNINGS and check.get("muted") is False
                and check["severity"] == "HEALTH_WARN"):
            pending.append(code)
        else:
            unexpected.append(code)
    if unexpected or status != ("HEALTH_WARN" if pending else "HEALTH_OK"):
        codes = ", ".join(sorted(checks))
        raise ValueError(f"Unexpected Ceph health {status}: {codes}")
    return sorted(pending)


def ceph_crashes():
    reports = kubectl_json("exec", "deploy/rook-ceph-tools", "--",
                           "ceph", "crash", "ls", "-f", "json", timeout=10)
    if not isinstance(reports, list):
        raise ValueError("expected a list of Ceph crash reports")
    return [{"crash_id": report["crash_id"],
             "entity_name": report.get("entity_name"),
             "mgr_module": report.get("mgr_module")} for report in reports]


def kubectl(*args, timeout=60):
    return subprocess.check_output(
        ["kubectl", "-n", "rook-ceph", *args], timeout=int(timeout),
    ).decode().strip()


def kubectl_json(*args, timeout=60):
    return json.loads(kubectl(*args, timeout=timeout))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2) + "\n")


def write_rados_object(name, payload):
    subprocess.run(
        ["kubectl", "-n", "rook-ceph", "exec", "-i", "deploy/rook-ceph-tools",
         "--", "rados", "-p", "replicapool", "put", name, "-"],
        input=payload, timeout=60, check=True,
    )


def read_rados_object(name):
    return subprocess.check_output(
        ["kubectl", "-n", "rook-ceph", "exec", "deploy/rook-ceph-tools",
         "--", "rados", "-p", "replicapool", "get", name, "-"], timeout=60,
    )


if __name__ == "__main__":
    phase, image, *args = sys.argv[1:]
    if phase == "image":
        line, = args
        print(check_image(image, line))
        if env := os.getenv("GITHUB_ENV"):
            with open(env, "a") as output:
                print(f"ROOK_VERSION={RELEASES[line].rook}", file=output)
                print(f"KUBERNETES_VERSION={RELEASES[line].kubernetes}",
                      file=output)
    elif phase == "pods":
        print(json.dumps(check_pods(image, json.load(sys.stdin)), indent=2))
    else:
        sys.exit("expected image or pods")
