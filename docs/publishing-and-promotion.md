# Ceph publishing and promotion

## Publishing on `main`

Each release builds once on its own Edge source branch. The workflow
publishes an immutable revision, moves its Edge aliases and records the
qualified digest in a GitHub inventory prerelease. A revision tag alone
cannot prove admission. Beta qualification and publication run from
`canonical/ceph-containers` on protected `main` for all three lines.

## Promote a linux/amd64 Edge manifest to Beta

| Release | Trigger | Beta aliases in write order |
| --- | --- | --- |
| Tentacle | Every six hours at minute 17 UTC or manual | `tentacle-beta-amd64`, `tentacle-beta` |
| Squid | Manual | `squid-beta-amd64`, `squid-beta` |
| Quincy | Manual | `quincy-beta` |

Run the [read-only rehearsal](#read-only-beta-qualification-on-main) first.
Only use the following command for an authorised public Beta promotion.

```sh
line=tentacle  # or squid or quincy
gh workflow run promote_beta.yaml --repo canonical/ceph-containers --ref main -f line="$line"
```

1. The [registry regression suite](../test/promotion/README.md) checks
   promotion logic against a disposable registry before resolving Edge.
2. The shared workflow snapshots the selected Beta aliases and samples
   the current Edge aliases. All aliases in a channel must agree. An
   initial state with all Beta aliases absent is valid. The resolver checks
   the receipt, Git tag, successful publisher, version, label and manifest
   bytes. It rejects older or equal-time admissions for a different digest.
3. When Beta matches Edge, production records `no-change` and skips live
   tests and publication. Otherwise Cephadm and Rook must both pass on the
   same pinned digest. The workflow archives `qualification.json` before the
   writer can start. Either failure blocks all tag changes.
4. Only the per-release writer has package write permission. Under its
   lock, it rechecks the revision, publisher receipt, Edge and Beta snapshots.
   It writes only the listed Beta aliases, reads each back and checks the
   whole set. It never rebuilds or moves Edge, Candidate, Stable, bare
   release aliases or `latest`.
5. Compare the public digests with the qualification subject and the
   `publication.json` in `<line>-beta-publication-<run_id>-<attempt>`.
   Keep the verified digest, previous value, workflow SHA and both sets of
   evidence together. GitHub artifact retention applies.

### Interrupted writes and recovery

GHCR cannot move two aliases atomically. A split pair blocks new runs.
Use **Re-run failed jobs** on the original run to complete the pair only
when the platform alias already points to the qualified digest, the other
alias retains its original value and Edge still matches. If Edge has moved
or another writer changed Beta, investigate and reconcile the aliases
before starting a new run. Never delete a manifest to repair a tag.
Record the original qualification attempt alongside a retried publication.

Keep this workflow the sole owner of the Beta aliases. The Actions lock
does not constrain humans or external package writers, and GHCR has no
compare-and-swap for tags. Confirm package access and exclude competing
writers before enabling a line.

## Read-only Beta qualification on `main`

Select one line in **Rehearse Ceph Beta qualification**. The release policy
in [ceph_release.py](../scripts/ceph_release.py) selects the expected producer,
registry aliases, version and client pair. All test code runs from `main`.
The release branch supplies the Edge image and inventory receipt.

| Line | Edge publisher | Ceph version | Cephadm guest | Rook | Kubernetes |
| --- | --- | --- | --- | --- | --- |
| tentacle | `main` | 20.2.1+ in 20.2 | Ubuntu 26.04 | v1.20.11 | v1.35.0 |
| squid | `stable/squid` | 19.2.3 | Ubuntu 24.04 | v1.19.11 | v1.35.0 |
| quincy | `stable/quincy` | 17.2.x | Ubuntu 22.04 | v1.12.8 | v1.28.15 |

The Quincy pair exercises historical compatibility. Upstream maintenance
has ended for this pairing. Its publisher uses a single Edge alias and an
attempt-specific receipt. The resolver compares the release inventory with
the original attempt's artifact and package version. Missing or expired
evidence fails qualification. The Jammy iSCSI guest installs the generic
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
jq '{subject,results,run}' "qualification-$run_id-$attempt/qualification.json"
```

`qualification.json` names the exact manifest, edge revision, source commit,
edge run and rehearsal attempt. All three results (`resolve`, `cephadm` and
`rook`) must be `success`. The run also contains the Cephadm diagnostics and
`rook-image-smoke-*` with the Rook result, kubelet image IDs and Ceph daemon
versions. Artifacts follow the repository's Actions retention settings. A new
dispatch samples edge again.

The Tentacle Rook smoke uses v1.20.11 with the canary's Kubernetes v1.35.0 on an amd64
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
publisher's tag semantics without writing to GHCR or running a cluster.
