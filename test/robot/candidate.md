# Candidate qualification

Run [the same Robot suite](candidate.robot) locally or select **Qualify Ceph
Beta for Candidate** on `main`. Select one release and supply the run ID and
attempt of the [Beta workflow](../../.github/workflows/promote_beta.yaml)
that published its current digest. The manual workflow has read access
only. It never changes tags. Each dispatch uses one runner. A later dispatch
cannot replace a pending run, even for the same release. Separate runs can
proceed in parallel when runners are available.

The resolver verifies the release's publish job, publication archive, linked
qualification and both client reports. If a GitHub Actions read times out
during the TLS handshake or reaches the command timeout, the resolver
retries the same request after one second and then two seconds. It stops
on an HTTP error or failed evidence check. No retry starts a cluster or
writes a tag.

Beta workflow retries can use earlier reports from the same run.
A rehearsal, the old Tentacle pilot and a run that skipped
publication cannot supply this proof. Use the original publication if the
latest run found no changes.

## Run on one disposable Ubuntu amd64 host

Allow about 6½ hours plus time for any upgrade. CI reserves up to nine hours
for setup, both soaks, the optional upgrade and cleanup. Use the
[Beta prerequisites](../../docs/publishing-and-promotion.md#run-the-two-tests-locally)
for **both** clients, including KVM, Minikube, libvirt, LXD, Rockcraft,
passwordless sudo and registry read access. Install Python 3.10 or newer,
uv, crane v0.21.5 and the GitHub CLI. Authenticate `gh` with Actions read
access to `canonical/ceph-containers`. Run as a normal user from the repo
root. Set `BETA_RUN` and `ATTEMPT` to the publication numbers. The live
runner rejects inherited `ROBOT_OPTIONS` to prevent accidental dry runs.

```sh
set -e
out=$(mktemp -d)
echo "$out"
python3 -B scripts/candidate.py tentacle "${BETA_RUN:?}" "${ATTEMPT:?}" "$out/inputs.json"
uv run --no-project --with-requirements test/robot/requirements-cephadm-smoke.txt \
  python -B test/robot/run_candidate.py "$out"
```

1. Rook runs on three Kubernetes VMs. Each VM pulls the verified Ceph digest
   and selected Rook operator image before cluster deployment begins.
   See `image-pull-*.log` for the download results. The control plane pulls a
   pinned BusyBox image from Amazon ECR Public and serves its clock on its
   private IP (UDP 123). The two workers use systemd-timesyncd every 16 seconds.
   Each needs two replies and an offset below 10 ms before deployment.
   See `clock-*.txt` for the initial readings. A monitor clock warning
   fails the soak and triggers a `ceph time-sync-status` diagnostic.
   The runner retains its own clock settings. It removes the VMs and checks
   that the domains and disk directory are gone before it starts Cephadm.
   The disposable Rook cluster disables PG autoscaling and starts the test
   with eight placement groups in the replicated pool.
2. Cephadm uses one cluster of three fresh LXD VMs. The first VM pulls the
   fixture registry from Amazon ECR Public. If the pull fails, it tries the
   same pinned manifest at `mirror.gcr.io`. The resolver checks
   `<line>-stable` and `<line>-stable-amd64` before either cluster starts.
   - With a distinct same-series Stable digest, deploy Stable, write a
     persistent object and roll the cluster to the pinned Beta digest.
     Verify the running daemons, health, cluster ID, original data and a
     fresh write before starting the soak. A failed upgrade stops the run.
   - If both tags are absent or Stable already matches Beta, deploy Beta
     directly and seed the object there. Only the upgrade is skipped.
     Lookup errors, conflicting tags, a newer Stable point release or a
     different series fail qualification.
3. Run the full three-hour Cephadm soak on the same cluster. The timer
   starts once the Beta client container is running. Each batch reuses that
   client. After an upgrade, checkpoints read the original Stable object and
   check for restarts against the daemon IDs recorded after the rollout.

## What the soak verifies

Every 30 seconds the pinned client starts 25 RADOS cycles, with one
second between starts. Each cycle creates a 64 KiB object, reads it,
overwrites it with new random bytes and reads it again. Both reads must
match exactly. The client removes the object and requires a missing-object
response. Any other error fails the test. Eight names rotate under a
unique prefix. Only one scratch object exists at a time.

During cycle 13 the client requests cluster status before it deletes the
object. The runner checks cluster identity, quorum, OSDs, placement groups
and health from this response. Every five minutes, including the start
and end, it checks the image digest, daemon restarts and crash reports.
Each checkpoint during the soak runs alongside the workload. It must
finish before the next checkpoint so a Cephadm refresh can span several
30-second batches without interrupting them.
The checkpoint reads the original object and the previous checkpoint's
object, removes the latter and verifies a fresh write. The original object
stays until teardown. Rook must place each checkpoint on three separate hosts.

A failed test or cleanup stops the run. Check `qualification.json` for the
inputs, phase results, cluster IDs, first and last sample times and counts.
The `rook/` and `cephadm/` directories each contain `report.html`, `log.html`,
`output.xml`, diagnostics and `samples.jsonl`. The clusters must have distinct
IDs. Each soak requires 9,000 cycles and 37 checkpoints. For a rolling
upgrade, the first row in `cephadm/samples.jsonl` is an extra `upgraded`
observation. It must precede all 37 checkpoints and share their cluster ID,
Stable source digest, Beta target digest and original object name. Sample
times must increase throughout the run. Each probe writes a fresh object.
Each soak sample records the cycles completed when the checkpoint started,
Ceph bytes used and each VM's cumulative CPU ticks and available memory.
Use changes between samples to inspect resource trends. Rook samples also list the
three OSDs in `acting`. CI uploads the directory as
`<line>-candidate-<run>-<attempt>`.

## Check without VMs

The dry run checks syntax and keywords. The [offline scenarios](../promotion/README.md)
exercise publication retries, rejected inputs, timing, data loss, simulated
upgrades and cleanup. Only a live run tests the clusters.

```sh
uvx --from robotframework==7.5.1 robot --dryrun --outputdir "$(mktemp -d)" test/robot/candidate.robot
test/promotion/run.sh --suite candidate --suite upgrade --suite workflows --outputdir "$(mktemp -d)"
```
