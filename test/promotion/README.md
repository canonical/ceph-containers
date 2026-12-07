# Tentacle beta promotion tests

`tentacle.robot` drives the same helpers used by the publication workflow
against a disposable loopback OCI registry with tiny images. The suite supplies
GitHub release/run responses as fixtures rather than using real GitHub Actions.
It checks successful publication of the exact tested manifest and only the two
beta aliases, failed smoke/no writes, no-change, stale writers, partial-write
retry, post-write verification, and rejection of invalid provenance, platform
or registry state. It uses no Ceph, Docker daemon, LXD or registry login.

With Go, tar and `uv` installed, from the repository root:

```sh
bin=$(mktemp -d)
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/crane@v0.21.5
PATH="$bin:$PATH" uvx --from robotframework==7.5.1 robot \
    --outputdir /tmp/tentacle-beta-robot test/promotion/tentacle.robot
```

With `actionlint` installed, check the publisher and both related workflows:

```sh
actionlint .github/workflows/promote_tentacle_beta.yaml \
    .github/workflows/cephadm_feature_smoke.yaml .github/workflows/publish_edge.yaml
```

These checks do not exercise GitHub scheduling and effective token permissions,
GHCR writes, or the live three-node smoke. Use the [Cephadm instructions](../README.md)
for live qualification on a disposable host, and the [promotion runbook](../../docs/publishing-and-promotion.md)
for verifying an authorized pilot run.
