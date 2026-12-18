"""Supply the clock, registry and Actions data for Candidate scheduling."""
from unittest.mock import patch

from robot.api.deco import keyword

from CandidateFixture import CandidateFixture
from BetaRun import NEXT, PIN
import plan_candidate as plan


class CandidateSchedule:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def a_candidate_trigger(self, event, day, line=""):
        self.event, self.day, self.line = event, day, line

    @keyword
    def planned_lines(self):
        run = dict(created_at=self.day + "T16:17:09Z")
        with patch.object(plan, "github", return_value=run):
            return plan.releases(self.event, "777", self.line)

    @keyword
    def a_candidate_channel(self, line, state="absent"):
        self.line = line
        self.registry = CandidateFixture()
        self.registry.a_published_beta(line)
        self.proof = self.registry.resolve_candidate()
        self.records, self.lookups = [], []
        if state in ("equal", "older"):
            self.registry.beta.tags[line + "-candidate"] = (
                PIN if state == "equal" else NEXT)
        elif state == "split":
            self.registry.change_candidate_input("beta", "")
        elif state == "inaccessible":
            self.registry.error = True

    @keyword
    def a_beta_record(self, run, attempt, state="current"):
        name = f"{self.line}-beta-publication-{run}-{attempt}"
        branch = "test" if state == "branch" else "main"
        owner = dict(id=int(run), head_branch=branch, repository_id=1,
                     head_repository_id=2 if state == "fork" else 1)
        self.records.append(dict(name=name, id=len(self.records) + 1,
                                 created_at="2026-12-18T16:17:08Z",
                                 workflow_run=owner,
                                 expired=state == "expired"))

    def publication(self, line, run, attempt):
        self.lookups.append(f"{line}/{run}/{attempt}")
        if (run, attempt) == ("123", "3"):
            return self.proof
        if (run, attempt) == ("124", "1"):
            return dict(publication=dict(digest=NEXT))
        if run == "128":
            raise plan.UnpublishedAttempt("Beta run has not finished")
        raise ValueError("unverified Beta publication")

    @keyword
    def candidate_selection(self, dry_run=False, run="", attempt=""):
        pages = [dict(artifacts=[record]) for record in self.records]
        with (patch.object(plan, "github", return_value=pages),
              patch.object(plan, "publication", self.publication)):
            return plan.select(self.registry, self.line, dry_run, run, attempt)

    @keyword
    def requested_publications(self):
        return self.lookups
