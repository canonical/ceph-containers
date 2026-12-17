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
        self.PromotionError = ceph_release.PromotionError
        path = root / "scripts/promote-beta"
        assert path.is_file(), "Production beta helper is missing"
        self.beta = SimpleNamespace(**runpy.run_path(str(path)))
        self.registry = self.beta.Registry(repo)
        self.receipts = []
        self.runs = {}
        self.jobs = {}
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
        self.runs[run, 1] = {
            "id": int(run), "path": ".github/workflows/publish_edge.yaml",
            "run_attempt": 1, "status": "completed",
            "workflow_id": 69232314, "head_branch": "main", "event": "push",
            "conclusion": "success", "head_sha": source,
            "head_repository": {"full_name": "canonical/ceph-containers"},
            "repository": {"full_name": "canonical/ceph-containers"},
        }
        published = f"2026-12-04T{int(run):02}:00:00Z"
        end = f"2026-12-04T{int(run):02}:00:02Z"
        self.jobs[run] = [{
            "name": "publish_receipt", "status": "completed",
            "conclusion": "success",
            "run_id": int(run), "run_attempt": 1, "head_sha": source,
            "started_at": published, "completed_at": end,
            "steps": [{
                "name": "Publish the inventory as a prerelease (never Latest)",
                "status": "completed", "conclusion": "success",
                "started_at": published, "completed_at": end,
            }],
        }]
        self.refs[tag] = {"object": {"type": "commit", "sha": source}}
        self.receipts.insert(0, {
            "target_commitish": source,
            "tag_name": tag, "draft": False, "prerelease": True,
            "published_at": published,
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
        if path.startswith("actions/runs/"):
            _, _, run, *rest = path.split("/")
            if rest == ["jobs?filter=all&per_page=100"] and paginate:
                return [{"jobs": self.jobs[run]}]
            if len(rest) == 2 and rest[0] == "attempts":
                return self.runs[run, int(rest[1])]
        raise AssertionError(f"Unexpected GitHub API call: {path}")

    @keyword
    def resolve_tick(self):
        manifest = self.registry.manifest

        def read(tag, optional=False):
            if self.read_error and tag.startswith("tentacle-beta"):
                raise self.PromotionError("registry denied the request")
            return manifest(tag, optional=optional)

        no_write = AssertionError("resolve must not write")
        with (
            patch.object(self.registry, "manifest", read),
            patch.object(self.registry, "tag", side_effect=no_write),
        ):
            return self.resolve(self.registry, self.api)

    @keyword
    def the_edge_digest_is_resolved(self):
        self.subject = self.resolve_tick()

    @keyword
    def the_pinned_revision_and_digest_should_be(self, revision, digest):
        assert self.subject["state"] == "qualify", self.subject
        assert self.subject["revision"] == revision, self.subject
        expected_image = f"{self.registry.repo}@{digest}"
        assert self.subject["image"] == expected_image, self.subject

    @keyword
    def beta_should_already_match_edge(self):
        assert self.subject["state"] == "no-change", self.subject

    @keyword
    def a_newer_run_publishes_beta(self):
        subject = self.resolve_tick()
        self.beta.publish(self.registry, self.api, subject,
                          cephadm_result="success", rook_result="success")

    @keyword
    def publish_pinned_digest(self, cephadm_result, rook_result):
        tag = self.registry.tag

        def write(digest, alias):
            self.writes.append(alias)
            if alias == "tentacle-beta" and self.second_write:
                wrong, self.second_write = self.second_write, None
                if wrong == "fail":
                    raise self.PromotionError("injected registry failure")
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
        self.runs["1", 1]["head_branch"] = "feature/other"

    @keyword
    def beta_registry_reads_return_an_error(self):
        self.read_error = True
