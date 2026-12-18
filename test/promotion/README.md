# Offline release checks

Run from the repository root with Python 3.10 or newer, Go, uv, tar, rsync,
OpenSSL and curl with S3 signing support as in Ubuntu 24.04 (curl 8.5).
CI uses the same Robot entry point. These checks use a disposable loopback
registry and local Actions records. They require no cluster, authentication
or package write permission.

```sh
bin=$(mktemp -d)
out=$(mktemp -d)
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/crane@v0.21.5
PATH="$bin:$PATH" test/promotion/run.sh --outputdir "$out"
python3 -m unittest discover -s test/unit
```

Open `$out/report.html` or `$out/log.html`. The run also writes
`output.xml` for CI. Pass `--suite workflows` for the workflow checks.

- `edge_schedule.robot` simulates scheduled Edge dispatches and checks the
  publication window, branch selection and retries without contacting GitHub.
- `workflows.robot` checks schedule coverage, isolation, permissions and
  the release writer's treatment of failed or stale results and retries.
- `candidate_schedule.robot` covers alternate days, publication discovery
  and skipping unchanged digests. `candidate_publication.robot` checks
  the writer against simulated archives and observes tag changes.
- `candidate.robot` checks [Candidate qualification](../robot/candidate.md),
  including direct Beta deployments, the full soak after a rolling upgrade,
  data loss, daemon restarts and cleanup between clusters.
- `upgrade.robot` runs the Cephadm upgrade keyword for all three releases
  with simulated Ceph and Skopeo responses.
- `soak.robot` checks [multi-day Cephadm migration](../robot/stable_soak.md),
  reservation limits, repeated workloads, artifact collection and board retries.
- `stable_lease.robot` and `stable_host.robot` simulate the weekly controller,
  Testflinger, SSH and host preparation for three releases. Run only those
  cases with `test/promotion/run.sh --suite 'Stable Lease' --suite 'Stable Host' --outputdir "$(mktemp -d)"`.
- `tentacle.robot` exercises the real registry path, including partial
  writes and alias verification. It substitutes GitHub records locally.
- `edge.robot` and `../robot/tentacle_revision.robot` exercise admission
  and the allocation of permanent revision tags.

Run the [two live Beta tests](../../docs/publishing-and-promotion.md#run-the-two-tests-locally)
separately to verify the clusters.
