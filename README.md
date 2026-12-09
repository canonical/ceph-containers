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

### Squid maintenance builds

`stable/squid` builds `linux/amd64` on Ubuntu Noble from its standard archive.
The recipe derives its version from the installed `ceph-common` and requires
upstream **19.2.3**, allowing newer Ubuntu security and packaging revisions.
If Noble advances to a different point release, review the branch policy before
publishing it; the build fails rather than silently changing release lines.

Each edge build stages `ghcr.io/canonical/ceph:19.2.3-amd64-<UTC timestamp>`.
After digest-pinned smoke and inventory checks, the maintenance publisher moves
only `squid-edge-amd64` and `squid-edge`. It publishes the SPDX SBOM, installed
package list and kubectl build metadata on a GitHub prerelease under
`rock/squid/19.2.3/amd64/<timestamp>`. It does not change `squid`, `latest` or
`dev-edge`. The legacy release and PR-labeled hotfix workflows are removed
from this branch.

PR CI and the edge publisher run the same disposable-registry checks. Edge
publishing stops if those checks fail. See the [Squid edge runbook](docs/publishing-and-promotion.md)
for what is tested and how to recover a partial update. Beta is not configured
on this branch.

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
