# Tentacle publishing and promotion

## Publishing on `main`

Only the Tentacle edge publisher and beta promoter publish images from `main`.
The legacy version-tag release and PR-labeled hotfix publishers are retired
here. Existing stable refs still have their own workflows; backport or retire
them on those refs separately. This change does not enable registry cleanup.

The edge publisher runs the release validation suite before building. It
builds once, checks a timestamped revision by GHCR manifest digest, moves the
edge aliases and publishes a GitHub inventory prerelease. A revision tag alone
is not evidence of edge admission. If edge tags split during a write, rerun the
failed admission job while the same commit is still the tip of `main`. If only
receipt publication failed, rerun that job rather than rebuilding. Beta uses
that publisher's public receipt; it never builds or changes edge.

## Pilot: `linux/amd64` edge → beta

| Trigger | Qualification | Published aliases |
| --- | --- | --- |
| `17 */6 * * *` UTC or **Promote Tentacle amd64 edge to beta** → **Run workflow** on `main`, no inputs | [Multi-node Cephadm](../test/README.md) and [Rook](../.github/workflows/rook_image_smoke.yaml) both pass on the same `ghcr.io/canonical/ceph@sha256:…` | `tentacle-beta-amd64`, `tentacle-beta`, both pointing directly to that manifest |

Scheduled start times are approximate. Intermediate edge revisions may be
skipped. Manual runs sample the current edge; they cannot nominate an old
revision, alternate image, platform, or destination. There is no
upgrade or soak gate and no manual approval at beta. No Squid, candidate,
stable, bare release, `latest`, `dev-edge` or edge alias moves in this workflow.

### What a run verifies and records

Every scheduled or manual promotion starts with the [local registry regression
suite](../test/promotion/README.md) on a GitHub-hosted runner. A failed suite
blocks edge resolution, smoke and publishing. This checks the promotion code
against a loopback registry before either live suite starts.

1. Read both beta aliases, then sample both Tentacle edge aliases. The edge
   aliases must agree on a single manifest. Verify the public inventory
   prerelease, Git tag and successful `publish_edge.yaml` run on this repo's
   `main`. The timestamped revision must resolve to the same digest, and the
   image config must identify Linux, amd64 and the expected Tentacle version
   and Ceph label. A missing edge receipt (including a receipt still being
   published), unexpected identity, or registry error fails closed. The
   initial state with both beta aliases absent is allowed.
2. If both beta aliases already match the digest, resolution records
   `no-change` and skips both smokes and the writer. Otherwise the two read-only
   smoke jobs run in parallel on the resolved image. Cephadm checks its local
   mirror against the source digest before bootstrapping three nodes. Rook
   checks the live daemon and toolbox image IDs and verifies RADOS readback.
   The evidence job uploads `tentacle-beta-qualification-<run_id>-<attempt>`
   before checking the results. Its `qualification.json` contains the pinned
   subject, both job results and the run URL, including when a smoke failed
   or was skipped. Publication requires two explicit successes. A later tick
   can retry qualification.
3. The serialized writer rechecks the pinned revision and receipt and compares
   both beta aliases with the initial snapshot. A newer edge can coexist with
   an in-flight run: it is not substituted. A different beta published in the
   meantime makes the attempt stale. Resolution also refuses to move from a
   different digest with an equal or later receipt publication time to an
   older one. This time check is deliberately conservative; it is not a
   general-purpose admission sequence.
4. The writer logs the previous state and moves the platform alias first and
   the compatibility alias second. Each successful write is read back, and
   both digests are verified before reporting promotion. The Actions run
   summary identifies the revision, digest, source commit and edge evidence;
   the linked run has the qualification record and the
   `cephadm-feature-smoke-*` and `rook-image-smoke-*` diagnostics.
   These are subject to normal Actions retention; the beta
   aliases, not a separate beta ledger, record the currently admitted digest.

### A failed publication or unexpected drift

GHCR cannot move two tags atomically. If the platform alias moved but the
compatibility alias did not, new ticks fail closed on the split. Use **Re-run
failed jobs** on the original promotion run to resume from its pinned digest
and both successful smoke results. Do not re-run all jobs to repair a split.
The writer only resumes when the pair is `(tested digest, expected previous digest)` in
platform/compatibility order; if both already point to the tested digest it
verifies and exits without writes. If another writer changed either tag
unexpectedly, or the receipt/revision disappeared, investigate the run and
registry state before any operator repair. Do not delete a manifest to remove
an alias; other tags may refer to the same manifest.

Only the writer job has package write permission, and the workflow runs only
on `canonical/ceph-containers`'s `main`. Keep `main` protected and this workflow
the sole owner of the beta aliases. GHCR permissions are package-wide, not
per-tag; privileged humans and other package writers are outside the job lock.
The registry provides no compare-and-swap against those external writers.
Before landing the two-smoke gate on `main`, verify the manual rehearsal's
`qualification.json` shows both jobs succeeded against its admitted digest.
Once the gate lands, the six-hour schedule uses it. To start a production run
manually, dispatch `gh workflow run promote_tentacle_beta.yaml --repo canonical/ceph-containers --ref main`.
A production run resolves edge afresh and obtains its own results for a changed
digest. After the writer runs, compare `crane digest ghcr.io/canonical/ceph:tentacle-beta-amd64`
and `crane digest ghcr.io/canonical/ceph:tentacle-beta` with
`.subject.digest` in that production run's `qualification.json`.

## Manual Tentacle beta qualification rehearsal

From `main`, dispatch **Rehearse Tentacle beta qualification** with no inputs.
It uses the production resolver to verify the edge inventory receipt, source
run, revision and platform. It passes the resulting manifest reference to the
three-node Cephadm smoke and Rook smoke in parallel, including when beta already
matches edge. Both jobs have read-only repository access. The workflow uploads
Actions artifacts and has no registry writer.

```sh
repo=canonical/ceph-containers
gh workflow run qualify_tentacle_beta.yaml --repo "$repo" --ref main
```

Set `run_id` to the numeric ID in the returned run URL. Watch the jobs and
download the evidence for that attempt, including after a smoke failure.

```sh
gh run watch "$run_id" --repo "$repo" --exit-status
attempt=$(gh run view "$run_id" --repo "$repo" --json attempt --jq .attempt)
gh run download "$run_id" --repo "$repo" \
    --name "tentacle-beta-qualification-$run_id-$attempt" --dir "qualification-$run_id-$attempt"
jq '{subject,results,run}' "qualification-$run_id-$attempt/qualification.json"
```

`qualification.json` names the exact manifest, edge revision, source commit,
edge run and rehearsal attempt. All three results (`resolve`, `cephadm` and
`rook`) must be `success`. The run also contains the Cephadm diagnostics and
`rook-image-smoke-*` with the Rook result, kubelet image IDs and Ceph daemon
versions. Artifacts follow the repository's Actions retention settings. A new
dispatch samples edge again.

The Rook smoke uses v1.20.11 with the canary's Kubernetes v1.35.0 on an amd64
Jammy runner. The Rook 1.20 series supports Kubernetes v1.31–v1.37 and Tentacle
v20.2.1 or newer. Canonical qualifies its own rock with this version pairing.
[Upstream support matrix](https://rook.io/docs/rook/latest-release/Getting-Started/maintenance-and-support/#supported-versions)
and [Rook 1.20 Ceph version policy](https://rook.io/docs/rook/v1.20/Upgrade/ceph-upgrade/#supported-versions).

The smoke checks the single image manifest, OS, architecture and version label
before setup. On a disposable single-node cluster it checks the monitor,
manager, both OSDs and toolbox against the requested pull digest, checks the
reported Ceph version and OSD membership, and writes and reads back a RADOS
object through the toolbox.

## Later expansion (not enabled here)

Additional lines and architectures need their own admitted revisions and
qualification policy. A multi-platform beta alias should point to an index
only after all required platform manifests qualify. Candidate can add an
upgrade with persisted I/O from a recorded supported stable baseline; stable
can add soak, fault recovery and protected approval. None of these may infer
qualification from a PR canary's separate build or change `latest` without a
separate explicit release decision. Before expanding, add durable admission
ordering, evidence and withdrawal records, coordinated writer ownership, and
an audited rollback procedure.

See the [local Robot registry suite](../test/promotion/README.md) to validate the
pilot's tag semantics without writing to GHCR or running a cluster.
