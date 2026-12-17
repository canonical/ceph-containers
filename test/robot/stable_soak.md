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
test/promotion/run.sh --suite soak --outputdir "$out/offline"
```

Open `report.html` or `log.html` in each output directory. The dry run
checks keyword bindings. The simulation uses a virtual clock and fake
services. Only a live run exercises Ceph and the guest kernels.

## Use the reservation

Use an active Ubuntu 24.04 job on `ceph-qa-1` with up to seven days left.
The controller needs Python 3.10+, `testflinger-cli`, tar, SSH, and a verified
host key. Set `TESTFLINGER_CLIENT_ID` and `TESTFLINGER_SECRET_KEY` in its
environment. Set `TESTFLINGER_CLI` if the executable is outside `PATH`.
The controller keeps these credentials off the runner.

For one release, use a disposable amd64 host with passwordless sudo,
KVM, 8 CPUs and 24 GiB RAM. The host needs access to the Ubuntu archives, snap store,
PyPI, LXD images and public registries. The launcher initializes one
LXD `default` pool on a fresh host. A single host disk is sufficient.

Each of the three VMs gets 2 vCPUs, 6 GiB RAM, a 20 GiB root disk and
one separate 8 GiB LXD block volume for its OSD. The shared host check
requires 50 GiB free. The default directory pool uses sparse volumes.
Allow 84 GiB plus images and reports if the pool reserves the full sizes.
The fixture checks all three guest disk serials, sizes and usage before
it gives Cephadm the individual device paths. It never passes through a
physical disk. Teardown removes the VMs and their three volumes.

To share a large reservation, run the launch command once for each release.
Use the same `JOB`, and change `LINE` and both digests. Host setup runs
once at a time. Each release has a separate systemd unit, bridge, set
of guests and result directory. Check aggregate capacity first. Three
releases use 18 virtual CPUs, 54 GiB of guest RAM and up to 252 GiB of
guest disks in addition to the host, images and logs.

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

Set `JOB` to the reservation UUID. Set `LINE` to `tentacle`, `squid` or
`quincy`. Set `SOURCE_DIGEST` and `ROCK_DIGEST` to the two full
`sha256:…` **linux/amd64 manifest** digests. Supply a reviewed ROCK
for this release. The fixture verifies the image identity and version.
It does not establish Candidate publication history. The upstream version
must be in the same major and minor series and no newer than the ROCK.

```sh
UPSTREAM="quay.io/ceph/ceph@${SOURCE_DIGEST:?}"
ROCK="ghcr.io/canonical/ceph@${ROCK_DIGEST:?}"
python3 test/robot/start_stable.py "${JOB:?}" "${LINE:?}" "$UPSTREAM" "$ROCK"
```

The read-only check prints the SSH destination and UTC expiry from the
Testflinger receipt. Set `HOST` to the printed `ubuntu@…` destination.
Verify the SSH fingerprint through the lab before starting.

```sh
python3 test/robot/start_stable.py "$JOB" "$LINE" "$UPSTREAM" "$ROCK" --start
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
