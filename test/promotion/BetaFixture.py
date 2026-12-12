"""Substitute the GitHub API, not the registry or the promotion logic."""
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote

from robot.api.deco import keyword


class BetaFixture:
    ROBOT_LIBRARY_SCOPE = "SUITE"
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def configure_beta_fixture(self, repo):
        root = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(root / "scripts"))
        import ceph_release
        self.resolve = ceph_release.resolve
        path = root / "scripts/promote-beta"
        assert path.is_file(), "Production beta helper is missing"
        self.beta = SimpleNamespace(**runpy.run_path(str(path)))
        self.registry = self.beta.Registry(repo)
        self.receipts = []
        self.runs = {}
        self.refs = {}
        self.subject = None
        self.second_write = None
        self.read_error = False
        self.writes = []

    @keyword
    def add_edge_receipt(self, revision, digest):
        version, arch, stamp = revision.split("-")
        tag = f"rock/tentacle/{version}/{arch}/{stamp}"
        run = str(len(self.runs) + 1)
        source = f"{int(run):040x}"
        self.runs[run] = {
            "id": int(run), "path": ".github/workflows/publish_edge.yaml",
            "workflow_id": 69232314, "head_branch": "main", "event": "push",
            "conclusion": "success", "head_sha": source,
            "head_repository": {"full_name": "canonical/ceph-containers"},
            "repository": {"full_name": "canonical/ceph-containers"},
        }
        self.refs[tag] = {"object": {"type": "commit", "sha": source}}
        self.receipts.insert(0, {
            "target_commitish": source,
            "tag_name": tag, "draft": False, "prerelease": True,
            "published_at": f"2026-12-04T{int(run):02}:00:00Z",
            "author": {"login": "github-actions[bot]"},
            "body": (f"Image revision: `ghcr.io/canonical/ceph:{revision}`\n\n"
                     f"Pull by digest: `ghcr.io/canonical/ceph@{digest}`\n\n"
                     f"Source: `{source}` · [Qualification run]"
                     "(https://github.com/canonical/ceph-containers"
                     f"/actions/runs/{run})\n"),
            "assets": [{"name": name, "size": 1} for name in
                       ("sbom.spdx.json", "packages.tsv", "kubectl.txt")],
        })

    def api(self, path, paginate=False):
        path = unquote(path)
        if path == "releases?per_page=100" and paginate:
            return [self.receipts]
        if path.startswith("releases/tags/"):
            tag = path.removeprefix("releases/tags/")
            return next(r for r in self.receipts if r["tag_name"] == tag)
        if path.startswith("git/ref/tags/"):
            return self.refs[path.removeprefix("git/ref/tags/")]
        if path.endswith("/jobs?per_page=100") and paginate:
            return [{"jobs": [{"name": "publish_receipt",
                               "conclusion": "success"}]}]
        if path.startswith("actions/runs/"):
            return self.runs[path.removeprefix("actions/runs/")]
        raise AssertionError(f"Unexpected GitHub API call: {path}")

    @keyword
    def resolve_tick(self):
        manifest = self.registry.manifest

        def read(tag, optional=False):
            if self.read_error and tag.startswith("tentacle-beta"):
                raise self.beta.PromotionError("registry denied the request")
            return manifest(tag, optional=optional)

        no_write = AssertionError("resolve must not write")
        with (
            patch.object(self.registry, "manifest", read),
            patch.object(self.registry, "tag", side_effect=no_write),
        ):
            return self.resolve(self.registry, self.api)

    @keyword
    def a_tick_is_resolved(self):
        self.subject = self.resolve_tick()

    @keyword
    def the_tick_should_test(self, revision, digest):
        assert self.subject["state"] == "qualify", self.subject
        assert self.subject["revision"] == revision, self.subject
        expected_image = f"{self.registry.repo}@{digest}"
        assert self.subject["image"] == expected_image, self.subject

    @keyword
    def the_tick_should_be_no_change(self):
        assert self.subject["state"] == "no-change", self.subject

    @keyword
    def a_fresh_tick_completes_successfully(self):
        subject = self.resolve_tick()
        self.beta.publish(self.registry, self.api, subject,
                          cephadm_result="success", rook_result="success")

    @keyword
    def publication_is_attempted(self, cephadm_result, rook_result):
        tag = self.registry.tag

        def write(digest, alias):
            self.writes.append(alias)
            if alias == "tentacle-beta" and self.second_write:
                wrong, self.second_write = self.second_write, None
                if wrong == "fail":
                    raise self.beta.PromotionError("injected registry failure")
                digest = wrong
            tag(digest, alias)

        with patch.object(self.registry, "tag", write):
            self.beta.publish(self.registry, self.api, self.subject,
                              cephadm_result, rook_result)

    @keyword
    def only_beta_aliases_were_written(self):
        assert self.writes == ["tentacle-beta-amd64", "tentacle-beta"]

    @keyword
    def no_beta_writes_were_attempted(self):
        assert not self.writes, self.writes

    @keyword
    def the_second_beta_write_fails(self):
        self.second_write = "fail"

    @keyword
    def the_second_write_leaves_the_wrong_manifest(self, digest):
        self.second_write = digest

    @keyword
    def the_edge_run_was_on_an_untrusted_ref(self):
        self.runs["1"]["head_branch"] = "feature/other"

    @keyword
    def beta_registry_reads_return_an_error(self):
        self.read_error = True
