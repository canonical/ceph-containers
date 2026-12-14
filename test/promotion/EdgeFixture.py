"""Drive the edge admission script without a GitHub or GHCR credential."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

from robot.api.deco import keyword


ROOT = Path(__file__).resolve().parents[2]


class EdgeFixture:
    ROBOT_LIBRARY_SCOPE = "TEST"
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def configure_edge_fixture(self, repo, revision, digest, tmp):
        assert repo.startswith("127.0.0.1:"), "Expected a loopback registry"
        self.fault = ""
        self.root = Path(tempfile.mkdtemp(dir=tmp, prefix="edge-"))
        self.assets = self.root / "inventory"
        self.assets.mkdir()
        for name in ("sbom.spdx.json", "packages.tsv", "kubectl.txt"):
            (self.assets / name).write_text("fixture inventory\n")
        bindir = self.root / "bin"
        bindir.mkdir()
        for tool in ("crane", "docker", "gh"):
            wrapper = bindir / tool
            stub = Path(__file__).with_name("edge_commands.py")
            cmd = shlex.join((sys.executable, str(stub), tool))
            wrapper.write_text(f'#!/bin/sh\nexec {cmd} "$@"\n')
            wrapper.chmod(0o755)
        self.git("init", "-b", "main")
        self.git("remote", "add", "origin", ".")
        self.commit()
        self.source = self.git("rev-parse", "HEAD").strip()
        self.output = self.root / "output"
        self.env = dict(
            os.environ,
            PATH=f"{bindir}:{os.environ['PATH']}",
            EDGE_FIXTURE_DIR=str(self.root),
            EDGE_REAL_CRANE=shutil.which("crane"),
            GITHUB_OUTPUT=str(self.output),
            GITHUB_STEP_SUMMARY=str(self.root / "summary"),
            GITHUB_REPOSITORY="canonical/ceph-containers",
            GITHUB_SERVER_URL="https://github.com",
            GITHUB_RUN_ID="42",
            GITHUB_SHA=self.source,
            GH_TOKEN="",
            REVISION=revision,
            DIGEST=digest,
            TARGET_ARCH="amd64",
            VERSION=revision.split("-")[0],
        )
        self.repo = repo

    def git(self, *args):
        return subprocess.run(("git", *args), cwd=self.root, check=True,
                              text=True, capture_output=True).stdout

    def commit(self):
        self.git("-c", "user.name=Fixture",
                 "-c", "user.email=test@example.org",
                 "-c", "commit.gpgSign=false", "commit",
                 "--allow-empty", "-m", "Test fixture commit")

    def publish(self):
        self.output.write_text("")
        cmd = ("bash", str(ROOT / "scripts/admit-tentacle-edge"),
               str(self.assets), self.repo)
        return subprocess.run(cmd, cwd=self.root, env=self.env, timeout=30,
                              text=True, capture_output=True)

    def qualify(self):
        self.output.write_text("")
        (self.root / "docker-calls").unlink(missing_ok=True)
        cmd = ("bash", str(ROOT / "scripts/qualify-tentacle-edge"), self.repo,
               self.env["REVISION"], self.env["VERSION"])
        env = dict(self.env, EDGE_TEST_SMOKE_FAULT=self.fault)
        return subprocess.run(cmd, cwd=self.root, env=env, timeout=30,
                              text=True, capture_output=True)

    @keyword
    def the_edge_smoke_will_fail_at(self, fault):
        self.fault = fault

    @keyword
    def edge_smoke_runs_against_the_staged_revision(self):
        self.smoke = self.qualify()

    @keyword
    def edge_smoke_should_use_only_the_staged_digest(self):
        assert self.smoke.returncode == 0, self.smoke.stderr
        image = f"{self.repo}@{self.env['DIGEST']}"
        logs = (self.root / "docker-calls").read_text().splitlines()
        commands = [json.loads(line) for line in logs]
        assert commands == [
            ["pull", image],
            ["image", "inspect", "--format", '{{index .Config.Labels "ceph"}}',
             image],
            ["run", "--rm", "--entrypoint", "dpkg-query", image,
             "-W", "-f=${Version}", "ceph-common"],
            ["run", "--rm", "--entrypoint", "ceph", image, "--version"],
        ], commands
        revision, digest = self.env["REVISION"], self.env["DIGEST"]
        assert self.output.read_text() == f"tag={revision}\ndigest={digest}\n"

    @keyword
    def edge_smoke_should_fail_without_admission_outputs(self):
        assert (self.root / "docker-calls").exists(), self.smoke.stderr
        assert self.smoke.returncode != 0, self.smoke.stdout
        assert not self.output.read_text()

    @keyword
    def edge_publication_is_attempted(self):
        self.publication = self.publish()

    @keyword
    def the_edge_writer_should_succeed(self):
        assert self.publication.returncode == 0, self.publication.stderr

    @keyword
    def the_edge_writer_should_fail(self):
        assert self.publication.returncode != 0, self.publication.stdout

    @keyword
    def the_edge_receipt_should_identify(self, revision, digest):
        version, arch, stamp = revision.split("-")
        tag = f"rock/tentacle/{version}/{arch}/{stamp}"
        assert self.output.read_text() == f"release={tag}\n"
        notes = (self.root / "receipt.md").read_text()
        assert f"Image revision: `{self.repo}:{revision}`" in notes
        assert f"Pull by digest: `{self.repo}@{digest}`" in notes
        assert f"Source: `{self.source}`" in notes
        assert "/actions/runs/42)" in notes

    @keyword
    def only_edge_aliases_were_written(self):
        tags = (self.root / "tag-writes").read_text().splitlines()
        assert tags == ["dev-edge-amd64", "tentacle-edge-amd64", "dev-edge",
                        "tentacle-edge"], tags

    @keyword
    def no_github_release_calls_were_made(self):
        assert not (self.root / "gh-calls").exists()
        self.no_receipt_should_be_ready_to_publish()

    @keyword
    def no_receipt_should_be_ready_to_publish(self):
        assert not self.output.read_text()

    @keyword
    def the_draft_should_have_been_created_only_once(self):
        calls = (self.root / "gh-calls").read_text().splitlines()
        assert calls == ["view", "create", "upload", "view", "upload"], calls

    @keyword
    def main_advances_after_qualification(self):
        self.commit()

    @keyword
    def an_inventory_file_is_missing(self):
        (self.assets / "packages.tsv").unlink()

    @keyword
    def inventory_upload_fails(self):
        (self.root / "fail-upload").touch()

    @keyword
    def the_edge_compatibility_tag_write_fails(self):
        (self.root / "fail-tag").touch()

    @keyword
    def the_edge_receipt_already_exists_and_is_public(self):
        release = {"isDraft": False, "targetCommitish": self.source}
        (self.root / "draft.json").write_text(json.dumps(release))
