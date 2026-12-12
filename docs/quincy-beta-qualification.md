# Quincy beta qualification (CEPH-2171)

This is a read-only qualification rehearsal. It does not publish a beta tag or
modify any registry tag, release, package source, or Jira issue. The candidate is
exactly `ghcr.io/canonical/ceph@sha256:32442c4197931ddf4336c572632d33657c4ee5d18ed5a38240cd8db68ac1da2c`, the public linux/amd64 single-platform
manifest for Quincy 17.2.9. [Release receipt](https://github.com/canonical/ceph-containers/releases/tag/rock/quincy/17.2.9/amd64/20261212T093654718Z) records [Edge run 48958125113](https://github.com/canonical/ceph-containers/actions/runs/48958125113/attempts/1), source 0bce2a5, package 17.2.9-0ubuntu0.22.04.4 and the inventory. PR #117 added the `ceph=True` label.

The resolver checks the immutable manifest bytes, linux/amd64 config, Quincy
version and label, the published prerelease receipt, the successful publisher
jobs, and the publisher's digest-bearing logs. It downloads the original
publishing-run inventory artifact and compares each file byte for byte to its
release asset, including each asset's GitHub SHA-256. The workflow passes this
one digest to both tests. The `quincy-receipt-*` artifact contains the receipt,
run and job metadata, and inventory checksums; the two client artifacts contain
their own observations. Missing, expired or inconsistent evidence fails closed.
This does not rely on the independently built canary image.

Cephadm uses three disposable LXD VMs and verifies core daemon image digests,
quorum and OSD membership plus RBD, CephFS, RGW, NFS, Dashboard, metrics,
mirrors and iSCSI scenarios. It needs the existing
`self-hosted-linux-amd64-noble-large` runner with nested KVM, at least 8 CPUs,
24 GiB RAM and 50 GiB free disk. The fixture mirrors the public manifest to its
private temporary registry with its digest preserved; it does not write to GHCR.
The Rook job uses the stable/quincy canary's Rook v1.12.8 and Kubernetes
v1.28.15 pairing, one node and two disposable OSDs. It checks running daemon
and toolbox digests, Ceph version and membership, and a RADOS object round trip.
Its I/O writes only to the disposable test cluster. The single-node Rook check
is compatibility evidence, not a high-availability or production test.

Rook [v1.12 supported Quincy](https://rook.github.io/docs/rook/v1.12/Upgrade/ceph-upgrade/) and [Kubernetes v1.28](https://rook.github.io/docs/rook/v1.12/Getting-Started/Prerequisites/prerequisites/). According to Rook's [maintenance and support table](https://rook.github.io/docs/rook/latest-release/Getting-Started/maintenance-and-support/), no currently maintained Rook train covers Quincy. This historical pairing is therefore a compatibility check, not current upstream support. Project acceptance of the candidate and upstream support are separate decisions; a green workflow establishes only the tests described here.

## Pre-merge dispatch

1. Once authorized to publish a temporary review branch, push this commit to a
   branch in `canonical/ceph-containers` other than `stable/quincy`. Do not push
   it to the release branch merely to test it. A `stable/quincy` push invokes
   the existing publisher.
2. From that branch's checkout, run `gh workflow run qualify_tentacle_beta.yaml --repo canonical/ceph-containers --ref <review-branch>`. The path is intentionally shared with the already registered default-branch workflow so GitHub accepts dispatch before this branch is merged; the selected ref supplies the Quincy workflow. Confirm the Actions run displays **Qualify Quincy beta candidate** and the intended commit SHA before interpreting results. The path name does not make this a Tentacle qualification. Dispatch availability depends on that workflow remaining registered on the default branch and access to the self-hosted runner.
3. Wait for the complete run. Require `resolve`, `cephadm`, `rook`, and
   `evidence` to succeed. Inspect `qualification.json`, `quincy-receipt-*`,
   `cephadm-feature-smoke-*` (including `candidate.json` and Robot results),
   and `rook-image-smoke-*` (including running images, status and versions).
   Confirm all references and the public/mirrored Cephadm digest match the pin.
   Failed or skipped tests, missing artifacts, or a mismatched digest do not
   qualify the candidate. Retain the Actions run URL and artifacts with the
   acceptance record; artifact retention may expire.

The earlier [Cephadm trial 48958891940](https://github.com/canonical/ceph-containers/actions/runs/48958891940) is a separate diagnostic run against the labeled candidate, not the complete two-client qualification. Check its final result and artifact independently. It cannot substitute for the combined run. No workflow has been dispatched by this change.
