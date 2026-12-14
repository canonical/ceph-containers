"""Submit review objects only through the kubectl server dry-run path."""

import json
import subprocess


CONTROLLER = "system:serviceaccount:kube-system:replicaset-controller"


def submit_pod_dry_run(pod, as_controller=True):
    args = [
        "kubectl", "create", "--dry-run=server", "--request-timeout=10s",
        "-f", "-", "-o", "json",
    ]
    if as_controller:
        args.append(f"--as={CONTROLLER}")
    return subprocess.run(
        args, input=json.dumps(pod), capture_output=True, text=True,
        timeout=20,
    )


def admitted_pod(result):
    if result.returncode:
        raise AssertionError(result.stderr.strip() or result.stdout.strip())
    pod = json.loads(result.stdout)
    # A pair of dry runs gets distinct server-assigned identifiers.
    for field in ("name", "uid", "resourceVersion", "creationTimestamp",
                  "managedFields"):
        pod["metadata"].pop(field, None)
    return pod
