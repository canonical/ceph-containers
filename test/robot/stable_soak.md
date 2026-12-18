# Multi-day Cephadm migration test

[The Robot suite](stable_soak.robot) uses one cluster per release.
It creates three LXD VMs and deploys upstream Ceph. Cephadm rolls
the services to the selected ROCK once. Every subsequent round must use
that cluster ID, daemon inventory and ROCK digest. The test never publishes
an image. It covers the Cephadm path through Candidate. Rook needs a separate
Kubernetes cluster.

## Weekly Stable review

The planned review window is **Monday at 10:47 IST** (05:17 UTC,
`17 5 * * 1`). CEPH-2184 will enable it once the multi-day checks,
approval and rollback process are ready. This suite runs on demand.
It does not schedule releases or write Stable tags.

For each release, link the verified Candidate publication to the exact
digest exercised throughout qualification. Retain the complete Cephadm
and Rook evidence, including failures, interruptions and cleanup. Recheck
the Candidate digest at review time. If it has changed, qualify the new
digest before considering it for Stable. A rehearsal using Beta cannot
qualify a release.

Before cutover, record the previous Stable digest, verify rollback, obtain
approval for the tested digest and retire competing writers. Leave `latest`
unchanged. Missing evidence or approval leaves Stable untouched.

### Stable tags at cutover

For each approved digest, create and verify a permanent tag of the form
`<ceph-version>-stable-<YYYYMMDD>` using the UTC promotion date. Record
the tag and digest in the publication receipt before moving `<line>-stable`
to that digest. For example, a Tentacle promotion on 21 December 2026
would keep `20.2.4-stable-20261221` even after `tentacle-stable` moves on.

Allow one promotion per release line per UTC date. A retry may reuse the
dated tag after verifying the same digest. Reject a different digest for
that line on the same date. Never overwrite a dated tag or prune a digest
that has reached Stable.

## Check the suite locally

From the repository root, install [the offline prerequisites](../promotion/README.md).
CI runs the same dry run and includes the simulated week in the promotion suite.

```sh
out=$(mktemp -d)
uvx --from robotframework==7.5.1 robot --dryrun \
  --outputdir "$out/dry" test/robot/stable_soak.robot
test/promotion/run.sh --suite soak --suite 'Stable Host' --suite 'Stable Lease' \
  --outputdir "$out/offline"
```

Open `report.html` or `log.html` in each output directory. The dry run
checks keyword bindings. The simulation uses a virtual clock and fake
services. Only a live run exercises Ceph and the guest kernels.

## One weekly reservation for up to three releases

Provision a dedicated Testflinger machine independently of qualification and
promotion. Only the provisioner can submit a job to `ceph-qa-1`. Each soak
starts one service on the same prepared machine. A failed line cannot
request a replacement or cancel a sibling. The lease expires automatically.
Promotion consumes evidence without connecting to the machine.

The handoff key is the **UTC Monday of the booking week**, such as
`2026-12-14`. Pass that same date to all launches and retries for the run,
including retries after midnight or a week boundary. The provisioner writes
`ready/<week>.json` only after preparation and a second live reservation
check. It contains the week, job UUID, SSH destination, expiry and Robot
version. Each launcher reads that exact file. A missing or expired record
stops the launch. The host verifies its job, boot ID, expiry and Robot
version again before starting the service.

### Controller and access

Use a trusted Linux controller with Python 3.10+, `testflinger-cli`, tar and
SSH. Use a dedicated, persistent private state directory. All controller
invocations must share that directory on storage with working `flock`,
atomic rename and fsync. A fresh runner workspace loses the weekly claim.
Mount only the `ready` directory read-only for the launchers. Keep job IDs,
addresses, private keys, raw output and reports off public Actions logs,
artifacts and caches. Use an independently verified SSH host key.

Run only reviewed code at a pinned revision on the controller. Keep
Testflinger credentials (`TESTFLINGER_CLIENT_ID`, `TESTFLINGER_SECRET_KEY`)
with the provisioner. Set `TESTFLINGER_CLI` if needed. Launchers need SSH
access but no Testflinger or registry write credentials. Restrict any
lab-connected runners to trusted workflows. Never run pull request code
on them. Repository CI runs the offline tests only.

### Book and prepare

The following commands run on the private controller. Only `--book` submits
a real reservation. Supply the dedicated SSH account and the approved lease
length in seconds. Plan for provisioning, the full soak, final collection
and teardown before review. The launcher requires more than four hours and
ten minutes left to start and accepts at most seven days.

```sh
STATE="$HOME/.local/state/ceph-rocks-stable"
OWNER=test/robot/provision_stable.py
WEEK=$(python3 "$OWNER" "$STATE" --book "${SSH_ACCOUNT:?gh:account or lp:account}" \
  --seconds "${LEASE_SECONDS:?}") || exit 1
python3 "$OWNER" "$STATE" --inspect
```

The controller records the unique request tag before submission, then
persists the job UUID. Repeating the booking in that UTC week returns the
same week. A new week's request waits for the old job to be complete or
cancelled. Retry a confirmed preflight failure such as no online agents.
If the submission result is uncertain, find the original job by
the tag in `reservation.json` and recover it with
`python3 "$OWNER" "$STATE" --adopt "$JOB"`. A different tag is rejected.
Keep the claim even if provisioning fails. Investigate the existing job
before any manual recovery.

While the job is queued or provisioning, retry `--inspect` on the recorded
job. Once active, it prints the job UUID, SSH destination and expiry.
Verify the host key through the lab and install it in the controller and
launcher known-hosts files. Run preparation immediately before admitting
a batch of launches. Repeat it after an interruption or a delay. The
controller withdraws the handoff if the live check detects cancellation
or fails. There is no continuous cancellation monitor. If SSH disconnects,
retry preparation against the same reservation.

```sh
python3 "$OWNER" "$STATE" --prepare
READY="$STATE/ready"
```

The Ubuntu 24.04 amd64 host needs passwordless sudo, KVM, 24 CPU threads,
64 GiB available RAM and 320 GiB free on the actual LXD default pool.
These thresholds include headroom for **three concurrent Cephadm clusters**.
Nine VMs use 18 vCPUs and 54 GiB of guest RAM. Each has a 20 GiB root disk
and one 8 GiB LXD block volume for its OSD, up to 252 GiB in total. This
budget does not include additional Kubernetes clusters.

Preparation installs host dependencies, LXD, Rockcraft and the pinned
Robot environment under a host lock. It initializes a directory pool
only on a fresh LXD server. The host needs access to the Ubuntu archives,
snap store, PyPI, LXD images and public registries. Once ready, a retry
checks the existing marker without repeating installation or demanding
the original free capacity while guests are running. Each release gets
its own systemd unit, bridge, VMs, OSD volumes and reports. The fixture
checks each guest disk before use and removes only its own resources.

Tentacle 20.2.4 needs the same Cephadm Python library as the ROCK.
The disposable guests use the recipe's signed Launchpad PPA and need
access to `keyserver.ubuntu.com` and `ppa.launchpadcontent.net`. The
manager sends a script that calls `OSD.rotate_osd_lv_keyring`. Ubuntu's
20.2.0 library lacks that method. Before migration, the suite checks
the script checksum against the ROCK and imports the method on each VM.
The package changes the guest Ceph account's UID to match each image.
During the rolling upgrade both UIDs are in use. The fixture points
the guest account's home at `/nonexistent` without moving any files.
This prevents `usermod` from changing ownership across the entire
`/var/lib/ceph` tree when only one service changes image.

For the 20.2.4 to 20.2.4 test, the monitors must initially allow only
`aes256k`. [Cephadm adds legacy AES during the upgrade](https://github.com/ceph/ceph/blob/v20.2.4/src/pybind/mgr/cephadm/upgrade.py#L1014-L1019).
After all services reach the ROCK, the fixture restores the initial
policy only if the two policy warnings are the only checks and no
warning is muted. It verifies the monitor map and requires clean health.
Any legacy client, daemon or ticket warning stops the test.

### Launch one to three independent soaks

For each eligible release, set `LINE` to `tentacle`, `squid` or `quincy`.
Use the same `WEEK` and private read-only `READY` directory for each.
Supply the two full linux/amd64 manifest digests. The upstream version
must be in the same major and minor series and no newer than the ROCK.
The fixture verifies image identity and version. Qualification must
verify Candidate publication history separately.

```sh
UPSTREAM="quay.io/ceph/ceph@${SOURCE_DIGEST:?}"
ROCK="ghcr.io/canonical/ceph@${ROCK_DIGEST:?}"
python3 test/robot/start_stable.py "${WEEK:?}" "${LINE:?}" "$UPSTREAM" "$ROCK" \
  --ready "${READY:?}"
```

The default command checks the private record locally. Add `--start` to
launch. The private collector can read the same record for SSH and logs.

```sh
python3 test/robot/start_stable.py "$WEEK" "$LINE" "$UPSTREAM" "$ROCK" \
  --ready "$READY" --start
JOB=$(jq -er .job "$READY/$WEEK.json")
HOST=$(jq -er .host "$READY/$WEEK.json")
ssh "$HOST" "sudo journalctl -fu ceph-soak-$JOB-$LINE"
```

The systemd unit runs independently of SSH. A second launch cannot replace
an active run or its results. A setup failure before Robot starts can be
retried. To run the same suite directly on a prepared disposable host, set
`EXPIRES` to the Testflinger ISO timestamp and use a new report directory.

```sh
venv=$(mktemp -d)
python3 -m venv "$venv"
"$venv/bin/pip" install -r test/robot/requirements-cephadm-smoke.txt
out=$(mktemp -d)
sudo env -u ROBOT_OPTIONS PATH=/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin \
  "$venv/bin/python" -Bu -m robot --outputdir "$out" \
  -v "JOB:$JOB" -v "EXPIRES:${EXPIRES:?}" -v "LINE:$LINE" \
  -v "UPSTREAM:$UPSTREAM" -v "ROCK:$ROCK" test/robot/stable_soak.robot
```

## What passes

- The three upstream hosts must agree on the source digest and pass the
  workload checks. On Quincy the gateway VM can need the Jammy HWE kernel
  for iSCSI. If the VM lacks either target driver, the fixture
  installs `linux-image-virtual-hwe-22.04` and restarts that VM. It checks
  both `target_core_user` and `iscsi_target_mod` before deployment.
- Quincy uses the LXD bridge subnet as the Ceph public network. The fixture
  checks that the subnet includes all three guests before bootstrap.
  [Quincy checks only the first network](https://github.com/ceph/ceph/blob/v17.2.9/src/common/pick_address.cc#L634-L652).
  If Cephadm puts the gateway's single-host route first, every OSD fails
  the reachability check.
- Both Quincy images use the Noble host's curl 8.5 for S3. Jammy curl 7.81
  omits the payload hash from the signed headers. The patched gateway
  [requires a signature for each Amazon header](https://github.com/ceph/ceph/commit/683fad73231b786516286a26f88fc4ac27163fc4).
  The host must reach the gateway on the VM bridge over HTTPS on port
  8443. The client verifies the gateway certificate, copies the original
  bytes from the seed VM and returns downloaded files there for comparison.
- The upgrade must preserve the FSID, service placements and baseline data.
  If the Ceph account changes, a temporary monitor start hook transfers
  ownership of its stopped database and private monitor metadata to the
  ROCK account. It checks that the new account can read `rocksdb` from
  `kv_backend`. Quincy can otherwise [replace an unreadable marker with
  `leveldb`](https://github.com/ceph/ceph/blob/v17.2.8/src/mon/MonitorDBStore.h#L625-L635).
  This applies only to the selected cluster and target digest. All daemons
  must run the ROCK.
- Each round checks quorum, placement, replica count, manager availability,
  health, crashes and persistent data. After the three-hour workload, Robot
  checks cluster identity and health again before it tests the services.
  This includes the last round before teardown. It verifies original and fresh
  bytes through RBD, CephFS, S3 and NFS, checks dashboard login and
  Prometheus metrics, and tests both mirror daemons and the iSCSI API.
  No remote mirror peer or iSCSI initiator is required.
- The [Candidate workload](candidate.md) runs 9,000 create, read, overwrite,
  read and delete cycles in three hours. Each 30-second batch uses the
  pinned local image with the seed VM's read-only Ceph configuration.
  This avoids repeated cluster discovery on older Cephadm versions.
  Each batch checks health during I/O. All 37 checkpoints must match
  the cluster and digest.
- Setup or migration failure stops the test. A failed round stays failed
  even if later rounds pass. A failed identity check prevents workload
  writes. The fixture needs four hours left to begin another round and
  reserves at least 30 minutes before starting three hours of I/O.
  The unit has a hard cutoff ten minutes before expiry.

## Collect artifacts before the lease ends

This reservation runs Robot outside the Testflinger test phase. Its files
stay under `/var/lib/ceph-soak/$JOB-$LINE` until the runner is reclaimed. Use
`rsync` on both machines. Start the collector on a controller that has SSH
access to the runner. Keep it running independently of the board reporter.

```sh
results="$HOME/.local/state/ceph-soak/reports"
scripts/collect-soak "$JOB" "$HOST" "$results" --line "$LINE" --follow
```

The collector copies the image metadata, command log, unit journal, health
samples, per-round records and available Robot output every five minutes.
It uses the systemd invocation ID to keep journal entries from different
attempts separate. If the runner rotates its journal, the collector keeps
the earlier copy in `runner.*.log` and the latest in `runner.log`. These
files can overlap. Archive the old result directory before a new attempt.
It skips source, virtual environments and subdirectories. It retries a
connection failure. A sleeping or disconnected controller cannot pull new
results. Restart the command with the same directory to catch up. Omit
`--follow` for a single transfer. A short-lived GitHub runner can use
this single transfer and archive the release directory. Keep the reports
private. Omit `--line` only for a legacy run stored under `$JOB` alone.

After the unit stops, the collector takes a final copy including diagnostics
and any HTML reports, then writes checksums. Verify the local copy with

```sh
(cd "$results/$JOB-$LINE" && sha256sum -c SHA256SUMS)
```

Review `rounds.jsonl`, `round-*.jsonl`, `output.xml`, `report.html` and
`log.html`. Require at least one complete round, successful teardown and
`overall=PASS`. A missing final record means the run is incomplete.

The soak unit refuses manual stops and restarts. This prevents Ubuntu's
`needrestart` from interrupting the run during package updates. The lease
timeout still applies. A second start cannot overwrite an existing
`output.xml` or `rounds.jsonl`.

If the lab needs the host early, interrupt Robot once with
`sudo systemctl kill --kill-who=main --signal=SIGINT ceph-soak-$JOB-$LINE`
on the runner. Allow cleanup and the final transfer to finish before
returning the machine. An interrupted run cannot pass.

## Sync one GitHub Project per release

Run one reporter per release on a trusted controller. Each reporter
uses the same three project IDs. The `--line` input selects the ledger
and project. The reporter rejects duplicate IDs and stops before writing
if it finds another release's soak cards. Check the mapping before the
first run on empty projects.

Use a GitHub CLI login with write access to all three projects. Each
project needs a board view grouped by the single-select `Status` field.
Use `--passed` and `--failed` to override the defaults `Pass` and `Fail`.
Set `OWNER` and the three project numbers from the project URLs. A GitHub
runner can supply the three node IDs directly as repository variables.

```sh
project_id() { gh project view "$1" --owner "${OWNER:?}" --format json --jq .id; }
TENTACLE_PROJECT=$(project_id "${TENTACLE_NUMBER:?}")
SQUID_PROJECT=$(project_id "${SQUID_NUMBER:?}")
QUINCY_PROJECT=$(project_id "${QUINCY_NUMBER:?}")
results="$HOME/.local/state/ceph-soak/boards"
mkdir -p "$results"
python3 scripts/soak_board.py --line "${LINE:?}" --job "${JOB:?}" \
  --tentacle-project "${TENTACLE_PROJECT:?}" --squid-project "${SQUID_PROJECT:?}" \
  --quincy-project "${QUINCY_PROJECT:?}" --host "${HOST:?}" --follow \
  "$results/$JOB-$LINE.jsonl"
```

The reporter keeps a local copy of the append-only ledger. It creates a
draft card for deployment, migration, each round and the overall verdict.
Each card includes the release, attempt ID, full digests, job, times, checks
and result. Keep each attempt's ledger separate. A fresh attempt on the
same reservation preserves the cards for earlier failures.
The overall card also gives the cleanup result. If migration stalls, the
fixture records the failed step and lists services that differ from the
expected placement or image when Cephadm can still provide its inventory.
Restart with the same path after a disconnect. Omit `--host` and `--follow`
to replay a saved ledger. A retry repairs an incomplete status update.
The reporter stops if a saved verdict conflicts with an existing card.
