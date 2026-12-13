"""Run the actual qualification record and gate commands on local inputs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from robot.api.deco import keyword
from WorkflowSteps import load


class EvidenceSteps:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def the_resolver_reports(self, state):
        self.subject = {"image": "image", "line": "squid", "state": state}
        self.reports = {}

    @keyword
    def the_smoke_results_are(self, cephadm, rook):
        self.results = {"resolve": "success", "cephadm": cephadm, "rook": rook}
        for client, artifact in (("cephadm", "101"), ("rook", "202")):
            if self.results[client] == "skipped":
                artifact = ""
            self.the_client_upload(client, artifact, "1" if artifact else "")

    @keyword
    def the_client_upload(self, client, artifact, attempt):
        self.reports[client.upper() + "_ID"] = artifact
        self.reports[client.upper() + "_ATTEMPT"] = attempt

    @keyword
    def the_recorded_qualification(self):
        return self.proof

    @keyword
    def qualification_is_evaluated(self, skip_unchanged: bool):
        job = load("qualify_beta.yaml")["jobs"]["evidence"]
        record, _, gate = job["steps"]
        env = {
            "PATH": os.environ["PATH"],
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "canonical/ceph-containers",
            "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_SHA": "a" * 40, "GITHUB_OUTPUT": "outputs",
            "GITHUB_STEP_SUMMARY": "summary",
            "SUBJECT": json.dumps(self.subject, indent=2),
            "SKIP_UNCHANGED": json.dumps(skip_unchanged),
            **self.reports,
            **{job.upper(): value for job, value in self.results.items()},
        }
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["bash", "-eu", "-c", record["run"]],
                           cwd=directory, env=env, check=True, timeout=15)
            path = Path(directory) / "qualification.json"
            self.proof = json.loads(path.read_text())
            self.gate = subprocess.run(
                ["bash", "-eu", "-c", gate["run"]], cwd=directory, env=env,
                text=True, capture_output=True, timeout=15)

    @keyword
    def the_gate_exit_status(self):
        return self.gate.returncode, self.gate.stderr

    @keyword
    def the_qualification_inputs(self):
        return self.subject, self.results
