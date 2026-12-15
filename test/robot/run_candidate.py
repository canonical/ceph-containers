"""Run one Candidate suite in order with only the LXD phases under sudo."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


def live_evidence(folder, inputs, prior):
    """Require fresh samples from the expected client on a new cluster."""
    upgrade = folder.name == "upgrade"
    client = "cephadm" if upgrade else folder.name
    source = inputs["stable"] if upgrade else inputs["image"]
    path = folder / "samples.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    times = [0] if upgrade else range(0, 7201, 300)
    if len(rows) != len(times):
        raise ValueError(f"Incomplete {folder.name} evidence")
    if any(rows[0]["fsid"] == other["fsid"] for other in prior.values()):
        raise ValueError(f"Reused cluster in {folder.name} evidence")
    last = max((other["last"] for other in prior.values()), default=0)
    objects = set()
    for due, row in zip(times, rows):
        stamp = row.get("time")
        phase = "upgraded" if upgrade else f"sample-{due}"
        if not (type(stamp) in (int, float) and math.isfinite(stamp)
                and stamp > last):
            raise ValueError(f"Bad time in {folder.name} evidence at {phase}")
        if not (row.get("client") == client and row["phase"] == phase
                and row["elapsed"] >= due
                and (upgrade or row["elapsed"] < due + 300)
                and row["fsid"] and row["fsid"] == rows[0]["fsid"]
                and row["health"] == "HEALTH_OK"
                and row["object"] and row["object"] not in objects
                and row["source"] == source.split("@")[1]
                and row["digest"] == inputs["image"].split("@")[1]):
            raise ValueError(f"Inconsistent {folder.name} evidence at {phase}")
        if client == "rook":
            acting = row.get("acting", [])
            if (not isinstance(acting, list) or len(acting) != 3
                    or not all(type(i) is int and i >= 0 for i in acting)
                    or len(set(acting)) != 3):
                raise ValueError("Invalid Rook replica placement")
        objects.add(row["object"])
        last = stamp
    return dict(fsid=rows[0]["fsid"], first=rows[0]["time"], last=last,
                samples=len(rows), elapsed=rows[-1]["elapsed"],
                digest=rows[-1]["digest"])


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
