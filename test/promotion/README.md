# Ceph release workflow validation

- `edge.robot` exercises the edge smoke and admission scripts against a real
  loopback registry. It verifies that Docker receives the staged digest and
  failed smoke emits no admission outputs. It also checks the exact aliases
  and receipt, stale source commits, missing inventory, and partial-write
  recovery. Docker and GitHub release operations are simulated.
- `tentacle.robot` runs the beta resolver and writer against a real loopback
  registry. It checks the exact tested digest and beta aliases, failure,
  cancellation, skipped or missing results for either Cephadm or Rook,
  no-change, stale runs, partial-write retry, and invalid provenance, platform
  or registry state. GitHub records and smoke results are simulated.
- `../unit/test_beta_publication.py` checks the release-specific tag sets,
  stale inputs, publication evidence and manual dispatch boundaries.
- `../robot/tentacle_revision.robot` checks version parsing and that the edge
  allocator refuses existing tags and uncertain registry responses.
- `check_workflows.py` checks workflow triggers, dependencies, permissions and
  digest handoff using parsed YAML. It runs the production evidence steps with
  successful, failed, skipped and cancelled job results. These local checks
  complement the script tests. The live workflows exercise GitHub Actions and
  effective GHCR permissions.

The [reusable registry test workflow](../../.github/workflows/tentacle_promotion_registry_tests.yaml)
runs on every canary CI run, before the Tentacle edge build, and before edge
resolution in each scheduled or manual beta run (including no-change runs).
It has read-only repository access and uploads its Robot reports. It also runs
Cephadm fixture unit tests, including the check that beta smoke rejects a
mirror with the wrong digest. A failed preflight stops the edge and beta
publishers before they can write anything.

To run locally with Go, jq, tar and `uv` installed, from the repository root:

```sh
bin=$(mktemp -d)
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/crane@v0.21.5
uv run --no-project --with pyyaml==6.0.3 python test/promotion/check_workflows.py
PATH="$bin:$PATH" uvx --from robotframework==7.5.1 robot \
    --outputdir /tmp/tentacle-release-robot \
    test/promotion/edge.robot test/promotion/tentacle.robot \
    test/robot/tentacle_revision.robot
```

With `actionlint` installed, check the promotion workflow and its reusable jobs:

```sh
actionlint .github/workflows/publish_edge.yaml .github/workflows/promote_beta.yaml \
    .github/workflows/tentacle_promotion_registry_tests.yaml \
    .github/workflows/qualify_beta.yaml \
    .github/workflows/cephadm_feature_smoke.yaml .github/workflows/rook_image_smoke.yaml
```

These checks do not exercise GitHub scheduling and effective token permissions,
GHCR writes, or the live three-node smoke. Use the [Cephadm instructions](../README.md)
for live qualification on a disposable host, and the [promotion runbook](../../docs/publishing-and-promotion.md)
for verifying an authorized promotion.
