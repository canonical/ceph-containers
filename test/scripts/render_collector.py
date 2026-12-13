"""Use the same collector selection rules for both Minikube versions."""

import json
from pathlib import Path
import re
import sys
import yaml

image = sys.argv[1]
endpoint = json.load(sys.stdin)
if not re.fullmatch(r"ghcr.io/canonical/ceph@sha256:[a-f0-9]{64}", image):
    raise ValueError("Expected a pinned canonical manifest")
if not re.fullmatch(r"https://127\.0\.0\.1:\d+", endpoint["url"]):
    raise ValueError("Expected the Minikube loopback endpoint")
template = Path(__file__).resolve().parents[1] / "robot/rook_collector.yaml.in"
source = template.read_text().replace("__CEPH_IMAGE__", image)
_, _, policy, _ = yaml.safe_load_all(source)
spec = policy["spec"]
for kind, route in (("Mutating", "mutate"), ("Validating", "validate")):
    constraints = spec["matchConstraints"].copy()
    constraints["rules"] = constraints.pop("resourceRules")
    hook = {
        **constraints,
        "name": f"{route}.beta.ceph.canonical.com",
        "admissionReviewVersions": ["v1"],
        "sideEffects": "None",
        "matchConditions": spec["matchConditions"],
        "failurePolicy": "Fail",
        "timeoutSeconds": 2,
        "clientConfig": {
            "caBundle": endpoint["caBundle"],
            "url": endpoint["url"] + "/" + route,
        },
    }
    print(
        yaml.safe_dump(
            {
                "apiVersion": "admissionregistration.k8s.io/v1",
                "kind": kind + "WebhookConfiguration",
                "metadata": policy["metadata"],
                "webhooks": [hook],
            },
            explicit_start=True,
        )
    )
