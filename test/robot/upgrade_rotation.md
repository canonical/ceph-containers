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

CEPH_FROM_IMAGE=ghcr.io/canonical/ceph:squid \
CEPH_TO_IMAGE=ghcr.io/canonical/ceph:tentacle-edge \
  uvx --with tox-uv tox -e key-rotation
```

Use a supported upgrade pair and prefer immutable digests. The launcher resolves
both references before starting VMs and rejects an identical pair. The source
must identify its Ceph version in OCI metadata for guest selection. The target
must carry `ceph=True`; older stable Squid can be bootstrapped from its explicit
image reference without that label. Run on a dedicated LXD host with initialized
`default` storage, KVM, Rockcraft, 8 CPUs, at least 24 GiB total and 20 GiB
available RAM, and 50 GiB free storage. Only fixture operations use sudo. The
printed report directory contains the images, reports, rotation inventory and
redacted diagnostics; the suite removes its VMs, disks and bridge on teardown.
Set `CEPH_LOG_DIR` to choose the report location.

GitHub Actions takes `from_image` and `to_image` in the **Cephadm upgrade and
CephX rotation** workflow. Neither image is rebuilt. Ordinary PR canaries don't
run rotation. There is a separate branch-only manual Canary entry point for
pre-merge validation of #106 with an explicit Squid-to-Tentacle digest pair.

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
