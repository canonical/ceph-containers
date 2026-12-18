"""Start one isolated soak on an already prepared Testflinger host."""
import argparse
from datetime import date
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import shlex
import subprocess
from uuid import UUID

from stable_host import SSH, check_expiry, robot_version


ROOT = Path(__file__).resolve().parents[2]
FILES = [
    "test/robot/" + name for name in
    ("StableSoak.py", "stable_soak.robot", "soak_log.py", "CandidateSoak.py",
     "CandidateUpgrade.py", "CephadmSteps.py", "cephadm_fixture.py",
     "soak_evidence.py", "candidate_io.py", "stable_host.py")
] + ["test/scripts/rook_smoke.py", "scripts/ceph_release.py",
     "scripts/edge_publisher.py", "scripts/quincy_inventory.py"]


def prepared(week, directory):
    path = directory / (week + ".json")
    receipt = json.loads(path.read_text())
    if receipt["week"] != week or receipt["version"] != robot_version():
        raise ValueError("Wrong reservation week or Robot version")
    check_expiry(receipt["expiry"])
    address = IPv4Address(receipt["host"].removeprefix("ubuntu@"))
    if f"ubuntu@{address}" != receipt["host"]:
        raise ValueError("Invalid reservation host")
    return str(UUID(receipt["job"])), receipt["host"], receipt["expiry"]


# The only privileged processes run inside the booked machine. Dropping
# the SSH connection has no effect on the systemd unit or the evidence.
START = """
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
umask 077
job=$1
expiry=$2
dir=/var/lib/ceph-soak/$job-$3
test -f /var/lib/ceph-soak/ready.json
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
python3 -IB test/robot/stable_host.py check "$job" "$expiry" "$6"
runtime=$(( $(date -d "$expiry" +%s) - $(date +%s) - 600 ))
test "$runtime" -gt 14400
# Keep needrestart from interrupting Robot. Check both files on every start.
systemd-run --unit="$unit" --working-directory="$PWD" \\
    --property=RuntimeMaxSec="$runtime" --property=UMask=0077 \\
    --property=RefuseManualStop=yes \\
    --property="ConditionPathExists=!$dir/output.xml" \\
    --property="ConditionPathExists=!$dir/rounds.jsonl" \\
    --setenv=PATH="$PATH" --setenv=HOME=/root \\
    /var/lib/ceph-soak/host-venv/bin/python -Bu -m robot --outputdir "$dir" \\
    -v "JOB:$job" -v "EXPIRES:$expiry" -v "LINE:$3" -v "UPSTREAM:$4" \\
    -v "ROCK:$5" test/robot/stable_soak.robot
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("week", type=date.fromisoformat,
                        help="UTC Monday of the original reservation week")
    parser.add_argument("line", choices=("tentacle", "squid", "quincy"))
    parser.add_argument("upstream")
    parser.add_argument("rock")
    parser.add_argument("--ready", type=Path, required=True,
                        help="Private handoff from the weekly provisioner")
    parser.add_argument("--start", action="store_true",
                        help="Start a service on the prepared host")
    args = parser.parse_args(argv)
    if args.week.weekday() != 0:
        parser.error("Expected a UTC Monday")
    for image, repo in [(args.upstream, "quay.io/ceph/ceph"),
                        (args.rock, "ghcr.io/canonical/ceph")]:
        if not re.fullmatch(re.escape(repo) + r"@sha256:[a-f0-9]{64}", image):
            parser.error(f"Pin {repo} by platform digest")
    job, host, expiry = prepared(args.week.isoformat(), args.ready)
    print(f"{args.line} reservation expires {expiry}", flush=True)
    if args.start:
        command = shlex.join([
            "sudo", "-n", "bash", "-c", START, "soak", job, expiry,
            args.line, args.upstream, args.rock, robot_version()])
        archive = subprocess.check_output(
            ["tar", "-cf", "-", *FILES], cwd=ROOT)
        subprocess.run([*SSH, host, command], input=archive, check=True,
                       timeout=120)


if __name__ == "__main__":
    main()
