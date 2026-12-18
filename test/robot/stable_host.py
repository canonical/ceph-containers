"""Prepare one disposable Noble host for up to three Stable soaks.

Run via sudo python3 -IB - over SSH. This script has no Testflinger or
registry credentials and never creates, extends or cancels a reservation.
"""
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from uuid import UUID


ROOT = Path("/var/lib/ceph-soak")
GIB = 1024 ** 3
SSH = ["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
       "-oForwardAgent=no", "-oClearAllForwardings=yes", "-oConnectTimeout=15",
       "-oServerAliveInterval=30", "-oServerAliveCountMax=3"]


def robot_version():
    path = Path(__file__).with_name("requirements-cephadm-smoke.txt")
    pin = path.read_text().strip()
    return re.fullmatch(r"robotframework==([0-9]+\.[0-9]+\.[0-9]+)", pin)[1]


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def verify_host():
    release = platform.freedesktop_os_release()
    if (release["ID"] != "ubuntu" or release["VERSION_ID"] != "24.04"
            or platform.machine() != "x86_64"):
        raise ValueError("Need an Ubuntu 24.04 amd64 host")


def host_resources():
    memory = next(line.split()[1] for line in
                  Path("/proc/meminfo").read_text().splitlines()
                  if line.startswith("MemAvailable:"))
    try:
        with open("/dev/kvm", "rb+", buffering=0) as kvm:
            # KVM_GET_API_VERSION is 12 on Linux.
            usable = fcntl.ioctl(kvm, 0xAE00) == 12
    except OSError:
        usable = False
    return len(os.sched_getaffinity(0)), int(memory) * 1024, usable


def pool_free():
    # The LXD pool may live on a different filesystem from the host root.
    space = json.loads(subprocess.check_output(
        ["lxc", "query", "local:/1.0/storage-pools/default/resources"],
        timeout=60))["space"]
    return space["total"] - space["used"]


def install(version):
    def run(*args):
        subprocess.run(args, check=True, timeout=900, stdout=sys.stderr,
                       env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))

    apt = ["apt-get", "-o", "Acquire::Retries=3", "-o",
           "DPkg::Lock::Timeout=120"]
    run(*apt, "update", "-qq", "--error-on=any")
    run(*apt, "install", "-y", "python3-venv", "iptables", "openssl",
        "rsync", "curl")
    run("snap", "install", "lxd", "--channel=5.21/stable")
    run("snap", "install", "rockcraft", "--classic")
    run("lxd", "waitready", "--timeout=60")
    if subprocess.check_output(["lxc", "remote", "get-default"],
                               timeout=60).strip() != b"local":
        raise ValueError("Need the local LXD server")
    # Never reinitialise a configured pool on a transient lookup error.
    pools = json.loads(subprocess.check_output(
        ["lxc", "query", "local:/1.0/storage-pools"], timeout=60))
    if pools == []:
        run("lxd", "init", "--auto", "--storage-backend=dir")
    venv = ROOT / "host-venv"
    run("python3", "-m", "venv", venv)
    run(venv / "bin/python", "-m", "pip", "install",
        "robotframework==" + version)


def check_expiry(expiry):
    end = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    # The service stops ten minutes before expiry and needs over four hours.
    if not end.tzinfo or not 15000 < end.timestamp() - time.time() <= 604800:
        raise ValueError("Need more than 4h10m and at most 7 days")


def main(action, job, expiry, version):
    if (action not in ("prepare", "check") or str(UUID(job)) != job
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)):
        raise ValueError("Expected prepare or check, UUID and Robot version")
    if os.geteuid() != 0:
        raise ValueError("Use sudo on the disposable host")
    check_expiry(expiry)
    verify_host()
    expected = dict(job=job, expiry=expiry, boot_id=boot_id(), version=version)
    marker = ROOT / "ready.json"
    if action == "prepare":
        ROOT.mkdir(mode=0o700, exist_ok=True)
    elif not ROOT.is_dir():
        raise ValueError("Host is not prepared")
    # Lock the directory itself so even a failed check creates no files.
    fd = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Need a private host preparation directory")
        fcntl.flock(fd, fcntl.LOCK_EX)
        check_expiry(expiry)
        if marker.exists():
            if json.loads(marker.read_text()) != expected:
                raise ValueError("Host preparation mismatch")
            return
        if action == "check":
            raise ValueError("Host is not prepared")

        # Check the full budget once, before any guest consumes it.
        threads, memory, kvm = host_resources()
        if threads < 24 or memory < 64 * GIB or not kvm:
            raise ValueError(
                "Need 24 CPU threads, 64 GiB available RAM and KVM. "
                f"Found {threads} threads, {memory // GIB} GiB, KVM={kvm}")
        install(version)
        free = pool_free()
        if free < 320 * GIB:
            raise ValueError("Need 320 GiB free on the default LXD pool. "
                             f"Found {free // GIB} GiB")
        check_expiry(expiry)
        with NamedTemporaryFile("w", dir=ROOT, delete=False) as tmp:
            json.dump(expected, tmp)
        os.replace(tmp.name, marker)
    finally:
        os.close(fd)


if __name__ == "__main__":
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin",
                      HOME="/root")
    main(*sys.argv[1:])
