# Cephadm multi-node image qualification

[`robot/cephadm_smoke.robot`](robot/cephadm_smoke.robot) defines all ten
scenarios using Robot Framework's native `Given` / `When` / `Then` syntax.
Robot runs the suite directly; there is no Cucumber dependency or parser.
[`CephadmSteps.py`](robot/CephadmSteps.py) implements the steps and
[`cephadm_fixture.py`](robot/cephadm_fixture.py) manages LXD and Ceph commands.
Use Robot's built-in dry run to verify the steps resolve. Do not duplicate the
Robot scenarios in a second test suite.

## Local acceptance gate

A **live pass on a disposable LXD host** is required before enabling this suite
for release qualification. A Robot dry run only validates syntax and bindings.
The host needs sudo, an initialized LXD `default` storage pool, Rockcraft,
KVM, 8 CPUs, 24 GiB RAM and 50 GiB of free storage. Install LXD on `5.21/stable`
before installing Rockcraft. The fixture reads the release from the image
or local archive before launching three guests. Quincy uses Ubuntu 22.04,
Squid 24.04 and Tentacle 26.04. Each guest has 2 vCPUs, 6 GiB RAM,
a 15 GiB root disk and one 8 GiB data disk.
The disposable cluster uses an eight-PG default and disables PG autoscaling to
keep pools small between scenarios. The monitor's PG safety limit is unchanged.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if it is
not already available. From the repository root, use its `uvx` command to run
tox with the `tox-uv` plugin. Tox creates the environment and installs Robot
using uv, so there is no virtualenv to create or activate manually.

```bash
# No sudo or cluster needed for the dry run.
uvx --with tox-uv tox -e cephadm-smoke-dryrun
```

Then run the same suite live. Use a fully qualified public registry reference;
use a single `linux/amd64` manifest so it can be copied without changing its
registry digest. A tag is resolved before any VM is created. The fixture
verifies the copied digest before bootstrap. For a local archive, set
`CEPH_ROCK=/path/to/candidate.rock` instead of `CEPH_IMAGE`. The candidate
must have the `ceph=True` OCI label. Robot verifies the mirror and source
digests in `candidate.json` against the pinned input. For an archive the file
checksum and the registry manifest digest are recorded separately.

```bash
CEPH_IMAGE=ghcr.io/canonical/ceph:tentacle-edge uvx --with tox-uv tox -e cephadm-smoke
```

Tox runs without sudo; its live command uses sudo for the fixture. It prints a
fresh `/tmp/cephadm-smoke.*` report directory unless you set `CEPH_LOG_DIR` to
a fresh absolute path. The console shows each long provisioning stage with an
elapsed-time update every 30 seconds. Check `report.html`: all ten scenarios
and fixture teardown must pass. Check `candidate.json` for the tested image and
`log.html` or `commands.log` for failures. A nonzero exit means the gate did not
pass. The runner collects scoped diagnostics before
cleaning up its uniquely named VMs, volumes and bridge. Private keyrings and
credential-bearing command output are not collected. Use a disposable host:
forced termination can prevent cleanup.

For local debugging only, set `CEPH_SMOKE_RETAIN=1` alongside `CEPH_IMAGE` or
`CEPH_ROCK`. A failed scenario or incomplete setup retains any resources
already created, including VMs, storage volumes, firewall rules and the
bridge. The suite exits nonzero. After debugging, review and run the
commands in the report directory's `cleanup.txt` on the LXD host.
Successful runs always clean up. CI leaves retention disabled.

## GitHub Actions

`Cephadm image feature smoke` runs on `self-hosted-linux-amd64-noble-large`.
It can be dispatched directly with an explicit public image reference or
called as a read-only reusable workflow. The [Tentacle Beta pilot](../docs/publishing-and-promotion.md)
calls it with a digest pinned before provisioning. The shared Beta rehearsal
passes the same digest to Cephadm and Rook. Both workflows reuse the existing
ROCK. Automatic PR canaries still test a separate build. The release smoke
has no automatic XL runner fallback.

## Rook and release validation

The [Rook Robot suite](robot/rook_smoke.md) verifies the selected manifest
before cluster setup and checks the deployed images, Ceph membership and
RADOS readback afterwards. The [local release suite](promotion/README.md)
also runs these scenarios with simulated registry and Kubernetes commands.

## Coverage boundaries

The suite checks host enrollment, monitor quorum, manager availability, OSD
readiness, and daemon candidate digests. It exercises RBD, CephFS FUSE, RGW S3
and NFS data paths, dashboard authentication and API, Prometheus metrics, both
mirror daemon types, and the iSCSI gateway API. RGW S3 and Dashboard requests
require HTTPS with certificate and endpoint identity verification. Tentacle
RGW uses Cephadm's generated certificate and CA. Quincy and Squid RGW and
all Dashboards use per-run certificates with the fixture VM IPs as SANs.
Mirror checks only prove daemon
startup, not peer replication. The iSCSI check does not perform LUN I/O.
This is fresh-cluster qualification, not an upgrade, OSD restart/recovery,
CephX key rotation, or performance suite.
