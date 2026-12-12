"""Verify the registry subject and kubelet's images for the Rook smoke."""

import json
import sys
from collections import Counter

from squid_edge import check_image

CONTAINERS = {
    "rook-ceph-mon": "mon",
    "rook-ceph-mgr": "mgr",
    "rook-ceph-osd": "osd",
    "rook-ceph-tools": "rook-ceph-tools",
}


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


if __name__ == "__main__":
    phase, image = sys.argv[1:]
    if phase == "image":
        print(check_image(image))
    elif phase == "pods":
        print(json.dumps(check_pods(image, json.load(sys.stdin)), indent=2))
    else:
        sys.exit("expected image or pods")
