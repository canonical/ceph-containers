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
before installing Rockcraft. The fixture launches three guests with 2 vCPUs,
6 GiB RAM, a 15 GiB root disk and one 8 GiB data disk each. For published
images, it picks Jammy for Quincy, Noble for Squid and Resolute for Tentacle
from the image version metadata, so the guests install the matching Cephadm
series. The local ROCK path still uses Resolute. After enrolling the hosts,
the fixture waits for Cephadm to observe a running crash daemon on each host
before applying monitor and manager placement. Host registration alone does
not guarantee the scheduler has refreshed the host.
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
verifies the copied digest before bootstrap for all registry inputs. For a
local archive, set `CEPH_ROCK=/path/to/candidate.rock` instead of `CEPH_IMAGE`.
All candidates must have the `ceph=True` OCI label. For Quincy, use an
artifact published with that label; older unlabeled artifacts are rejected.

```bash
# Run one artifact at a time. Substitute an immutable digest for qualification.
CEPH_IMAGE=ghcr.io/canonical/ceph:quincy-edge uvx --with tox-uv tox -e cephadm-smoke
CEPH_IMAGE=ghcr.io/canonical/ceph:squid-edge uvx --with tox-uv tox -e cephadm-smoke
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
`CEPH_ROCK`. If provisioning or a workload fails, any fixture resources
already created are retained, including the failed scenario's services.
Successful runs still clean up. The suite still exits nonzero on failure.
After debugging, review and run the fixture-specific commands in the report
directory's `cleanup.txt` on the LXD host. CI does not enable retention.

## GitHub Actions

`Cephadm image feature smoke` runs on `self-hosted-linux-amd64-noble-large`.
It can be dispatched directly with an explicit public Quincy, Squid or
Tentacle image reference or called as a read-only reusable workflow.
Manual Quincy and Squid runs don't publish images or enable beta promotion.
The [Tentacle beta publisher](../docs/publishing-and-promotion.md)
calls it with a digest pinned before provisioning; this is the only functional
beta gate. It does not build a ROCK or change the existing automatic Cephadm
and Rook canaries. Publish/build runner choices are unchanged; there is no
automatic XL fallback. The [local promotion suite](promotion/README.md) tests
registry and workflow-helper semantics without running Ceph.

## Coverage boundaries

The suite checks host enrollment, monitor quorum, manager availability, OSD
readiness, and daemon candidate digests. It exercises RBD, CephFS FUSE, RGW S3
and NFS data paths, dashboard authentication and API, Prometheus metrics, both
mirror daemon types, and the iSCSI gateway API. RGW S3 and Dashboard requests
require HTTPS with certificate and endpoint identity verification. On
Tentacle, RGW uses Cephadm's generated certificate and CA. On Quincy and
Squid, the fixture supplies a per-run certificate with the fixture VM IPs
as SANs, as it does for Dashboard on all three series. All RGW scenarios use
one digest-pinned curl container for SigV4 so host curl versions do not affect
signing. The fixture VM must be able to pull that client from Quay.
Mirror checks only prove daemon startup, not peer replication. The iSCSI
check does not perform LUN I/O.
This is fresh-cluster qualification, not an upgrade, OSD restart/recovery,
CephX key rotation, or performance suite.
