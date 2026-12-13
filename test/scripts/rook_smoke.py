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


def check_pods(image, pods):
    observations = []
    counts = Counter()
    for pod in pods["items"]:
        name = pod["metadata"]["name"]
        app = pod["metadata"]["labels"]["app"]
        container = CONTAINERS[app]
        spec = {c["name"]: c for c in pod["spec"]["containers"]}[container]
        statuses = pod["status"].get("containerStatuses", [])
        status = {c["name"]: c for c in statuses}.get(container, {})
        image_id = status.get("imageID", "")
        if not status.get("ready") or "running" not in status.get("state", {}):
            raise ValueError(f"{name}/{container} is not running and ready")
        # cri-dockerd prefixes the pullable reference with its transport.
        observed = image_id.removeprefix("docker-pullable://")
        if spec["image"] != image or observed != image:
            raise ValueError(f"{name}/{container}: expected {image}, "
                             f"requested {spec['image']}, running {image_id}")
        counts[container] += 1
        observations.append({"pod": name, "container": container,
                             "image": spec["image"], "imageID": image_id})
    if counts != {"mon": 1, "mgr": 1, "osd": 2, "rook-ceph-tools": 1}:
        raise ValueError(f"incomplete Rook workload: {dict(counts)}")
    return observations


def kubectl(*args, timeout=60):
    return subprocess.check_output(
        ["kubectl", "-n", "rook-ceph", *args], timeout=int(timeout),
    ).decode().strip()


def kubectl_json(*args):
    return json.loads(kubectl(*args))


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
