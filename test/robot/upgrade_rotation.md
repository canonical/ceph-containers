# Three-node Cephadm upgrade and CephX rotation

The [Robot suite](upgrade_rotation.robot) reuses the three-VM feature smoke
fixture. It boots the source image on Ubuntu 24.04 for Squid or 26.04 for
Tentacle, writes baseline data and upgrades in place with Cephadm. A pass
requires the same cluster FSID and daemon inventory on the target digest,
`HEALTH_OK`, three online hosts and monitors in quorum, three OSDs up and in,
and all PGs active and clean. RBD, CephFS, NFS and S3 must return the original
bytes and read back fresh writes to unique names. The NFS reads use a fresh
mount. Dashboard and S3 use verified HTTPS. iSCSI checks API readiness, and
mirroring checks daemon readiness.

## Run an explicit pair

```sh
uvx --with tox-uv tox -e cephadm-smoke-dryrun,key-rotation-dryrun
python3 -m unittest discover -s test/unit -v

CEPH_FROM_IMAGE="ghcr.io/canonical/ceph@${SOURCE_DIGEST:?set the source digest}" \
CEPH_TO_IMAGE="ghcr.io/canonical/ceph@${TARGET_DIGEST:?set the target digest}" \
  uvx --with tox-uv tox -e key-rotation
```

Set `SOURCE_DIGEST` and `TARGET_DIGEST` to the actual `sha256:…` manifests and
use each manifest's repository. The **Cephadm upgrade and CephX rotation**
workflow takes the same pair as required `from_image` and `to_image` inputs.
Both must be single `linux/amd64` manifests with distinct digests. The target
needs Cephadm's `ceph=True` label. The fixture reads the versions from the
Ceph binaries and checks that the upgrade goes from Squid or Tentacle to
Tentacle. It copies both images by digest into a disposable registry on the
fixture network without writing tags. The workflow reads public images and
publishes test artifacts.

Use a dedicated LXD host with initialized `default` storage, Rockcraft, sudo,
KVM, 8 CPUs, 24 GiB total RAM, 20 GiB available RAM and 50 GiB free storage.
Choose a fresh `CEPH_LOG_DIR` for a local run, or leave it unset to create a
temporary directory. The workflow includes `upgrade-result.json` in the run
summary and uploads it with Robot reports and redacted diagnostics. The JSON
records the exact inputs, observed versions, FSID and outcomes once those
steps run. A failed test or teardown fails the job. Teardown collects logs
and removes the lab resources.

Set `CEPH_ROTATE_CEPHX=true` or enable the workflow's `rotate_cephx` checkbox
to run the rotation phase after the upgrade passes. The phase records its own
outcome and inventory. It rotates the shared monitor key with sequential
restarts, verifies the installed service keys after daemon redeploys, and
checks RBD, CephFS and NFS client rotation. Old-key rejection must occur at
librados connect, and each client write probe gets a new name. RBD mirror
checks fresh local authentication with the installed keyring. The rotation
scope is CephX for the fixture daemons and clients. S3, Dashboard and iSCSI
credentials serve as workload probes.

## Candidate evidence

The [publishing policy](../../docs/publishing-and-promotion.md#later-expansion-not-enabled-here)
calls for a recorded supported stable baseline and persisted I/O for Candidate.
Record the owner-approved source digest and its provenance alongside the
qualifying run. Select a target that meets [Ceph's Tentacle upgrade guidance](https://docs.ceph.com/en/latest/releases/tentacle/#upgrading-from-reef-or-squid),
including the latest target point release and the linked critical upgrade steps.
Ceph specifically flags upgrades from Squid 19.2.6 to Tentacle before 20.2.4.

Public registry observations on 2026-12-12 establish image availability:

| Public reference | linux/amd64 manifest | Observed release |
| --- | --- | --- |
| Canonical `squid`, `latest`, `19.2.1` | `sha256:94c924af134c76792ad4784e08ab9d0fa95514ae75e8dd73a87d31afc7b757d3` | 19.2.1 |
| Canonical `squid-edge-amd64` | `sha256:3aefb6e7eb4bbf8e9f6e3a9650a311e76504d1f2b4804cfdfcd581d4136d8f35` | 19.2.3 edge |
| Canonical `tentacle-beta-amd64`, `tentacle-edge-amd64` | `sha256:4790f7ebc4c73edc6aab31b132db4c9173f71565c8a0f12f4dae4a2d5d0902ed` | 20.2.4 pilot |
| Upstream Quay `v19.2.7` | `sha256:b7363bbc7e9e905dcc91a0c542a81916e95a96724018b8d85a374d21714bb1f9` | 19.2.7 |
| Upstream Quay `v20.2.5` | `sha256:b2f0255d0e2626473e72f2ded7e67dfaf546272f1c6fa699e1aaffce288b6e57` | 20.2.5 |

Canonical's [Squid maintenance policy](https://github.com/canonical/ceph-containers/blob/7beab5e20ccbc25bb13ab816acd91dcbb8604d68/README.md#squid-maintenance-builds)
owns the Squid edge aliases. The observed `squid` alias and upstream Squid
manifest have no recorded Candidate baseline approval in the repository.
`squid-stable` and `tentacle-stable` were absent. Ceph's [release index](https://docs.ceph.com/en/latest/releases/)
lists 19.2.7 as the final Squid point release, with an estimated EOL of
2026-12-02, and 20.2.5 as the latest Tentacle point release. The configured
[Resolute PPA](https://launchpad.net/~lmlogiudice/+archive/ubuntu/ceph-lp2166817-updates)
supplies Tentacle 20.2.4 for the Canonical pilot. A cross-major Candidate run
still needs an owner-confirmed Squid baseline and a qualifying Canonical target
built from an approved package source. Upstream artifacts are available for
explicit compatibility trials.

[#104's live smoke](https://github.com/canonical/ceph-containers/actions/runs/47296685196)
passed on a freshly bootstrapped Tentacle 20.2.4 cluster.
[#106's live trial](https://github.com/canonical/ceph-containers/actions/runs/48082918917)
used upstream Tentacle 20.2.3 at `sha256:c5299178c2c1140f0db892f06c7bb959c32ec7edc1ceb9b628bd581c0fd66f9e`
and Canonical Tentacle 20.2.4 at `sha256:0db0739cc5aaf0b1f1af9203666edc0a36843e1752c3b3986b666714957f8af3`.
Both managers upgraded. The first monitor entered an error state, upgrade
stopped at 2 of 18 daemons, and rotation never started. The [validation retry](https://github.com/canonical/ceph-containers/actions/runs/48352451420)
used the same pair and again timed out with a monitor down. The [PR review](https://github.com/canonical/ceph-containers/pull/106#pullrequestreview-6161114768)
still requests a successful live CI run. The two reliability threads remain
open on GitHub. The fixture checks old-key denial during connection and uses
unique names for each rotation write probe.
