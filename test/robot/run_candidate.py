"""Run one Candidate suite in order with only the LXD phases under sudo."""
import json
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


def live_evidence(folder, inputs):
    """A Robot PASS alone can also come from a dry run."""
    upgrade = folder.name == "upgrade"
    source = inputs["stable"] if upgrade else inputs["image"]
    path = folder / "samples.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    times = [0] if upgrade else range(0, 7201, 300)
    if len(rows) != len(times):
        raise ValueError(f"Incomplete {folder.name} evidence")
    for due, row in zip(times, rows):
        if not (row["phase"] == ("upgraded" if upgrade else f"sample-{due}")
                and row["elapsed"] >= due
                and (upgrade or row["elapsed"] < due + 300)
                and row["fsid"] and row["fsid"] == rows[0]["fsid"]
                and row["health"] == "HEALTH_OK" and row["object"]
                and row["source"] == source.split("@")[1]
                and row["digest"] == inputs["image"].split("@")[1]):
            raise ValueError(f"Inconsistent {folder.name} evidence")
    return dict(fsid=rows[0]["fsid"], samples=len(rows),
                elapsed=rows[-1]["elapsed"], digest=rows[-1]["digest"])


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
                record["evidence"][phase] = live_evidence(folder, inputs)
            results[phase] = status
        record["passed"] = True
    finally:
        (output / "qualification.json").write_text(
            json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
