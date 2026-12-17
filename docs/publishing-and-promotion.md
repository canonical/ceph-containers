# Ceph publishing and promotion

## Edge admission

[Release 01 · Publish Edge](../.github/workflows/publish_edge.yaml) on
`main` checks each release at 03:47 and 15:47 IST (22:17 and 10:17 UTC).
It dispatches the publisher on `main` for Tentacle, `stable/squid` for Squid
and `stable/quincy` for Quincy.

Each release skips its scheduled build if a build is already active or a
push or manual run published a verified Edge image since the previous slot.
The scheduler records the runs it dispatches so the previous scheduled
publication still allows the next build twelve hours later.

Each publisher tests a timestamped revision before moving Edge. It then
publishes the inventory as a GitHub prerelease. If the Edge tags split,
retry the original admission while its source is current. If only receipt
publication failed, retry that job. Beta requires the public receipt.

### Tentacle revisions and inventory

Each `main` build stages a revision such as
`20.2.4-amd64-20261217T075739932Z`. It identifies the Ceph version, OCI
architecture and UTC build timestamp to the millisecond. The publisher
requires GHCR to confirm that the tag is unused. It never reassigns a
revision. A staged revision alone gives no assurance that Edge passed.

The publisher pulls the staged manifest by digest. It verifies the
`ceph=True` label, the installed `ceph-common` package and the output of
`ceph --version`. It attaches three files to a draft GitHub release.

| File | Contents |
| --- | --- |
| `sbom.spdx.json` | Software bill of materials in SPDX format |
| `packages.tsv` | Installed Ubuntu packages, versions and architectures |
| `kubectl.txt` | Binary path, checksum and Go module information for kubectl |

If `main` still points to the tested commit, the publisher moves
`dev-edge-amd64` and `tentacle-edge-amd64`, then `dev-edge` and
`tentacle-edge`. It checks each alias against the tested digest.
The unsuffixed tags currently point to the same amd64 manifest.
A future multi-platform index will need a qualified revision, inventory
and platform tags for each architecture.

The [public prerelease](https://github.com/canonical/ceph-containers/releases)
uses the tag `rock/tentacle/<version>/<architecture>/<timestamp>`. Its notes
link the revision and digest to the source commit and qualification run.
The Tentacle publisher leaves Beta, Stable and `latest` unchanged.

## Beta from main

[Release 02 · Promote Edge to Beta](../.github/workflows/promote_beta.yaml)
checks all three releases daily at 18:47 IST (13:17 UTC), three hours after
the afternoon Edge slot. Each release runs
[Shared · Beta qualification](../.github/workflows/beta_line.yaml)
independently. The summary shows the verified Edge digest, current Beta
digest and decision for each release. When tests run, it also shows both
cluster results and links to the qualification record.

| Line | Publisher | Rook | Beta aliases in write order |
|---|---|---|---|
| tentacle | `main` | v1.20.11 | `tentacle-beta-amd64`, `tentacle-beta` |
| squid | `stable/squid` | v1.19.11 | `squid-beta-amd64`, `squid-beta` |
| quincy | `stable/quincy` | v1.12.8 | `quincy-beta` |

Run a read-only rehearsal with an Actions-enabled GitHub account.
This runs both tests even if Beta already equals Edge.

```sh
gh workflow run promote_beta.yaml -R canonical/ceph-containers --ref main \
  -f line=tentacle -f dry_run=true
```

For an authorized manual publication use `dry_run=false`. Scheduled and
manual publishing runs skip both clusters and the writer when the digests
match. The resolver checks the publisher, receipt, revision, manifest
and platform once per release. Quincy has a legacy receipt. Its verifier
checks the original build and inventory across publisher attempts.
Missing proof blocks that release.

## Run the two tests locally

Use a disposable Ubuntu 24.04 amd64 host with at least 8 CPUs, 24 GiB
of RAM, 50 GiB free, KVM access and sudo. Install Python 3, uv, jq, curl,
crane v0.21.5 and GitHub CLI. Authenticate with read access to public
Actions artifacts. Cephadm uses LXD 5.21 with an initialized default pool
and Rockcraft. Rook uses Minikube v1.38.1, kubectl v1.35.0 and libvirt
with a working default network. Check `virsh -c qemu:///system list`
as your user. The disk check needs noninteractive `sudo -n stat` on
libvirt files. CI installs the tools on separate disposable runners.

Run from the repository root. The first command checks keyword resolution
without starting VMs. The second block resolves one Edge image and runs
the same [Robot suite](../test/robot/beta.robot) that CI selects by tag.

```sh
uvx --from robotframework==7.5.1 robot --dryrun --outputdir "$(mktemp -d)" test/robot/beta.robot
```

```sh
line=tentacle
out=$(mktemp -d)
python3 scripts/ceph_release.py "$line" > "$out/subject.json" &&
  test/robot/run-beta "$line" "$(jq -er .image "$out/subject.json")" "$out"
```

Open `report.html` under `$out/cephadm` and `$out/rook`. Each test
checks three distinct storage hosts, the running manifest, replicated
data readback, health and crash reports. Rook uses three KVM VMs on one
physical host. Each VM needs its own blank data disk. The test namespace
uses a scoped admission policy to run the crash collector as the ROCK's
Ceph user. Squid lacks ceph-exporter. Quincy's Rook v1.12.8 and Kubernetes
v1.35.0 pairing is experimental and outside upstream support.

The Rook test requires `HEALTH_OK` with no muted checks. The new Tentacle
cluster requests only AES256K keys on supported versions (20.2.4 and later).
It uses a userspace RADOS client. This test does not cover CSI kernel mounts.
See [Rook's CephX guide](https://rook.io/docs/rook/v1.20/Storage-Configuration/Advanced/cephx-key-rotation/)
before choosing a key policy for an existing cluster.

## Verify and recover publication

The read-only jobs upload each client report and `qualification.json`.
Only the writer can update tags. Under the release lock it checks the
retained artifacts, receipt, revision and current aliases. Before each
write it checks that Edge still matches the tested digest. Verify that
each Beta alias resolves to the digest in `publication.json` with
`crane digest ghcr.io/canonical/ceph:tentacle-beta` or the relevant tag.

GHCR updates one tag at a time. Keep a single writer for each release.
If the platform alias moved first and the other alias still has its
original value, retry failed jobs in the original run while Edge still
matches. If Edge has advanced, stop and reconcile the split pair before
another run. A concurrent update can still occur between a read and write.

If only the publication upload failed, retry failed jobs of that run.
When all aliases still match, the writer verifies them without a new
write and records `verified-only`. Keep both records and the two test
reports before Actions retention expires. Expired reports block retries.
