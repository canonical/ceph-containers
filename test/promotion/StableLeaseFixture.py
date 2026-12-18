"""Exercise the two CLIs with a simulated lab and real private state files."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import fcntl
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from robot.api.deco import keyword, library

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "robot"))
import provision_stable as owner  # noqa: E402
import start_stable as launch  # noqa: E402


@library(auto_keywords=False)
class StableLeaseFixture:
    @keyword
    def a_weekly_controller(self):
        self.stack = ExitStack()
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.requests = []
        self.launches = []
        self.cycle = "2026-12-14"
        self.state = "reserve"
        self.fault = None
        self.job = str(uuid4())
        self.end = (datetime.now(timezone.utc) + timedelta(days=6)).isoformat()
        self.stack.enter_context(patch.object(
            owner, "week", lambda: self.cycle))
        self.stack.enter_context(patch.object(
            owner, "testflinger", self.lab))
        self.stack.enter_context(patch.object(
            owner, "subprocess", Mock(run=self.setup)))
        self.stack.enter_context(patch.object(
            launch, "subprocess", Mock(run=self.ssh,
                                       check_output=subprocess.check_output)))
        return str(self.root / "ready" / (self.cycle + ".json"))

    @keyword
    def close_controller(self):
        self.stack.close()

    def lab(self, command, *args, request=None):
        if command == "submit":
            if self.fault == "offline":
                raise subprocess.CalledProcessError(
                    1, "testflinger-cli", stderr=(
                        "ERROR: No online agents available for queue "
                        "ceph-qa-1. If you want to wait for agents..."))
            self.requests.append(json.loads(request))
            if self.fault == "timeout":
                raise subprocess.TimeoutExpired("testflinger-cli", 90)
            return self.job
        if command == "show":
            spec = dict(self.requests[-1], job_id=self.job)
            if self.fault == "other job":
                spec["tags"] = ["unrelated-job"]
            return json.dumps(spec)
        if command == "results":
            output = ("You can now connect to ubuntu@192.0.2.1\n"
                      f"Reservation expires at: [{self.end}]\n"
                      f"testflinger-cli cancel {self.job}")
            return json.dumps(dict(job_state=self.state, provision_status=0,
                                   reserve_output=output))
        raise ValueError(f"Unexpected lab operation {command}")

    def setup(self, args, **kwargs):
        if self.fault == "lost ssh":
            raise ConnectionError("SSH disconnected")
        if self.fault == "cancel":
            self.state = "cancelled"

    def ssh(self, args, input, **kwargs):
        cmd = shlex.split(args[-1])
        with tarfile.open(fileobj=io.BytesIO(input)) as archive:
            files = archive.getnames()
        self.launches.append(dict(host=args[-2], job=cmd[6], line=cmd[8],
                                  script=cmd[4], files=files))
        if self.fault == cmd[8]:
            raise RuntimeError("line failed")

    @keyword
    def another_controller_holds_the_lock(self):
        stream = self.stack.enter_context(
            (self.root / "controller.lock").open("a"))
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @keyword
    def set_lab_state(self, state):
        self.state = state

    @keyword
    def inject_failure(self, fault=""):
        self.fault = fault

    @keyword
    def advance_to_next_week(self):
        self.cycle = "2026-12-21"

    @keyword
    def book_week(self):
        owner.main([str(self.root), "--book", "gh:example",
                    "--seconds", "518400"])
        return json.loads((self.root / "reservation.json").read_text())["job"]

    @keyword
    def recover_week(self):
        owner.main([str(self.root), "--adopt", self.job])

    @keyword
    def prepare_week(self):
        owner.main([str(self.root), "--prepare"])

    @keyword
    def launch_line(self, line):
        launch.main([self.cycle, line, "quay.io/ceph/ceph@sha256:" + "a" * 64,
                     "ghcr.io/canonical/ceph@sha256:" + "b" * 64,
                     "--ready", str(self.root / "ready"), "--start"])
        return self.launches[-1]

    @keyword
    def lab_requests(self):
        return self.requests

    @keyword
    def soak_launches(self):
        return self.launches
