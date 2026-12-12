# Quincy beta qualification (CEPH-2171)

This read-only qualification rehearsal does not publish a beta tag or modify
any registry tag, release, package source, or Jira issue. The resolver samples
`ghcr.io/canonical/ceph:quincy-edge` once and pins its public linux/amd64
manifest digest. It selects a published Quincy inventory receipt for that digest
and verifies the revision, release tag and source commit, installed package
version, originating publisher run and attempt, successful publisher jobs and
that attempt's digest-bearing logs. It validates the pinned and revision
manifest bytes, image platform, version and `ceph=True` label.

The resolver downloads the original publishing-run inventory artifact and
compares each file byte for byte to its release asset, including each asset's
GitHub SHA-256. It also checks the installed `ceph-common` inventory against the
receipt. Both client jobs receive the one pinned digest; the alias is never
re-read for those jobs. The `quincy-receipt-*` artifact contains the selected
subject, receipt, run, job and inventory-artifact metadata and inventory
checksums. Missing, expired, ambiguous or inconsistent evidence fails closed.
This does not rely on the independently built canary image.

For example, the [17.2.9 release receipt](https://github.com/canonical/ceph-containers/releases/tag/rock/quincy/17.2.9/amd64/20261212T093654718Z) records [Edge run 48958125113](https://github.com/canonical/ceph-containers/actions/runs/48958125113/attempts/1) and digest `sha256:32442c4197931ddf4336c572632d33657c4ee5d18ed5a38240cd8db68ac1da2c`. This is historical context, not a fixed input to future qualifications.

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

## Pre-merge validation

1. Once authorized, push the commit to a disposable branch named
   `qualification/quincy/<identifier>` in `canonical/ceph-containers`, for
   example `git push origin HEAD:refs/heads/qualification/quincy/<identifier>`.
   This branch-only push triggers `qualify_quincy_beta.yaml` from the pushed
   commit, even before the workflow is registered on the default branch. Do
   not push to `stable/quincy` for testing: that invokes the publisher. The
   disposable branch must be trusted because the Cephadm job uses a self-hosted
   runner. No branch or workflow is pushed or run by this change.
2. Inspect the **Qualify Quincy beta candidate** push run for the intended
   commit SHA. The `workflow_dispatch` trigger can be used once GitHub has
   registered this workflow on the default branch; before then, use the
   branch-only push trigger. Runner access and Actions permissions are required.
3. Wait for the complete run. Require `resolve`, `cephadm`, `rook`, and
   `evidence` to succeed. Inspect `qualification.json`, `quincy-receipt-*`,
   `cephadm-feature-smoke-*` (including `candidate.json` and Robot results),
   and `rook-image-smoke-*` (including running images, status and versions).
   Confirm all references and the public/mirrored Cephadm digest match the pin
   recorded by the resolver. Failed or skipped tests, missing artifacts, or a
   mismatched digest do not qualify the candidate. Retain the Actions run URL
   and artifacts with the acceptance record; artifact retention may expire.

The earlier [Cephadm trial 48958891940](https://github.com/canonical/ceph-containers/actions/runs/48958891940) is a separate diagnostic run against the labeled candidate, not the complete two-client qualification. Check its final result and artifact independently. It cannot substitute for the combined run. No workflow has been dispatched by this change.
