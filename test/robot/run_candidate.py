"""Run one Candidate suite in order with only the LXD phases under sudo."""
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


def run(output):
    inputs = json.loads((output / "inputs.json").read_text())
    results = dict.fromkeys(("rook", "cephadm", "upgrade"), "NOT RUN")
    record = dict(inputs, results=results, passed=False)
    variables = [v for key in ("line", "image", "stable", "skip_reason")
                 for v in ("-v", f"{key.upper()}:{inputs[key]}")]
    try:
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
            results[phase] = status
        record["passed"] = True
    finally:
        (output / "qualification.json").write_text(
            json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
