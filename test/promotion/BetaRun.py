"""Run the real writer with local Actions records and an in-memory registry."""
from copy import deepcopy
from hashlib import sha256
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch
from zipfile import ZipFile

from robot.api.deco import keyword
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
loader = SourceFileLoader("writer", str(ROOT / "scripts/promote-beta"))
writer = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(writer)
import beta_evidence  # noqa: E402
PIN = "sha256:" + "a" * 64
NEXT = "sha256:" + "b" * 64


class BetaRun:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def load_workflow(self, name):
        path = ROOT / ".github/workflows" / (name + ".yaml")
        return yaml.load(path.read_text(), Loader=yaml.BaseLoader)

    @keyword
    def a_scheduled_beta_run(self, line):
        self.line = line
        versions = dict(tentacle="20.2.4", squid="19.2.3", quincy="17.2.9")
        version = versions[line]
        revision = f"{version}-amd64-20261212T093654718Z"
        self.subject = dict(line=line, digest=PIN, previous="absent",
                            state="qualify", revision=revision,
                            image=f"{writer.IMAGE_REPO}@{PIN}")
        self.env = dict(GITHUB_RUN_ID="123", GITHUB_SHA="a" * 40,
                        GITHUB_REPOSITORY=writer.GITHUB_REPO,
                        GITHUB_REF="refs/heads/main", GITHUB_RUN_ATTEMPT="3",
                        GITHUB_EVENT_NAME="schedule", LINE=line,
                        DRY_RUN="false", GITHUB_STEP_SUMMARY="summary")
        self.needs = {}
        for job, outputs in (
            ("resolve", dict(subject=json.dumps(self.subject))),
            ("cephadm", dict(digest=PIN, artifact_id="11", attempt="1")),
            ("rook", dict(digest=PIN, artifact_id="22", attempt="2")),
            ("record", dict(artifact_id="33", attempt="2")),
        ):
            self.needs[job] = dict(result="success", outputs=outputs)
        self.saved = deepcopy(writer.qualification(
            self.needs, "123", "2", self.env["GITHUB_SHA"]))
        self.expired = self.drift = None
        self.writes = []
        self.tags = {tag: PIN for tag in writer.RELEASES[line].edge}
        self.tags[revision] = PIN

    @keyword
    def change_the_run(self, key, value):
        if key == "expired":
            self.expired = value
        elif key == "drift":
            self.drift = value
        elif key == "saved":
            self.saved["subject"]["digest"] = NEXT
        elif "." in key:
            job, field = key.split(".")
            entry = self.needs[job]
            (entry if field == "result" else entry["outputs"])[field] = value
        else:
            self.env[key] = value

    def metadata(self, path):
        if path.startswith("releases/tags/"):
            return {}
        key = path.removeprefix("actions/artifacts/")
        suffix = {"11": "cephadm-123-1", "22": "rook-123-2",
                  "33": "qualification-123-2"}[key]
        return dict(id=int(key), name=f"{self.line}-beta-{suffix}",
                    expired=key == self.expired, size_in_bytes=len(self.zip),
                    digest="sha256:" + sha256(self.zip).hexdigest(),
                    workflow_run=dict(id=123, head_sha=self.env["GITHUB_SHA"]))

    def write(self, digest, tag):
        self.writes.append(tag)
        self.tags[tag] = digest
        if self.drift:
            for alias in writer.RELEASES[self.line].edge:
                self.tags[alias] = NEXT

    def manifest(self, tag, optional=False):
        if optional and tag not in self.tags:
            return None
        return self.tags[tag], "application/vnd.oci.image.manifest.v1+json"

    @keyword
    def run_the_beta_command(self, action="publish"):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("qualification.json", json.dumps(self.saved))
        self.zip = data.getvalue()
        registry = Mock(repo=writer.IMAGE_REPO)
        registry.manifest.side_effect = self.manifest
        registry.tag.side_effect = self.write
        self.env["RESULTS"] = json.dumps(self.needs)
        cwd = Path.cwd()
        with (tempfile.TemporaryDirectory() as tmp,
              patch.dict(os.environ, self.env, clear=True),
              patch.object(writer, "github", self.metadata),
              patch.object(beta_evidence, "github", self.metadata),
              patch.object(beta_evidence, "github_get", return_value=self.zip),
              patch.object(writer, "Registry", return_value=registry),
              patch.object(writer, "verify_receipt",
                           return_value=self.subject)):
            os.chdir(tmp)
            try:
                writer.main(action)
            finally:
                os.chdir(cwd)
            path = "qualification" if action == "record" else "publication"
            return json.loads((Path(tmp) / f"{path}.json").read_text())

    @keyword
    def observed_writes(self):
        return self.writes
