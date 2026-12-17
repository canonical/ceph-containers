"""Run one Candidate suite in order with only the LXD phases under sudo."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

from candidate_io import CHECKPOINT, CYCLES, DURATION, WINDOW


def live_evidence(folder, inputs, prior):
    """Require fresh samples from the expected client on a new cluster."""
    upgrade = folder.name == "upgrade"
    client = "cephadm" if upgrade else folder.name
    source = inputs["stable"] if upgrade else inputs["image"]
    path = folder / "samples.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if not rows or not rows[0].get("fsid"):
        raise ValueError(f"Missing cluster ID in {folder.name} evidence")
    if any(rows[0]["fsid"] == other["fsid"] for other in prior.values()):
        raise ValueError(f"Reused cluster in {folder.name} evidence")
    last = max((other["last"] for other in prior.values()), default=0)
    expected = dict(client=client, fsid=rows[0]["fsid"], health="HEALTH_OK",
                    source=source.split("@")[1],
                    digest=inputs["image"].split("@")[1])
    return verify_samples(rows, expected, last, upgrade)


def verify_samples(rows, expected, last=0, upgrade=False):
    """Validate a single pinned phase, including its full checkpoint series."""
    client = expected["client"]
    label = "upgrade" if upgrade else client
    times = [0] if upgrade else range(0, DURATION + 1, CHECKPOINT)
    if len(rows) != len(times):
        raise ValueError(f"Incomplete {label} evidence: "
                         f"expected {len(times)} samples, got {len(rows)}")
    objects = set()
    for due, row in zip(times, rows):
        stamp = row.get("time")
        phase = "upgraded" if upgrade else f"sample-{due}"
        where = f"{label} evidence at {phase}"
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
        expected["phase"] = phase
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
    evidence = dict(fsid=rows[0]["fsid"], first=rows[0]["time"], last=last,
                    samples=len(rows), elapsed=rows[-1]["elapsed"],
                    digest=rows[-1]["digest"])
    if not upgrade:
        evidence["cycles"] = rows[-1]["cycles"]
    return evidence


def run(output):
    inputs = json.loads((output / "inputs.json").read_text())
    results = dict.fromkeys(("rook", "cephadm", "upgrade"), "NOT RUN")
    record = dict(inputs, results=results, evidence={}, passed=False)
    variables = [v for key in ("line", "image", "stable", "skip_reason")
                 for v in ("-v", f"{key.upper()}:{inputs[key]}")]
    try:
        if os.environ.get("ROBOT_OPTIONS"):
            raise ValueError("Unset ROBOT_OPTIONS for live qualification")
        for phase in results:
            folder = output / phase
            folder.mkdir()
            prefix = [] if phase == "rook" else [
                "sudo", "-n", "env",
                "PATH=/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"]
            results[phase] = "FAIL"
            # A failed teardown must stop the next cluster from starting.
            subprocess.run([*prefix, sys.executable, "-Bu", "-m", "robot",
                            "--outputdir", folder, "--include", phase,
                            *variables, "test/robot/candidate.robot"],
                           check=True)
            test, = ElementTree.parse(folder / "output.xml").findall(
                "./suite/test")
            status = test.find("status").attrib["status"]
            absent = phase == "upgrade" and not inputs["stable"]
            if status != ("SKIP" if absent else "PASS"):
                raise RuntimeError(f"Unexpected {phase} outcome: {status}")
            if not absent:
                record["evidence"][phase] = live_evidence(
                    folder, inputs, record["evidence"])
            results[phase] = status
        record["passed"] = True
    finally:
        (output / "qualification.json").write_text(
            json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
