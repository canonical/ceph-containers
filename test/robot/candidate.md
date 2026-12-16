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

Allow about 6½ hours before any upgrade. CI reserves up to nine hours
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
2. Cephadm runs on three fresh LXD VMs. The first VM pulls the fixture
   registry from Amazon ECR Public. If the pull fails, it tries the same
   pinned manifest at `mirror.gcr.io`. Both tests use the same Beta digest.
   Cephadm starts one client container from that image before the soak
   and reuses it for each batch. Each cluster runs the same three-hour
   workload once healthy.
3. If available, start a new Cephadm cluster on same-series Stable, write
   data, upgrade to Beta and check old and new data. Check `<line>-stable`
   and `<line>-stable-amd64`. Skip only when both are absent or Stable
   already matches Beta. Lookup errors, conflicting tags, a newer Stable
   point release or a different series fail qualification.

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
Each phase needs a distinct cluster ID. Sample times must increase across
all phases. Each phase must use a new object for each sample.
A pass requires 9,000 completed cycles and 37 valid checkpoints per soak,
plus one readback on the upgraded cluster when applicable. Each phase
has `report.html`, `log.html`,
`output.xml` and diagnostics. Successful probes append to `samples.jsonl`.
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
