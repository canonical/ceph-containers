"""Start the soak on an existing Testflinger reservation."""
import argparse
from datetime import datetime
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import UUID


ROOT = Path(__file__).resolve().parents[2]
FILES = [
    "test/robot/" + name for name in
    ("StableSoak.py", "stable_soak.robot", "soak_log.py", "CandidateSoak.py",
     "CandidateUpgrade.py", "CephadmSteps.py", "cephadm_fixture.py",
     "soak_evidence.py", "candidate_io.py", "requirements-cephadm-smoke.txt",
     "setup-beta-runner")
] + ["test/scripts/rook_smoke.py", "scripts/ceph_release.py",
     "scripts/edge_publisher.py", "scripts/quincy_inventory.py"]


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
    end = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    if not end.tzinfo or not 14400 < end.timestamp() - time.time() <= 604800:
        raise ValueError("Need more than four hours and at most seven days")
    return "ubuntu@" + str(IPv4Address(host)), expiry


def lookup(job):
    cli = os.environ.get("TESTFLINGER_CLI", "testflinger-cli")
    env = os.environ.copy()
    with TemporaryDirectory() as tmp:
        if env.get("TESTFLINGER_SECRET_KEY"):
            # Keep the team session out of the user's SSO cache.
            env["XDG_CONFIG_HOME"] = tmp

        def read(command):
            return json.loads(subprocess.check_output(
                [cli, command, job], env=env, timeout=60))

        return reservation(job, read("show"), read("results"))


# The only privileged processes run inside the booked machine. Dropping
# the SSH connection has no effect on the systemd unit or the evidence.
START = """
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
umask 077
job=$1
expiry=$2
dir=/var/lib/ceph-soak/$job-$3
install -d -m 700 /var/lib/ceph-soak
exec 9>"$dir.lock"
flock -n 9
unit=ceph-soak-$job-$3
test ! -e "$dir/output.xml" && test ! -e "$dir/rounds.jsonl" || exit 1
test "$(systemctl show "$unit.service" -p LoadState --value)" = not-found
mkdir -p "$dir"
cd "$dir"
src=$(mktemp -d "$dir/src.XXXXXXXX")
tar -xf - -C "$src"
cd "$src"
# Serialize changes to the host. The three Robot services run independently.
(
    flock -w 900 8
    apt-get update -qq
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y python3-venv iptables openssl rsync curl
    bash test/robot/setup-beta-runner cephadm
) 8>/var/lib/ceph-soak/setup.lock
python3 -m venv "$dir/venv"
"$dir/venv/bin/pip" install -r test/robot/requirements-cephadm-smoke.txt
runtime=$(( $(date -d "$expiry" +%s) - $(date +%s) - 600 ))
test "$runtime" -gt 14400
# Keep needrestart from interrupting Robot. Check both files on every start.
systemd-run --unit="$unit" --working-directory="$PWD" \\
    --property=RuntimeMaxSec="$runtime" --property=UMask=0077 \\
    --property=RefuseManualStop=yes \\
    --property="ConditionPathExists=!$dir/output.xml" \\
    --property="ConditionPathExists=!$dir/rounds.jsonl" \\
    --setenv=PATH="$PATH" --setenv=HOME=/root \\
    "$dir/venv/bin/python" -Bu -m robot --outputdir "$dir" \\
    -v "JOB:$job" -v "EXPIRES:$expiry" -v "LINE:$3" -v "UPSTREAM:$4" \\
    -v "ROCK:$5" test/robot/stable_soak.robot
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=UUID)
    parser.add_argument("line", choices=("tentacle", "squid", "quincy"))
    parser.add_argument("upstream")
    parser.add_argument("rock")
    parser.add_argument("--start", action="store_true",
                        help="Install tools and run on the reserved host")
    args = parser.parse_args()
    job = str(args.job)
    for image, repo in [(args.upstream, "quay.io/ceph/ceph"),
                        (args.rock, "ghcr.io/canonical/ceph")]:
        if not re.fullmatch(re.escape(repo) + r"@sha256:[a-f0-9]{64}", image):
            parser.error(f"Pin {repo} by platform digest")
    host, expiry = lookup(job)
    print(f"{job} on {host}, expires {expiry}", flush=True)
    if args.start:
        command = shlex.join([
            "sudo", "-n", "bash", "-c", START, "soak", job, expiry,
            args.line, args.upstream, args.rock])
        archive = subprocess.check_output(
            ["tar", "-cf", "-", *FILES], cwd=ROOT)
        subprocess.run(
            ["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
             "-oForwardAgent=no", host, command], input=archive, check=True)


if __name__ == "__main__":
    main()
