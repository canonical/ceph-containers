# Workflow validation

Implement all workflow validation tests in Robot Framework. Keep each
scenario in a `.robot` file and run the same suite locally and in CI.
This applies to smoke tests, upgrade and soak tests, and release checks,
including cases where a workflow must refuse to publish.

## Write scenarios that explain the behaviour

Name each test after the expected outcome. Use Robot's native `Given`,
`When` and `Then` prefixes in every scenario, including failure cases.
Use `Given` for the starting state, `When` for the action under test and
`Then` for an observable result. Use `And` for related steps. Keep the
action explicit even when it is expected to fail.

```robotframework
Failed Rook Smoke Leaves Beta Unchanged
    Given Beta points to the previous digest
    And Cephadm passed and Rook failed for the new Edge digest
    When promotion to Beta is attempted
    Then the promotion is rejected
    And Beta still points to the previous digest
```

Keep implementation details in reusable Robot keywords and supporting
libraries. Python unit tests can cover helper functions. Keep workflow
validation scenarios and their assertions in the Robot suite so they can
run without a GitHub Actions runner.

## Make the suite easy to run locally

- Document prerequisites, inputs and a copyable command from the repository
  root alongside the suite. Include any cluster, privilege or registry
  requirements and explain where to find the Robot reports.
- Have CI prepare the environment, invoke the same suite and collect the
  reports. Pass inputs explicitly so local runs can supply them too.
- Provide a dry run for suites that need live infrastructure. A dry run
  checks syntax and keyword resolution. Only a live run tests the cluster.

For example, with `uv` installed, check the
[Cephadm scenarios](test/robot/cephadm_smoke.robot) without starting VMs.

```sh
uvx --with tox-uv tox -e cephadm-smoke-dryrun
```

Use the [promotion guide](test/promotion/README.md) to install the local
prerequisites. Run the registry, workflow and simulated Rook scenarios with
the same command CI uses.

```sh
test/promotion/run.sh --outputdir "$(mktemp -d)"
```

See the [Cephadm guide](test/README.md) and [Beta guide](docs/publishing-and-promotion.md#run-the-two-tests-locally)
for live commands and cluster requirements.
