# Release workflow validation

- `admission.robot` checks that a later skipped rerun cannot hide the
  successful Tentacle or Squid publication. It rejects ambiguous job history.
- `quincy.robot` checks partial retries, including jobs that GitHub copies
  under new IDs. It also checks artifact identity, duplicate receipts
  and ordering when historical inventory has expired.
- `cephadm_image.robot` runs the live suite's source and mirror checks on
  synthetic records, including a changed registry or local ROCK manifest
  and an incorrect platform.
- `evidence.robot` runs the qualification recorder and gate with simulated
  client results. It checks the artifact IDs and producing attempts on a
  partial rerun and rejects missing or invalid report references.
- `cephadm_health.robot` runs the same final health check as the LXD suite.
  It covers clock convergence, persistent warnings, unexpected errors,
  archived reports, unuploaded crash files and missing evidence.
- `edge.robot` exercises the edge smoke and admission scripts against a real
  loopback registry. It verifies that Docker receives the staged digest and
  failed smoke emits no admission outputs. It also checks the exact aliases
  and receipt, stale source commits, missing inventory, and partial-write
  recovery. Docker and GitHub release operations are simulated.
- `tentacle.robot` runs the beta resolver and writer against a real loopback
  registry. It checks the exact tested digest and beta aliases, failed smoke,
  no-change, stale runs, partial-write retry, and invalid provenance, platform
  or registry state. GitHub records and smoke results are simulated.
- `../robot/tentacle_revision.robot` checks version parsing and that the edge
  allocator refuses existing tags and uncertain registry responses.
- [Rook smoke fixtures](../robot/rook_smoke.md) exercise manifest checks,
  deployment, cluster membership and RADOS readback without a live cluster.
- `workflows.robot` checks workflow triggers, dependencies, permissions and
  digest handoff using parsed YAML. This complements the script tests; it does
  not execute GitHub Actions or verify effective permissions in GHCR.

The [reusable registry test workflow](../../.github/workflows/tentacle_promotion_registry_tests.yaml)
runs on every canary CI run, before the Tentacle edge build, and before edge
resolution in each scheduled or manual beta run (including no-change runs).
It has read-only repository access and uploads its Robot reports. It also runs
Cephadm fixture unit tests, including the check that beta smoke rejects a
mirror with the wrong digest. A failed preflight stops the edge and beta
publishers before they can write anything.

## Run locally

Run the same Robot Framework suites as CI from the repository root. Install
Bash, Git, `jq`, tar and `uv`. With Go installed, the following commands put
the pinned `crane` binary in a temporary directory. You can skip this step
if `crane` v0.21.5 is already on your path.

```sh
bin=$(mktemp -d)
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/crane@v0.21.5
export PATH="$bin:$PATH"
```

The suites use a temporary loopback registry. They need no GitHub token,
Docker daemon, Ceph cluster or write access to GHCR.

```sh
results=$(mktemp -d)
test/promotion/run.sh --outputdir "$results"
```

Open `report.html` or `log.html` in the printed directory. Robot also writes
`output.xml` for CI. Use `--dryrun` to check keyword bindings or filter a
scenario by name, for example with
`test/promotion/run.sh --outputdir "$results" --test 'Missing Inventory Does Not Publish'`.

With `actionlint` installed, check the promotion workflow and its reusable jobs:

```sh
actionlint .github/workflows/publish_edge.yaml .github/workflows/promote_tentacle_beta.yaml \
    .github/workflows/tentacle_promotion_registry_tests.yaml \
    .github/workflows/cephadm_feature_smoke.yaml
```

These checks do not exercise GitHub scheduling and effective token permissions,
GHCR writes, or the live three-node smoke. Use the [Cephadm instructions](../README.md)
for live qualification on a disposable host, and the [promotion runbook](../../docs/publishing-and-promotion.md)
for verifying an authorized pilot run.
