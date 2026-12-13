# Ceph publishing and promotion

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
| `17 */6 * * *` UTC; or **Promote Tentacle amd64 edge to beta** → **Run workflow** on `main`, no inputs | The [multi-node Cephadm feature smoke](../test/README.md) against `ghcr.io/canonical/ceph@sha256:…` | `tentacle-beta-amd64`, `tentacle-beta`, both pointing directly to that manifest |

Scheduled start times are approximate. Intermediate edge revisions may be
skipped. Manual runs sample the current edge; they cannot nominate an old
revision, alternate image, platform, or destination. There is no Rook,
upgrade or soak gate and no manual approval at beta. No Squid, candidate,
stable, bare release, `latest`, `dev-edge` or edge alias moves in this workflow.

### What a run verifies and records

Every scheduled or manual promotion starts with the [local registry regression
suite](../test/promotion/README.md) on a GitHub-hosted runner. A failed suite
blocks edge resolution, smoke and publishing. This checks the promotion code
without production credentials or a Ceph cluster; it does not replace the live
Cephadm gate.

1. Read both beta aliases, then sample both Tentacle edge aliases. The edge
   aliases must agree on a single manifest. Verify the public inventory
   prerelease, Git tag and successful `publish_edge.yaml` run on this repo's
   `main`. The timestamped revision must resolve to the same digest, and the
   image config must identify Linux, amd64 and the expected Tentacle version
   and Ceph label. A missing edge receipt (including a receipt still being
   published), unexpected identity, or registry error fails closed. The
   initial state with both beta aliases absent is allowed.
2. If both beta aliases already match the digest, record `no-change` without
   provisioning VMs or requesting write access. Otherwise call the reusable
   smoke with that digest and no package credentials. The smoke fixture
   verifies that its local mirror has the same digest before bootstrapping.
   A failed or cancelled smoke never reaches the writer. A later tick can retry a failed digest;
   there is no failed-attempt cache in this pilot.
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
   the linked run has smoke job results and its `cephadm-feature-smoke-*`
   diagnostics. These are subject to normal Actions retention; the beta
   aliases, not a separate beta ledger, record the currently admitted digest.

### A failed publication or unexpected drift

GHCR cannot move two tags atomically. If the platform alias moved but the
compatibility alias did not, new ticks fail closed on the split. Use **Re-run
failed jobs** on the original promotion run to resume from its pinned digest
and successful smoke. Do not re-run all jobs to repair a split. The writer
only resumes when the pair is `(tested digest, expected previous digest)` in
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
Before enabling the pilot on `main`, confirm the expected existing tag state
and the repository's GHCR Actions access. After the first authorized run,
compare both public beta digests with the recorded smoke subject.

## Read-only Beta qualification on `main`

Select one line in **Rehearse Ceph Beta qualification**. The release policy
in [ceph_release.py](../scripts/ceph_release.py) selects the expected producer,
registry aliases, version and client pair. All test code runs from `main`.
The release branch supplies the Edge image and inventory receipt.

| Line | Edge publisher | Ceph version | Cephadm guest | Rook | Kubernetes |
| --- | --- | --- | --- | --- | --- |
| tentacle | `main` | 20.2.1+ in 20.2 | Ubuntu 26.04 | v1.20.11 | v1.35.0 |
| squid | `stable/squid` | 19.2.3 | Ubuntu 24.04 | v1.19.11 | v1.35.0 |
| quincy | `stable/quincy` | 17.2.x | Ubuntu 22.04 | v1.12.8 | v1.35.0 |

Quincy uses an experimental test cluster outside the
[Rook support matrix](https://rook.io/docs/rook/latest-release/Getting-Started/maintenance-and-support/).
Rook 1.12 lists Kubernetes through 1.28. The disposable test uses 1.35
to exercise the same built-in collector admission policy on all three
lines. A pass shows compatibility with this fixture only. It does not
establish upstream support for a production deployment.

The Quincy publisher uses a single Edge alias and an
attempt-specific receipt. For a partial rerun, the receipt still identifies
the attempt that created the draft. The resolver checks the build, admission
and publication jobs across attempts of the same run. The build artifact ID,
digest, package version and release assets must match. A later authenticated
receipt for the same digest may supply a missing or expired inventory. The
earliest admission time still determines ordering. A previous Quincy Beta
requires authenticated job history even if its inventory has expired.

Tentacle and Squid receipts identify a workflow run. The resolver matches
the release time to exactly one successful publication step in that run.
A later retry that skips publication cannot hide the original success.

The Jammy iSCSI guest installs the generic
HWE kernel and restarts if its KVM kernel lacks `target_core_user`.

The resolver verifies the Edge receipt, source run, revision and platform. It passes the resulting manifest reference to the
three-node Cephadm smoke and Rook smoke in parallel, including when beta already
matches edge. Both jobs have read-only repository access. The workflow uploads
Actions artifacts and has no registry writer.

```sh
repo=canonical/ceph-containers
line=tentacle  # or squid or quincy
gh workflow run qualify_beta.yaml --repo "$repo" --ref main -f line="$line"
```

Set `run_id` to the numeric ID in the returned run URL. Watch the jobs and
download the evidence for that attempt, including after a smoke failure.

```sh
gh run watch "$run_id" --repo "$repo" --exit-status
attempt=$(gh run view "$run_id" --repo "$repo" --json attempt --jq .attempt)
gh run download "$run_id" --repo "$repo" \
    --name "$line-beta-qualification-$run_id-$attempt" --dir "qualification-$run_id-$attempt"
jq '{subject,results,reports,run}' "qualification-$run_id-$attempt/qualification.json"
```

`qualification.json` names the exact manifest, edge revision, source commit,
edge run and rehearsal attempt. All three results (`resolve`, `cephadm` and
`rook`) must be `success`. The run also contains the Cephadm diagnostics and
`rook-image-smoke-*` with the Rook result, kubelet image IDs and Ceph daemon
versions. Artifacts follow the repository's Actions retention settings. A new
dispatch samples edge again.

Each of `reports.cephadm` and `reports.rook` records the immutable
artifact ID, producing attempt and observed digest. Cephadm returns the
mirror digest from `candidate.json`. Rook returns the digest from the
kubelet image IDs in `running-images-after-io.json`. Both digests must
match `subject.digest` and the pinned image. The report IDs must be
distinct. Attempts may differ on a partial rerun. A missing upload is
recorded as `null`. Download a report by ID and open it locally.

```sh
record="qualification-$run_id-$attempt/qualification.json"
id=$(jq -er '.reports.cephadm.artifact_id' "$record")
gh api "repos/canonical/ceph-containers/actions/artifacts/$id/zip" > "cephadm-$id.zip"
```

Inspect `ceph-health-samples.jsonl` in the Cephadm archive. The final
sample must show `HEALTH_OK`, no checks, zero crashes and no hosts with
local crash dumps. For a failure, match the check IDs to
`ceph-health.json` and inspect the sanitized `ceph-crashes.json` and
`ceph-manager-startup.json`. The [Cephadm guide](../test/README.md#final-health-check)
lists the warnings that can clear during convergence.

The Tentacle Rook smoke uses v1.20.11 with the canary's Kubernetes v1.35.0 on an amd64
Jammy runner. The Rook 1.20 series supports Kubernetes v1.31–v1.37 and Tentacle
v20.2.1 or newer. Canonical qualifies its own rock with this version pairing.
[Upstream support matrix](https://rook.io/docs/rook/latest-release/Getting-Started/maintenance-and-support/#supported-versions)
and [Rook 1.20 Ceph version policy](https://rook.io/docs/rook/v1.20/Upgrade/ceph-upgrade/#supported-versions).

The smoke checks the single image manifest, OS, architecture and version label
before setup. On a disposable single-node cluster it checks the monitor,
manager, both OSDs and toolbox against the requested pull digest, checks the
reported Ceph version and OSD membership, and writes and reads back a RADOS
object through the toolbox. Check `kubernetes-versions.json` for the matched
client and server. The [Rook suite](../test/robot/rook_smoke.md) records
operator availability and version, Ceph health, crash reports, daemon
versions and running images before and after I/O. It rejects unexpected
warnings and mutes, recorded crashes and container restarts.

## Later expansion (not enabled here)

Additional lines and architectures need their own admitted revisions and
qualification policy. A multi-platform beta alias should point to an index
only after all required platform manifests qualify. Candidate soaks the pinned
Beta image. It also tests a same-series upgrade and persisted I/O when
a supported Stable baseline exists. With no baseline, record the upgrade
as skipped and require the full soak. Reserve cross-series upgrades such
as Squid to Tentacle for final release testing. None of these may infer
qualification from a PR canary's separate build or change `latest` without a
separate explicit release decision. Before expanding, add durable admission
ordering, evidence and withdrawal records, coordinated writer ownership, and
an audited rollback procedure.

See the [local Robot registry suite](../test/promotion/README.md) to validate the
pilot's tag semantics without writing to GHCR or running a cluster.
