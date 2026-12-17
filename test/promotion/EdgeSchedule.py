"""Offline GitHub operations for the real Edge scheduling decision."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from robot.api.deco import keyword

from BetaFixture import BetaFixture
from BetaRun import PIN
import edge_schedule


class EdgeSchedule:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def an_edge_schedule(self, line, created="2026-12-04T10:29:00Z"):
        self.line = line
        self.now = edge_schedule.timestamp(created)
        self.fixture = BetaFixture()
        self.fixture.configure_beta_fixture("unused")
        self.builds = []
        self.records = {}
        self.coordinators = {"80": self.scheduler(created, "schedule")}
        self.env = dict(GITHUB_REPOSITORY="canonical/ceph-containers",
                        GITHUB_REF="refs/heads/main", GITHUB_RUN_ID="80",
                        GITHUB_OUTPUT="output", GITHUB_STEP_SUMMARY="summary",
                        GITHUB_EVENT_NAME="schedule")
        self.posts = []

    def scheduler(self, created, event):
        repo = dict(full_name="canonical/ceph-containers")
        return dict(event=event, head_branch="main", repository=repo,
                    head_repository=repo, head_sha="c" * 40,
                    path=".github/workflows/publish_edge.yaml",
                    created_at=created)

    @keyword
    def a_published_edge(self, event, created="2026-12-03T22:35:00Z",
                         actor="user", published=None):
        self.fixture.add_edge_receipt("20.2.4-amd64-20261203T100301001Z", PIN)
        if published:
            self.fixture.receipts[0]["published_at"] = published
            job = self.fixture.jobs["1"][0]
            for record in (job, job["steps"][0]):
                record.update(started_at=published, completed_at=published)
        build = self.fixture.runs["1", 1]
        build.update(event=event, created_at=created, actor=dict(login=actor))
        self.builds.append(build)

    @keyword
    def a_build(self, branch, event, status, actor="user"):
        self.builds.append(dict(head_branch=branch, event=event, status=status,
                                actor=dict(login=actor), id=42,
                                created_at="2026-12-04T10:27:41Z"))

    @keyword
    def a_dispatch_record(self, slot, event="schedule"):
        self.coordinators["79"] = self.scheduler(slot, event)
        key = edge_schedule.timestamp(slot)
        self.records[f"edge-dispatch-{self.line}-{key:%Y%m%dT%H%MZ}"] = dict(
            slot=key.isoformat(), line=self.line, workflow_run_id=1)

    @keyword
    def an_untrusted_receipt(self):
        self.fixture.receipts[0]["author"]["login"] = "another-account"

    @keyword
    def a_late_retry(self, now):
        self.now = edge_schedule.timestamp(now)

    def api(self, path, paginate=False):
        url = urlsplit(path)
        if url.path == "actions/workflows/publish_edge.yaml/runs":
            branch, = parse_qs(url.query)["branch"]
            return [{"workflow_runs": []}, {"workflow_runs": [
                item for item in self.builds if item["head_branch"] == branch
            ]}]
        if url.path == "actions/artifacts":
            name, = parse_qs(url.query)["name"]
            artifact = dict(id=55, workflow_run=dict(id=79))
            return [{"artifacts": [artifact] if name in self.records else []}]
        if path in ("actions/runs/79", "actions/runs/80"):
            return self.coordinators[path.rsplit("/", 1)[1]]
        return self.fixture.api(path, paginate)

    def post(self, *args):
        self.posts.append(list(args))
        return b'{"workflow_run_id": 123}'

    @keyword
    def run_edge_scheduler(self):
        before = Path.cwd()
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, self.env),
            patch.object(edge_schedule, "github", self.api),
            patch.object(edge_schedule, "command", self.post),
            patch.object(edge_schedule, "read_record",
                         lambda _, name, *args: self.records[name]),
            patch.object(edge_schedule, "datetime",
                         wraps=edge_schedule.datetime)
            as clock,
        ):
            clock.now.return_value = self.now
            try:
                os.chdir(tmp)
                edge_schedule.main(self.line)
                output = Path("output")
                return dict(
                    summary=Path("summary").read_text(), posts=self.posts,
                    artifact=output.read_text().strip()
                    if output.exists() else "",
                    record=json.loads(Path("edge-dispatch.json").read_text())
                    if output.exists() else None)
            finally:
                os.chdir(before)

    @keyword
    def requested_dispatches(self):
        return self.posts
