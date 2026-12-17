"""Durable, per-reservation results. No credentials or raw command output."""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import time
from uuid import UUID, uuid4

from candidate_io import CHECKPOINT, CYCLES, DURATION, WINDOW


SERVICE_CHECKS = {
    "Verify RBD Data", "Verify CephFS Data", "Verify S3 Data",
    "Verify NFS Data", "Verify iSCSI Access",
    "Verify Dashboard Access", "Verify Prometheus Health Metric",
    "Verify RBD Mirror", "Verify CephFS Mirror",
}
PHASE_CHECKS = {
    "upstream": {"Provision Upstream", "Configure Upstream Services",
                 "Seed And Inventory Upstream Services"},
    "migration": {"Roll All Daemons To The ROCK",
                  "Verify Migrated Cluster And Original Data"},
    "round": {"Verify Cluster Identity And Health",
              "Exercise Candidate RADOS Workload",
              "Verify Final Identity And Health"},
}


def complete_evidence(row):
    """Apply the same pass criteria on the runner and on board replay."""
    phase = row["phase"]
    expected = (row["upstream"].split("@")[1] if phase == "upstream"
                else row["digest"])
    if (not row.get("fsid") or not row.get("daemons")
            or row.get("service_drift")
            or row.get("running_digest") != expected
            or row["checks"].keys() != SERVICE_CHECKS | PHASE_CHECKS[phase]
            or set(row["checks"].values()) != {"PASS"}):
        return False
    if phase == "round":
        seconds = row.get("seconds")
        return (type(seconds) in (int, float) and math.isfinite(seconds)
                and seconds >= DURATION
                and row.get("samples") == 1 + DURATION // CHECKPOINT
                and row.get("cycles") == DURATION // WINDOW * CYCLES)
    return True


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SoakLog:
    def __init__(self, output, job, expires, line, upstream, rock):
        expiry = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        if not expiry.tzinfo:
            raise ValueError("Use the UTC expiry from Testflinger")
        remaining = expiry.timestamp() - time.time()
        if not DURATION + 3600 < remaining <= 7 * 86400:
            raise ValueError("Need time for a complete round within a week")
        self.expiry = expiry.timestamp()
        self.deadline = time.monotonic() + remaining
        self.path = Path(output) / "rounds.jsonl"
        self.path.touch(exist_ok=False)
        self.run = dict(job=str(UUID(job)), attempt=str(uuid4()),
                        expires=expires, line=line,
                        upstream=upstream, rock=rock,
                        digest=rock.split("@")[1])
        self.rounds = self.failures = 0
        self.active = None
        self.begin("upstream")

    def begin(self, phase):
        if self.active:
            raise RuntimeError("Previous result is unfinished")
        self.started = time.monotonic()
        self.started_at = time.time()
        self.active = dict(phase=phase, started=utc(), checks={})

    def finish(self, failed=False):
        result = dict(self.run, **self.active, ended=utc())
        if result["phase"] != "cleanup":
            failed = failed or not complete_evidence(result)
        result["status"] = "FAIL" if failed else "PASS"
        # Defer a graceful stop until teardown can see the completed write.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK,
                                      {signal.SIGINT, signal.SIGTERM})
        try:
            with self.path.open("a") as stream:
                print(json.dumps(result, sort_keys=True), file=stream)
                stream.flush()
                os.fsync(stream.fileno())
            self.active = None
            self.failures += int(failed)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        return result

    def remaining(self):
        return min(self.deadline - time.monotonic(), self.expiry - time.time())

    def next_round(self):
        # Leave an hour for service probes, final evidence and teardown.
        if self.remaining() < DURATION + 3600:
            return False
        self.rounds += 1
        self.begin("round")
        self.active["round"] = self.rounds
        return True
