"""Local crane and kubectl stand-ins for the Rook Robot scenarios."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


# Independent fixture observations for the three deployments.
VERSIONS = {
    "quincy": ("17.2.9", "v1.12.8", "v1.28.15"),
    "squid": ("19.2.3", "v1.19.11", "v1.35.0"),
    "tentacle": ("20.2.4", "v1.20.11", "v1.35.0"),
}


def create_fixture(directory, line):
    root = Path(tempfile.mkdtemp(prefix=f"{line}-", dir=directory))
    for command in ("crane", "kubectl"):
        wrapper = root / command
        cmd = shlex.join([sys.executable, __file__, command])
        wrapper.write_text(f'#!/bin/sh\nexec {cmd} "$@"\n')
        wrapper.chmod(0o755)
    version, rook, kubernetes = VERSIONS[line]
    config = json.dumps({
        "os": "linux", "architecture": "amd64",
        "config": {"Labels": {"ceph": "True",
                              "org.opencontainers.image.version": version}},
    }).encode()
    (root / "config").write_bytes(config)
    manifest = json.dumps({
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {"mediaType": "application/vnd.oci.image.config.v1+json",
                   "digest": "sha256:" + hashlib.sha256(config).hexdigest(),
                   "size": len(config)},
        "layers": [],
    }).encode()
    (root / "manifest").write_bytes(manifest)
    return {"root": str(root), "line": line, "version": version, "rook": rook,
            "kubernetes": kubernetes,
            "image": "ghcr.io/canonical/ceph@sha256:"
                     + hashlib.sha256(manifest).hexdigest()}


def run_fixture(fixture, fault=""):
    root = Path(fixture["root"])
    env = dict(os.environ, PATH=str(root),
               FAKE_ROOK_SUBJECT=json.dumps(fixture), FAKE_ROOK_FAULT=fault)
    for phase in ("preflight", "live"):
        result = subprocess.run([
            sys.executable, "-m", "robot", "--include", phase,
            "--exitonfailure",
            "--variable", f"LINE:{fixture['line']}",
            "--variable", f"IMAGE:{fixture['image']}",
            "--variable", f"EVIDENCE:{root}",
            "--variable", "MEMBERSHIP_WAIT:1x",
            "--outputdir", str(root / phase),
            str(Path(__file__).with_name("rook_smoke.robot")),
        ], env=env, capture_output=True, text=True, timeout=45)
        if result.returncode:
            break
    return result.returncode, result.stdout + result.stderr


def _pods(image, fault):
    items = []
    for index, role in enumerate(("mon", "mgr", "osd", "osd", "tools")):
        app = f"rook-ceph-{role}"
        name = app if role == "tools" else role
        image_id = "docker-pullable://" + image
        if fault == "wrong-pod" and index == 3:
            image_id = "sha256:" + "0" * 64
        items.append({
            "metadata": {"name": f"{app}-{index}", "labels": {"app": app}},
            "spec": {"containers": [{"name": name, "image": image}]},
            "status": {"containerStatuses": [{"name": name, "ready": True,
                       "state": {"running": {}}, "imageID": image_id}]},
        })
    return {"items": items}


def _toolbox(args, root, fault, version):
    if args == ["ceph", "status", "-f", "json"]:
        osds = {"num_osds": 2, "num_in_osds": 2,
                "num_up_osds": 1 if fault == "osd" else 2}
        print(json.dumps({"health": {"status": "HEALTH_WARN"}, "quorum": [0],
                          "mgrmap": {"available": True}, "osdmap": osds}))
    elif args == ["ceph", "versions", "-f", "json"]:
        version = "0.0.0" if fault == "version" else version
        build = f"ceph version {version} (fixture)"
        osds = 1 if fault == "missing-osd-report" else 2
        reports = {"mon": {build: 1}, "mgr": {build: 1},
                   "osd": {build: osds}, "overall": {build: 2 + osds}}
        if fault == "mixed-build":
            reports["osd"] = {build: 1, build + " (different)": 1}
        if fault == "wrong-total":
            reports["overall"][build] = 3
        print(json.dumps(reports))
    elif args[:3] == ["rados", "-p", "replicapool"] and args[-1] == "-":
        operation, name = args[3:5]
        obj = root / name
        if operation == "put":
            obj.write_bytes(sys.stdin.buffer.read())
        elif operation == "get":
            data = obj.read_bytes()
            if fault == "readback":
                data = data.rstrip()
            sys.stdout.buffer.write(data)
        else:
            raise ValueError(f"unexpected RADOS operation {args}")
    else:
        raise ValueError(f"unexpected toolbox command {args}")


def _simulate(command, args, fixture, fault):
    root = Path(fixture["root"])
    image = fixture["image"]
    version, rook = fixture["version"], fixture["rook"]
    if command == "crane":
        if args not in (["manifest", image], ["config", image]):
            raise ValueError(f"unexpected crane arguments {args}")
        raw = (root / args[0]).read_bytes()
        if args[0] == "manifest" and fault == "manifest":
            raw += b" "
        if args[0] == "config" and fault in ("platform", "release"):
            config = json.loads(raw)
            if fault == "platform":
                config["architecture"] = "arm64"
            else:
                labels = config["config"]["Labels"]
                labels["org.opencontainers.image.version"] = "0.0.0"
            raw = json.dumps(config).encode()
        sys.stdout.buffer.write(raw)
        return
    if command != "kubectl" or args[:2] != ["-n", "rook-ceph"]:
        raise ValueError(f"unexpected fixture command {command} {args}")
    args = args[2:]
    if args[0] in ("wait", "rollout"):
        return
    if args[:2] == ["get", "cephcluster/my-cluster"]:
        print(image if fault != "cluster" else "ghcr.io/canonical/ceph:latest")
    elif args[:2] == ["get", "deploy/rook-ceph-operator"]:
        rook = "other" if fault == "operator" else rook
        print(f"docker.io/rook/ceph:{rook}")
    elif args[:2] == ["get", "pods"]:
        print(json.dumps(_pods(image, fault)))
    elif args[:3] == ["exec", "deploy/rook-ceph-tools", "--"]:
        _toolbox(args[3:], root, fault, version)
    elif args[:4] == ["exec", "-i", "deploy/rook-ceph-tools", "--"]:
        _toolbox(args[4:], root, fault, version)
    else:
        raise ValueError(f"unexpected kubectl arguments {args}")


if __name__ == "__main__":
    subject = json.loads(os.environ["FAKE_ROOK_SUBJECT"])
    _simulate(sys.argv[1], sys.argv[2:], subject,
              os.environ["FAKE_ROOK_FAULT"])
