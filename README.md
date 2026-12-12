# Ceph rocks

Home to Ubuntu based Ceph [OCI][wikipedia-oci] images.

## What is a rock?

[Rocks][definition-rocks] are a new generation of secure, stable, and
OCI-compliant container images, based on Ubuntu LTS releases. They are
interoperable with all OCI compliant tools. For enthusiasts, we recommend
checking out our [Hacking Guide](HACKING.md).

## Using Ceph rocks

Ceph rocks are available via our [GitHub Packages Container
registry][github-ceph-containers-registry]. They are compatible with popular
containerised Ceph deployment tools such as:

* [Cephadm][ubuntu-discourse-cephadm]
* [Rook][ubuntu-discourse-ceph-rook]

### Tentacle edge revisions

A `main` build stages a permanent GHCR tag such as
`ghcr.io/canonical/ceph:20.2.4-amd64-20261202T145317482Z` (UTC, millisecond
precision, OCI architecture). The serialized publisher refuses an existing tag or an inconclusive
registry lookup. GHCR itself maps that tag to its manifest digest; there is no
separate revision counter or lookup table. Pin `ghcr.io/canonical/ceph@sha256:…`
for deployments and promotion tests.

A revision tag identifies a build, **not** a passed gate. The publisher pulls
the digest, checks the cephadm label and `ceph --version`, and inventories that
same image. Each revision admitted to edge gets a [GitHub prerelease](https://github.com/canonical/ceph-containers/releases)
with the digest pull command, source commit, qualification run and downloads:
`sbom.spdx.json` (Syft), `packages.tsv` (installed debs including Ubuntu revisions
and architectures), and `kubectl.txt` (non-deb binary path, hash and Go modules).

Inventory assets go on a draft before `dev-edge` and `tentacle-edge` move; the
draft becomes public afterwards. The recipe currently builds only `linux/amd64`.
`tentacle-edge-amd64` and `dev-edge-amd64` track its manifest; the unsuffixed
aliases remain compatible. When a second architecture is enabled, publish its
own revision, SBOM and platform aliases; switch the unsuffixed aliases to an OCI
index only after all required platforms qualify. Later builds never reassign
old revision tags.
If only the final release publication fails, rerun the failed job rather than
rebuilding. Inventory release tags use `rock/tentacle/<version>/<arch>/<timestamp>`.
The legacy version-tag and PR-labeled hotfix publishers are no longer defined
on `main`. Publishing from existing stable branches is unchanged until those
branches are backported. The Tentacle edge publisher never moves beta, stable
or `latest`.

### Beta qualification

[Run the shared read-only workflow](docs/publishing-and-promotion.md#read-only-beta-qualification-on-main)
from `main` for Tentacle, Squid or Quincy. It verifies the release's published
Edge manifest and tests that digest with both Cephadm and Rook.

### Tentacle beta (amd64 pilot)

The [beta promotion workflow](.github/workflows/promote_tentacle_beta.yaml) samples
Tentacle edge every six hours UTC and can also be run manually on `main` with no
inputs. The sole beta functional gate is the multi-node Cephadm feature smoke
suite against the exact public edge image digest. On success, the workflow moves
only `tentacle-beta-amd64` and `tentacle-beta` to that digest, without rebuilding.
If both beta tags already match, it skips live smoke and publication. Beta does
not imply Rook, upgrade or soak coverage, or manual approval. Squid and the candidate, stable
and `latest` aliases are unchanged.

See [promotion and recovery](docs/publishing-and-promotion.md) for evidence,
operator instructions and the boundaries for later tiers.

## Supported features

Our rocks support two backends: Cephadm and Rook. The features that each
support are given below.

| Feature | Cephadm | Rook |
| ------- | ------- | ---- |
| Status | &#x1F7E2; | &#x1F7E2; |
| ps | &#x1F7E2; | &#x1F7E2; |
| ls | &#x1F7E2; | &#x1F7E2; |
| Hosts | &#x1F7E2; | &#x1F7E2; |
| Device ops | &#x1F7E2; | &#x1F7E2; |
| Dashboard | &#x1F7E2; | &#x1F7E2; |
| OSD ops | &#x1F7E2; | &#x1F7E2; |
| RBD Mirror | &#x1F7E2; | &#x1F7E2; |
| RadosGW | &#x1F7E2; | &#x1F7E1; |
| Daemon status | &#x1F7E2; | &#x1F7E1; |
| Upgrade | &#x1F7E2; | &#x1F7E1; |
| Hosts (maintenance) | &#x1F7E2; | &#x1F534; |
| ISCSI | &#x1F7E2; | &#x1F534; |
| Loki | &#x1F7E2; | &#x1F534; |
| Prometheus | &#x1F7E2; | &#x1F534; |
| Alert manager | &#x1F7E2; | &#x1F534; |
| Node exporter | &#x1F7E2; | &#x1F534; |

**Legend**

&#x1F7E2; : fully supported  
&#x1F7E1; : _technically_ supported - requires operator intervention  
&#x1F534; : not supported

<!-- LINKS -->

[wikipedia-oci]: https://en.wikipedia.org/wiki/Open_Container_Initiative
[definition-rocks]: https://canonical-rockcraft.readthedocs-hosted.com/en/latest/explanation/rocks/#rocks-explanation
[github-ceph-containers-registry]: https://github.com/canonical/ceph-containers/pkgs/container/ceph
[ubuntu-discourse-cephadm]: https://discourse.ubuntu.com/t/32408
[ubuntu-discourse-ceph-rook]: https://discourse.ubuntu.com/t/32565
