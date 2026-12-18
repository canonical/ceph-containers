"""Run the Candidate CLI with archived Robot evidence and a local registry."""
from contextlib import redirect_stderr
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from robot.api.deco import keyword

from CandidateFixture import CandidateFixture, NEXT, PIN
import promote_candidate


class CandidatePublication:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def a_qualified_beta(self, line="tentacle", stable="absent"):
        self.fixture = CandidateFixture()
        self.fixture.a_published_beta(line)
        if stable != "absent":
            self.fixture.change_candidate_input("stable", stable)
        self.inputs = self.fixture.resolve_candidate()
        self.samples, self.reports = {}, {}
        with (TemporaryDirectory() as tmp,
              patch("CandidateSoak.logger.console")):
            root = Path(tmp)
            self.fixture.a_disposable_cluster(root)
            self.fixture.simulate_cluster_sequence(self.inputs["stable"])
            record = root / "qualification.json"
            self.record = json.loads(record.read_text())
            self.record.update(self.inputs)
            for client in ("rook", "cephadm"):
                path = root / client / "samples.jsonl"
                self.samples[client] = [
                    json.loads(row) for row in path.read_text().splitlines()]
                self.set_client_report(client, client, "PASS", "PASS")
        self.env = dict(
            GITHUB_REPOSITORY="canonical/ceph-containers",
            GITHUB_WORKFLOW_REF="canonical/ceph-containers/.github/"
            "workflows/qualify_candidate.yaml@refs/heads/main",
            GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="schedule",
            GITHUB_RUN_ID="456", GITHUB_RUN_ATTEMPT="1", GITHUB_SHA="b" * 40,
            GITHUB_STEP_SUMMARY="summary", DRY_RUN="false")
        self.metadata = dict(
            id=55, name=f"{line}-candidate-456-1", expired=False,
            workflow_run=dict(id=456, head_sha=self.env["GITHUB_SHA"]))
        self.line = line
        self.alias = f"{line}-candidate"
        self.digest = PIN
        self.tags = self.fixture.beta.tags
        self.tags.update({"another-candidate": NEXT, f"{line}-latest": NEXT})
        self.initial = self.tags.copy()
        self.writes = self.fixture.beta.writes
        self.writes.clear()
        self.fixture.tag = self.fixture.beta.write
        return self

    @keyword
    def set_client_report(self, client, tag, test, suite):
        self.reports[client] = (
            f'<robot><suite><test><tag>{tag}</tag>'
            f'<status status="{test}"/></test>'
            f'<status status="{suite}"/></suite></robot>')

    @keyword
    def change_a_publication_input(self, field, value):
        self.fixture.change_candidate_input(field, value)

    @keyword
    def candidate_readback_differs(self):
        def tag(digest, alias):
            self.fixture.beta.write(digest, alias)
            self.tags[alias] = NEXT

        self.fixture.tag = tag

    def _gh(self, args, **options):
        if args[-1].endswith("actions/artifacts/55"):
            digest = "sha256:" + sha256(self.data).hexdigest()
            data = json.dumps({"digest": digest, **self.metadata}).encode()
        elif args[-1].endswith("actions/artifacts/55/zip"):
            data = self.data
        else:
            return self.fixture._gh(args, **options)
        return subprocess.CompletedProcess(args, 0, data)

    @keyword
    def run_candidate_writer(self, mode="publish", attempt="1"):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("inputs.json", json.dumps(self.inputs))
            archive.writestr("qualification.json", json.dumps(self.record))
            for client, rows in self.samples.items():
                archive.writestr(f"{client}/samples.jsonl",
                                 "\n".join(map(json.dumps, rows)))
            for client, report in self.reports.items():
                archive.writestr(f"{client}/output.xml", report)
        self.data = data.getvalue()
        self.metadata["size_in_bytes"] = len(self.data)
        args = [self.line, "55", attempt]
        if mode == "publish":
            args.append("--publish")
        cwd = Path.cwd()
        with (TemporaryDirectory() as tmp, redirect_stderr(StringIO()) as err,
              patch.dict(os.environ, self.env, clear=True),
              patch.object(subprocess, "run", self._gh),
              patch.object(promote_candidate, "Registry",
                           return_value=self.fixture)):
            os.chdir(tmp)
            try:
                promote_candidate.main(args)
                self.summary = Path("summary").read_text()
                path = Path("publication.json")
                return json.loads(path.read_text()) if path.exists() else None
            except SystemExit as error:
                raise RuntimeError(err.getvalue()) from error
            finally:
                os.chdir(cwd)
