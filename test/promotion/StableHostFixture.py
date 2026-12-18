"""Run the Stable host checks on a temporary filesystem with fake hardware."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from robot.api.deco import keyword, library

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "robot"))
import stable_host  # noqa: E402


GIB = 1024 ** 3


@library(auto_keywords=False)
class StableHostFixture:
    @keyword
    def a_reserved_host(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.job = str(uuid4())
        self.boot = str(uuid4())
        self.seconds = 604800
        self.install = Mock()
        self.host_capacity()
        return str(self.root / "ready.json")

    @keyword
    def remove_host_fixture(self):
        self.temp.cleanup()

    @keyword
    def host_capacity(self, threads=24, memory=64, disk=320, kvm=True):
        self.resources = (int(threads), int(memory) * GIB, kvm)
        # The LXD pool is bigger than its currently available space.
        space = dict(total=512 * GIB, used=(512 - int(disk)) * GIB)
        self.pool = Mock(return_value=json.dumps(dict(space=space)).encode())

    @keyword
    def remaining_lease_seconds(self, seconds):
        self.seconds = int(seconds)

    @keyword
    def the_first_install_fails(self):
        self.install.side_effect = [RuntimeError("install failed"), None]

    @keyword
    def run_host_step(self, action, change=""):
        job = str(uuid4()) if change == "job" else self.job
        boot = str(uuid4()) if change == "boot" else self.boot
        version = "7.5.2" if change == "version" else "7.5.1"
        seconds = self.seconds - 1 if change == "expiry" else self.seconds
        end = datetime.fromtimestamp(1000 + seconds, timezone.utc)
        with (
            patch.multiple(stable_host, ROOT=self.root,
                           boot_id=lambda: boot, verify_host=Mock(),
                           host_resources=lambda: self.resources,
                           subprocess=Mock(check_output=self.pool),
                           install=self.install),
            patch.object(stable_host.os, "geteuid", return_value=0),
            patch.object(stable_host, "time", Mock(time=lambda: 1000)),
        ):
            stable_host.main(action, job, end.isoformat(), version)

    @keyword
    def installation_count(self):
        return self.install.call_count
