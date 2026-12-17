"""Run Rook first, then one Cephadm scenario under sudo."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

from candidate_io import CHECKPOINT, CYCLES, DURATION, WINDOW


def live_evidence(phase, rows, inputs, prior):
    """Check one upgrade observation or a complete three-hour soak."""
    upgrade = phase == "upgrade"
    client = "cephadm" if upgrade else phase
    source = inputs["image"]
    if client == "cephadm" and inputs["stable"]:
        source = inputs["stable"]
    times = [0] if upgrade else range(0, DURATION + 1, CHECKPOINT)
    if len(rows) != len(times):
        raise ValueError(f"Incomplete {phase} evidence: "
                         f"expected {len(times)} samples, got {len(rows)}")
    fsid = rows[0].get("fsid")
    baseline = rows[0].get("baseline")
    if not fsid or not baseline:
        raise ValueError(f"Missing cluster ID or baseline in {phase} evidence")
    if "rook" in prior and fsid == prior["rook"]["fsid"]:
        raise ValueError(f"Reused cluster in {phase} evidence")
    objects = {baseline}
    if "upgrade" in prior:
        upgraded = prior["upgrade"]
        if fsid != upgraded["fsid"] or baseline != upgraded["baseline"]:
            raise ValueError("Cephadm lost the upgraded cluster or its probe")
        objects.add(upgraded["object"])
    last = max((other["last"] for other in prior.values()), default=0)
    expected = dict(client=client, fsid=fsid, baseline=baseline,
                    health="HEALTH_OK", source=source.split("@")[1],
                    digest=inputs["image"].split("@")[1])
    for due, row in zip(times, rows):
        stamp = row.get("time")
        label = "upgraded" if upgrade else f"sample-{due}"
        where = f"{phase} evidence at {label}"
        if not (type(stamp) in (int, float) and math.isfinite(stamp)
                and stamp > last):
            raise ValueError(f"Invalid or unordered timestamp in {where}")
        elapsed = row.get("elapsed")
        if not (type(elapsed) in (int, float) and math.isfinite(elapsed)
                and elapsed >= due
                and (upgrade or elapsed < due + CHECKPOINT)):
            raise ValueError(f"Invalid elapsed time {elapsed!r} in {where}")
        if not upgrade:
            expected["cycles"] = due // WINDOW * CYCLES
        expected["phase"] = label
        for field, value in expected.items():
            if row.get(field) != value:
                raise ValueError(f"Unexpected {field} in {where}")
        if not row.get("object") or row["object"] in objects:
            raise ValueError(f"Missing or repeated object in {where}")
        if client == "rook":
            acting = row.get("acting", [])
            if (not isinstance(acting, list) or len(acting) != 3
                    or not all(type(i) is int and i >= 0 for i in acting)
                    or len(set(acting)) != 3):
                raise ValueError(f"Invalid Rook replica placement in {where}")
        objects.add(row["object"])
        last = stamp
    evidence = dict(fsid=fsid, baseline=baseline, first=rows[0]["time"],
                    last=last, samples=len(rows), elapsed=rows[-1]["elapsed"],
                    digest=rows[-1]["digest"])
    if upgrade:
        evidence["object"] = rows[0]["object"]
    else:
        evidence["cycles"] = rows[-1]["cycles"]
    return evidence


def run_client(folder, inputs, results, evidence):
    """Run one Robot test and retain any upgrade proof if the soak fails."""
    client = folder.name
    folder.mkdir()
    prefix = [] if client == "rook" else [
        "sudo", "-n", "env", "PATH=/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"]
    variables = [v for key in ("line", "image", "stable", "skip_reason")
                 for v in ("-v", f"{key.upper()}:{inputs[key]}")]
    upgrading = client == "cephadm" and bool(inputs["stable"])
    if client == "cephadm" and not upgrading:
        results["upgrade"] = "SKIP"
    results["upgrade" if upgrading else client] = "FAIL"
    samples = folder / "samples.jsonl"
    try:
        subprocess.run([*prefix, sys.executable, "-Bu", "-m", "robot",
                        "--outputdir", folder, "--include", client,
                        *variables, "test/robot/candidate.robot"], check=True)
    finally:
        # The first Cephadm observation proves the rollout independently
        # of the timed checkpoints that follow it on the same cluster.
        lines = samples.read_text().splitlines() if samples.is_file() else []
        if upgrading and lines:
            upgraded = json.loads(lines.pop(0))
            evidence["upgrade"] = live_evidence(
                "upgrade", [upgraded], inputs, evidence)
            results["upgrade"] = "PASS"
            results["cephadm"] = "FAIL"

    test, = ElementTree.parse(folder / "output.xml").findall("./suite/test")
    status = test.find("status").attrib["status"]
    if status != "PASS":
        raise RuntimeError(f"Unexpected {client} outcome: {status}")
    if upgrading and "upgrade" not in evidence:
        raise ValueError("Missing upgrade evidence in cephadm/samples.jsonl")
    rows = [json.loads(line) for line in lines]
    evidence[client] = live_evidence(client, rows, inputs, evidence)
    results[client] = status


def run(output):
    inputs = json.loads((output / "inputs.json").read_text())
    results = dict.fromkeys(("rook", "upgrade", "cephadm"), "NOT RUN")
    evidence = {}
    record = dict(inputs, results=results, evidence=evidence, passed=False)
    try:
        if os.environ.get("ROBOT_OPTIONS"):
            raise ValueError("Unset ROBOT_OPTIONS for live qualification")
        if bool(inputs["stable"]) == bool(inputs["skip_reason"]):
            raise ValueError("Expected either a Stable image or a skip reason")
        # A failed teardown must stop the next cluster from starting.
        for client in ("rook", "cephadm"):
            run_client(output / client, inputs, results, evidence)
        record["passed"] = True
    finally:
        (output / "qualification.json").write_text(
            json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
