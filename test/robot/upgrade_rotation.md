# Cephadm upgrade and CephX rotation

The [Robot suite](upgrade_rotation.robot) starts three disposable VMs using
#104's fixture, on Ubuntu 24.04 for a Squid source or 26.04 for Tentacle. This
lets the guest install the matching Cephadm release for bootstrap. It boots
with the stable image,
creates workloads and baseline data, runs the Cephadm rolling upgrade, and
requires the same cluster and daemon inventory on the target digest. It then
rotates the shared monitor key, each fixture service key one at a time, and
workload CephX client keys. Failures stop the sequence; no later phase can pass
without the earlier phases passing.

## Running it

```sh
uvx --with tox-uv tox -e key-rotation-dryrun

CEPH_TO_IMAGE=ghcr.io/canonical/ceph:tentacle-edge \
  uvx --with tox-uv tox -e key-rotation
```

Without `CEPH_FROM_IMAGE`, the runner selects the newest older published stable
image in the destination's release series from `ghcr.io/canonical/ceph`. Only
when that series has **no** Canonical stable tags does it use the immediately
previous upstream point release from `quay.io/ceph/ceph`. Edge, hotfix, and
revision tags do not count as stable. If Canonical has stable tags but none is
older, selection fails and asks for an explicit source; registry failures do
not trigger fallback.

Set `CEPH_FROM_IMAGE` to override the source. Explicit pairs are forwarded to
Cephadm without the automatic same-series or version-order checks. Both images
are resolved to Linux/AMD64 manifest digests before VM setup. The target must
carry `ceph=True`; the source need not. Run on a dedicated LXD host with initialized
`default` storage, KVM, Rockcraft, 8 CPUs, at least 24 GiB total and 20 GiB
available RAM, and 50 GiB free storage. Only fixture operations use sudo. The
printed report directory contains the images, reports, rotation inventory and
redacted diagnostics; the suite removes its VMs, disks and bridge on teardown.
Set `CEPH_LOG_DIR` to choose the report location.

In **Cephadm upgrade and CephX rotation**, `to_image` is required and
`from_image` is optional. Neither image is rebuilt. Ordinary PR canaries don't
run rotation. The branch-only pre-merge entry point supplies a pinned Tentacle
candidate and uses the same automatic source selection.

## Scope

- Tests replacement and recovery, not cipher migration, a no-downtime SLA,
  or rollback. Monitor quorum is checked between sequential restarts.
- Service keys are discovered from the fixture's daemons. The shared monitor
  key is handled separately. Other services refresh their local keyring through
  Cephadm redeployment, and the installed key is checked before declaring a
  rotation successful. The workload identities include RBD, CephFS and the
  NFS CephFS export identity. Bootstrap and test operator credentials are not
  service or workload credentials and are left alone.
- RBD mirror runs two daemons and tests recovery and fresh local CephX
  authentication with the deployed keyring. No peer or replication is required.
- RBD, CephFS, NFS and S3 read pre-upgrade data; new writes use fresh names.
  Dashboard and S3 still verify HTTPS. iSCSI coverage is API readiness only.
  S3 keys, Dashboard passwords and iSCSI credentials are not rotated.
