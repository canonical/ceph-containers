# Ceph rocks

Canonical publishes Ubuntu LTS container images for [Ceph][ceph]
at [`ghcr.io/canonical/ceph`][registry]. These [rocks][rocks] run on
Linux amd64 with [cephadm][cephadm] or [Rook][rook].

## Try an image

Use Docker to check the Ceph version in Tentacle Beta without starting a
cluster.

```sh
image=ghcr.io/canonical/ceph:tentacle-beta
docker pull "$image"
docker run --rm --entrypoint ceph "$image" --version
```

Tentacle reports a `20.2.x` version. To try another release, replace
`tentacle-beta` with a tag from the table.

## Choose a release

| Ceph release | Ubuntu base | Beta | Edge |
| --- | --- | --- | --- |
| Tentacle (20.2) | 26.04 LTS | `tentacle-beta` | `tentacle-edge` |
| Squid (19.2) | 24.04 LTS | `squid-beta` | `squid-edge` |
| Quincy (17.2) | 22.04 LTS | `quincy-beta` | `quincy-edge` |

Both channels are for testing. Choose **Beta** for an image that has passed
cluster tests with both cephadm and Rook. Choose **Edge** to try the latest
build that passed the image checks.

## Use the same image across a cluster

Channel tags move as new builds pass testing. To use the exact image you
tested, copy the `Digest` from [`docker pull`][digest] and use
`ghcr.io/canonical/ceph@sha256:…` with the full digest.

- **[cephadm][cephadm]** — Pass the image reference to `--image` before
  the `bootstrap` subcommand.
- **[Rook][rook]** — Set `spec.cephVersion.image` in the `CephCluster`
  resource to the image reference.

Each [Edge release][releases] includes the source commit, image digest
and package inventory.

## Supported features

| Feature | cephadm | Rook |
| --- | --- | --- |
| Cluster status, process and service listings, dashboard | Supported | Supported |
| Host, device and OSD management, RBD mirroring | Supported | Supported |
| RADOS Gateway, daemon status, upgrades | Supported | Requires operator intervention |
| Host maintenance and iSCSI | Supported | Unsupported |
| Loki, Prometheus, Alertmanager and Node Exporter | Supported | Unsupported |

## Contributing

- [Build a rock locally](HACKING.md#build-guide)
- [Run the Cephadm tests](test/README.md) or [check releases offline](test/promotion/README.md)
- [Publish images and promote releases](docs/publishing-and-promotion.md)
- [Report a security issue](SECURITY.md)

[ceph]: https://docs.ceph.com/en/latest/
[registry]: https://github.com/canonical/ceph-containers/pkgs/container/ceph
[rocks]: https://ubuntu.com/containers/rockcraft/docs/latest/explanation/rocks/
[cephadm]: https://docs.ceph.com/en/latest/cephadm/
[rook]: https://rook.io/docs/rook/latest-release/Getting-Started/intro/
[digest]: https://docs.docker.com/reference/cli/docker/image/pull/#pull-an-image-by-digest-immutable-identifier
[releases]: https://github.com/canonical/ceph-containers/releases
