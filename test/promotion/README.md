# Squid edge workflow validation

- `edge.robot` exercises the real edge smoke and admission scripts against a
  disposable loopback OCI registry. It checks exact digest and alias updates,
  no admission outputs after failed smoke, stale source commits, missing
  inventory, and partial-write recovery. Docker and GitHub releases are
  simulated; registry reads and writes are real and local.
- [`squid_revision.robot`](../robot/squid_revision.robot) checks version
  parsing and that the allocator refuses existing tags and uncertain registry
  responses.
- `check_workflows.py` checks workflow triggers, dependencies, permissions,
  and digest handoff using parsed YAML. It doesn't execute GitHub Actions or
  verify effective token permissions in GHCR.

The [reusable validation workflow](../../.github/workflows/squid_edge_registry_tests.yaml)
runs on PRs and before the Squid edge build. It has read-only repository
access and uploads Robot reports. A failed edge preflight stops publishing.

With Go, tar and `uv` installed, run from the repository root:

```sh
bin=$(mktemp -d)
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/crane@v0.21.5
uv run --no-project --with pyyaml==6.0.3 python test/promotion/check_workflows.py
PATH="$bin:$PATH" uvx --from robotframework==7.5.1 robot \
    --outputdir /tmp/squid-edge-robot \
    test/promotion/edge.robot test/robot/squid_revision.robot
```

```sh
actionlint .github/workflows/{publish_edge,squid_edge_registry_tests}.yaml
```

See the [edge runbook](../../docs/publishing-and-promotion.md) for rollout
and recovery. These tests do not write to GHCR or provision clusters.
