"""Manage one weekly Testflinger reservation on a private controller."""
import argparse
from datetime import datetime, timedelta, timezone
import fcntl
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from subprocess import CalledProcessError, SubprocessError
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import UUID, uuid4

import stable_host


def reservation(job, spec, results):
    if (spec["job_id"] != job or spec["job_queue"] != "ceph-qa-1"
            or spec["provision_data"]["distro"] != "noble"
            or results["job_state"] != "reserve"
            or results["provision_status"] != 0):
        raise ValueError("Expected an active ceph-qa-1 Noble reservation")
    output = results["reserve_output"]
    host, = re.findall(r"^You can now connect to ubuntu@([\d.]+)\s*$",
                       output, re.M)
    expiry, = re.findall(r"^Reservation expires at:\s*\[([^]]+)\]",
                         output, re.M)
    if f"testflinger-cli cancel {job}" not in output:
        raise ValueError("Reservation belongs to a different job")
    stable_host.check_expiry(expiry)
    return "ubuntu@" + str(IPv4Address(host)), expiry


def testflinger(*args, request=None):
    cli = os.environ.get("TESTFLINGER_CLI", "testflinger-cli")
    env = os.environ.copy()
    with TemporaryDirectory() as tmp:
        if env.get("TESTFLINGER_SECRET_KEY"):
            # Keep the team session out of the user's SSO cache.
            env["XDG_CONFIG_HOME"] = tmp

        return subprocess.check_output(
            [cli, "--server", "https://testflinger.canonical.com", *args],
            input=request, env=env, text=True, timeout=90,
            stderr=subprocess.PIPE if request else None)


def lookup(claim, ready):
    job = claim["job"]
    try:
        spec = json.loads(testflinger("show", job))
        if claim["tag"] not in spec["tags"]:
            raise ValueError("Not the dedicated weekly ROCKs reservation")
        return reservation(job, spec, json.loads(testflinger("results", job)))
    except (ValueError, KeyError, TypeError, OSError, SubprocessError):
        # Revoke admission for new starts, without interrupting running units.
        ready.unlink(missing_ok=True)
        raise


def save(path, record):
    # A crash after the POST must never make a submitted week look unused.
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        json.dump(record, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def week():
    day = datetime.now(timezone.utc).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def reserve(path, account, seconds, existing):
    """Claim this UTC week before submitting. Never retry an uncertain POST."""
    cycle = week()
    claim = json.loads(path.read_text()) if path.exists() else None
    if claim and not claim["job"]:
        if not existing:
            raise ValueError(f"Unknown submission for {claim['tag']}. "
                             "Find its job and use --adopt.")
        spec = json.loads(testflinger("show", existing))
        if (spec["job_id"] != existing or claim["tag"] not in spec["tags"]
                or spec["job_queue"] != "ceph-qa-1"):
            raise ValueError("Job does not match the pending submission")
        claim["job"] = existing
        save(path, claim)
        return claim
    if existing:
        raise ValueError("Only recover an uncertain ROCKs submission")
    if claim:
        job = str(UUID(claim["job"]))
        if claim["week"] >= cycle or not account:
            return claim
        previous = json.loads(testflinger("results", job))
        if previous["job_state"] not in ("complete", "cancelled"):
            raise ValueError("Previous reservation is still outstanding")
        old = path.parent / "ready" / (claim["week"] + ".json")
        old.unlink(missing_ok=True)

    if not account:
        raise ValueError("No weekly reservation. Book a job first.")
    tag = f"ceph-rocks-stable-{cycle}-{uuid4().hex[:12]}"
    request = dict(job_queue="ceph-qa-1", tags=[tag],
                   provision_data=dict(distro="noble"),
                   reserve_data=dict(ssh_keys=[account], timeout=seconds))
    save(path, dict(week=cycle, tag=tag, job=None))
    try:
        response = testflinger("submit", "--quiet", "-",
                               request=json.dumps(request))
    except (FileNotFoundError, PermissionError):
        # The local executable never started.
        path.unlink()
        raise
    except CalledProcessError as exc:
        # This CLI preflight error precedes the POST. A timeout or a
        # generic nonzero exit could have occurred after acceptance.
        if (exc.stderr or "").startswith(
                "ERROR: No online agents available for queue ceph-qa-1."):
            path.unlink()
            raise ValueError("No online agents. Retry booking later.") from exc
        raise
    job = str(UUID(response.strip()))
    claim = dict(week=cycle, tag=tag, job=job)
    save(path, claim)
    return claim


def prepare(ready, claim):
    job = claim["job"]
    host, expiry = lookup(claim, ready)
    version = stable_host.robot_version()
    receipt = dict(week=claim["week"], job=job, host=host,
                   expiry=expiry, version=version)
    if ready.exists() and json.loads(ready.read_text()) != receipt:
        ready.unlink()
        raise ValueError("Reservation identity changed during preparation")
    command = shlex.join(["sudo", "-n", "python3", "-IB", "-", "prepare",
                          job, expiry, version])
    script = Path(stable_host.__file__).read_bytes()
    try:
        subprocess.run([*stable_host.SSH, host, command], input=script,
                       check=True, timeout=3600)
    except (OSError, SubprocessError):
        ready.unlink(missing_ok=True)
        raise
    if lookup(claim, ready) != (host, expiry):
        ready.unlink(missing_ok=True)
        raise ValueError("Reservation changed during preparation")
    save(ready, receipt)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path, help="Private state directory")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--book", metavar="ACCOUNT", help="gh:USER or lp:USER")
    mode.add_argument("--adopt", type=UUID, help="Recover a lost job ID")
    mode.add_argument("--inspect", action="store_true",
                      help="Show the recorded host and expiry privately")
    mode.add_argument("--prepare", action="store_true",
                      help="Prepare only the recorded reservation")
    parser.add_argument("--seconds", type=int, help="Requested lease duration")
    args = parser.parse_args(argv)
    if args.book:
        if (not re.fullmatch(r"(gh|lp):[A-Za-z0-9][A-Za-z0-9.-]*", args.book)
                or not args.seconds or not 15000 < args.seconds <= 604800):
            parser.error("Specify an SSH account and 15001–604800 seconds")
    elif args.seconds is not None:
        parser.error("--seconds requires --book")

    root = args.state
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        parser.error("Use a private controller state directory (0700)")
    with (root / "controller.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        claim = reserve(root / "reservation.json", args.book, args.seconds,
                        str(args.adopt) if args.adopt else None)
        print(claim["week"], flush=True)
        ready = root / "ready" / (claim["week"] + ".json")
        if args.inspect:
            print(claim["job"], *lookup(claim, ready))
        if args.prepare:
            ready.parent.mkdir(mode=0o700, exist_ok=True)
            prepare(ready, claim)


if __name__ == "__main__":
    main()
