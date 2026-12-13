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
OPERATOR = "rook-ceph-operator"
DEPLOYMENTS = [
    OPERATOR, "rook-ceph-mon-a", "rook-ceph-mgr-a",
    "rook-ceph-osd-0", "rook-ceph-osd-1", "rook-ceph-tools",
]
AUTH_CHECKS = (
    "AUTH_INSECURE_CLIENT_KEY_TYPE", "AUTH_INSECURE_KEYS_ALLOWED",
    "AUTH_INSECURE_KEYS_CREATABLE", "AUTH_INSECURE_ROTATING_SERVICE_KEY_TYPE",
)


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
            "--variable", "DEPLOYMENT_WAIT:2x",
            "--variable", "CONVERGENCE_WAIT:2x",
            "--variable", "POLL_INTERVAL:0.05 seconds",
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
        restarted = fault == "daemon-restarted" and index == 2
        items.append({
            "metadata": {"name": f"{app}-{index}", "labels": {"app": app}},
            "spec": {"containers": [{"name": name, "image": image}]},
            "status": {"containerStatuses": [{"name": name, "ready": True,
                       "state": {"running": {}}, "imageID": image_id,
                       "restartCount": int(restarted)}]},
        })
    return {"items": items}


def _operator_pods(rook, fault):
    image = f"docker.io/rook/ceph:{rook}"
    running_tag = "other" if fault == "operator-running-image" else rook
    return {"items": [{
        "metadata": {"name": f"{OPERATOR}-fixture"},
        "spec": {"containers": [{"name": OPERATOR, "image": image}]},
        "status": {"containerStatuses": [{
            "name": OPERATOR, "ready": fault != "operator-unready-pod",
            "state": {"running": {}}, "image": f"rook/ceph:{running_tag}",
            "imageID": "docker-pullable://rook/ceph@sha256:" + "1" * 64,
        }]},
    }]}


def _health(root, phase, fault):
    checks = {}
    mutes = []
    if fault == "muted-auth":
        mutes = [{"code": code, "sticky": True} for code in AUTH_CHECKS]
        checks = {code: {"severity": "HEALTH_WARN", "muted": True}
                  for code in AUTH_CHECKS[:3]}
    if fault == "unexpected-mute":
        mutes = [{"code": "OSD_NEARFULL", "sticky": True}]
    if fault == "unmuted-auth":
        checks["AUTH_INSECURE_KEYS_ALLOWED"] = {
            "severity": "HEALTH_WARN", "muted": False,
        }
    if fault == f"nearfull-{phase}":
        checks["OSD_NEARFULL"] = {"severity": "HEALTH_WARN", "muted": False}
    if fault == f"module-crash-{phase}":
        code = "RECENT_MGR_MODULE_CRASH"
        mutes = [{"code": code, "sticky": True}]
        checks[code] = {"severity": "HEALTH_WARN", "muted": True}
    if fault in ("recovery", f"persistent-recovery-{phase}"):
        attempts = root / f"health-{phase}-attempts"
        attempt = int(attempts.read_text()) + 1 if attempts.exists() else 1
        attempts.write_text(str(attempt))
        if attempt == 1 or fault != "recovery":
            checks["PG_DEGRADED"] = {"severity": "HEALTH_WARN", "muted": False}
    active = any(not check["muted"] for check in checks.values())
    status = "HEALTH_WARN" if active else "HEALTH_OK"
    return {"status": status, "checks": checks, "mutes": mutes}


def _toolbox(args, root, fault, version):
    phase = "after-io" if any(root.glob("qualification-*")) else "before-io"
    if args == ["ceph", "status", "-f", "json"]:
        osds = {"num_osds": 2, "num_in_osds": 2,
                "num_up_osds": 1 if fault == "osd" else 2}
        print(json.dumps({"health": _health(root, phase, fault), "quorum": [0],
                          "mgrmap": {"available": True}, "osdmap": osds}))
    elif args == ["ceph", "crash", "ls", "-f", "json"]:
        reports = []
        if fault == f"crash-report-{phase}":
            reports = [{"crash_id": "fixture-osd-crash",
                        "entity_name": "osd.0",
                        "backtrace": ["not included in evidence"]}]
        print(json.dumps(reports))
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
            if not all((root / f"rolled-out-{name}").exists()
                       for name in DEPLOYMENTS):
                raise ValueError("RADOS write attempted before rollout")
            obj.write_bytes(sys.stdin.buffer.read())
        elif operation == "get":
            data = obj.read_bytes()
            (root / "rados-readback").touch()
            if fault == "readback":
                data = data.rstrip()
            sys.stdout.buffer.write(data)
        else:
            raise ValueError(f"unexpected RADOS operation {args}")
    else:
        raise ValueError(f"unexpected toolbox command {args}")


def _deployments(args, root, fault):
    verb, resource = args[:2] if args[0] == "get" else (args[0], args[2])
    name = resource.removeprefix("deployment/")
    if name not in DEPLOYMENTS:
        raise ValueError(f"unexpected deployment {resource}")
    found = root / f"found-{name}"
    if verb == "get":
        if args[2:] != ["-o", "name"]:
            raise ValueError(f"unexpected get arguments {args}")
        if name == "rook-ceph-osd-0" and fault in (
                "delayed-deployment", "missing-deployment"):
            first_try = not (root / "osd0-not-found").exists()
            (root / "osd0-not-found").touch()
            if first_try or fault == "missing-deployment":
                raise ValueError(f"{resource} not found")
        found.touch()
        print(f"deployment.apps/{name}")
    else:
        if (args != ["rollout", "status", resource, "--timeout=3m"]
                or not found.exists()):
            raise ValueError(f"unexpected rollout: {args}")
        if fault == "operator-rollout" and name == OPERATOR:
            raise ValueError("Rook operator rollout timed out")
        (root / f"rolled-out-{name}").touch()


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
    if args == ["--request-timeout=10s", "version", "-o", "json"]:
        version = fixture["kubernetes"]
        client = "v1.37.3" if fault == "client" else version
        server = "v1.35.0" if fault == "server" else version
        print(json.dumps({
            "clientVersion": {"gitVersion": client},
            "serverVersion": {"gitVersion": server},
        }))
    elif args[0] == "wait":
        if args not in (
            ["wait", "--for=condition=Ready",
             "cephcluster/my-cluster", "--timeout=10m"],
            ["wait", "--for=jsonpath={.status.phase}=Ready",
             "cephblockpool/replicapool", "--timeout=5m"],
        ):
            raise ValueError(f"unsupported wait arguments {args}")
        return
    elif args == ["get", "cephcluster/my-cluster", "-o",
                  "jsonpath={.spec.monitoring.metricsDisabled}"]:
        print("false" if fault == "metrics-enabled" else "true")
    elif args == ["get", "deployment", "-l", "app=rook-ceph-exporter",
                  "-o", "name"]:
        if fault == "stray-exporter":
            print("deployment.apps/rook-ceph-exporter-minikube")
    elif args[:2] == ["get", "cephcluster/my-cluster"]:
        print(image if fault != "cluster" else "ghcr.io/canonical/ceph:latest")
    elif args == ["get", f"deployment/{OPERATOR}", "-o", "json"]:
        rook = "other" if fault == "operator" else rook
        failed_after_io = (fault == "operator-unavailable-after-io"
                           and any(root.glob("qualification-*")))
        available = fault != "operator-unavailable" and not failed_after_io
        print(json.dumps({
            "spec": {"template": {"spec": {"containers": [
                {"name": OPERATOR, "image": f"docker.io/rook/ceph:{rook}"},
            ]}}},
            "status": {"availableReplicas": int(available)},
        }))
    elif (args[0] == "rollout"
          or (args[0] == "get" and args[1].startswith("deployment/"))):
        _deployments(args, root, fault)
    elif args == ["get", "pods", "-l", f"app={OPERATOR}", "-o", "json"]:
        print(json.dumps(_operator_pods(rook, fault)))
    elif args == ["get", "pods", "-l", "app=rook-ceph-exporter", "-o", "json"]:
        exporter = _pods(image, "")["items"][0]
        exporter["metadata"]["name"] = "exporter"
        exporter["spec"]["containers"][0]["name"] = "ceph-exporter"
        status = exporter["status"]["containerStatuses"][0]
        status["name"] = "ceph-exporter"
        if fault == "exporter-image":
            status["imageID"] = "sha256:" + "0" * 64
        if fault == "exporter-down":
            status["ready"] = False
        items = [] if fault == "exporter-absent" else [exporter]
        print(json.dumps({"items": items}))
    elif args[:7] == ["exec", "pod/exporter", "-c", "ceph-exporter", "--",
                      "python3", "-c"] and "127.0.0.1:9926/metrics" in args[7]:
        for osd in (0, 1):
            if fault == "exporter-missing-gauge" and osd == 1:
                continue
            up = int(not (fault == "exporter-metric" and osd == 1))
            print('ceph_daemon_socket_up{ceph_daemon="ceph-osd.'
                  + str(osd) + '",hostname="minikube"} ' + str(up))
        print('ceph_daemon_socket_up{ceph_daemon="ceph-osd.10"} 1')
    elif args == ["get", "pods", "-l", "app=rook-ceph-crashcollector",
                  "-o", "json"]:
        collector = _pods(image, "")["items"][0]
        collector["metadata"]["name"] = "collector"
        collector["spec"]["containers"][0]["name"] = "ceph-crash"
        status = collector["status"]["containerStatuses"][0]
        status["name"] = "ceph-crash"
        if fault == "wrong-collector":
            status["imageID"] = "sha256:" + "0" * 64
        items = [] if fault == "no-collector" else [collector]
        print(json.dumps({"items": items}))
    elif args[:7] == ["exec", "pod/collector", "-c", "ceph-crash", "--",
                      "python3", "-c"]:
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        probe = scripts / "rook_crash_access.py"
        if args[7:] != [probe.read_text()]:
            raise ValueError("unexpected collector access probe")
        phase = ("after-io" if (root / "rados-readback").exists()
                 else "before-io")
        uid = {"collector-denied": 167, "collector-root": 0}.get(fault, 64045)
        access = {"read": True, "write": True, "search": True,
                  "directory": True}
        if fault == "collector-denied":
            access = dict.fromkeys(access, False)
        posted = access.copy()
        if fault == f"posted-readonly-{phase}":
            posted["write"] = False
        gid = 167 if fault == "wrong-gid" else uid
        if fault == "wrong-uid":
            uid = 167
        print(json.dumps({"uid": uid, "gid": gid, "ceph_uid": 64045,
                          "ceph_gid": 64045, "spool": access,
                          "posted": posted}))
    elif args == ["exec", "pod/collector", "-c", "ceph-crash", "--",
                  "find", "/var/lib/ceph/crash", "-type", "f", "-name",
                  "meta", "-printf", "."]:
        readback = (root / "rados-readback").exists()
        phase = "after-io" if readback else "before-io"
        if fault == f"local-crash-{phase}":
            print(".")
    elif args[:2] == ["get", "pods"]:
        print(json.dumps(_pods(image, fault)))
    elif args == ["exec", f"pod/{OPERATOR}-fixture", "-c", OPERATOR,
                  "--", "rook", "version"]:
        running = "v0.0.0" if fault == "operator-version" else rook
        print(f"rook: {running}\ngo: go1.24.0")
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
