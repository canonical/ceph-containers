# Candidate qualification

Run [the same Robot suite](candidate.robot) locally or select **Qualify Ceph
Beta for Candidate** on `main`. Select one release and supply the run ID and
attempt of the [Beta workflow](../../.github/workflows/promote_beta.yaml)
that published its current digest. The manual workflow has read access
only. It never changes tags.

The resolver verifies the release's publish job, publication archive, linked
qualification and both client reports. Retries can use earlier reports from
the same run. A rehearsal, the old Tentacle pilot and a run that skipped
publication cannot supply this proof. Use the original publication if the
latest run found no changes.

## Run on one disposable Ubuntu amd64 host

Allow about 4½ hours before any upgrade. Use the [Beta prerequisites](../../docs/publishing-and-promotion.md#run-the-two-tests-locally)
for **both** clients, including KVM, Minikube, libvirt, LXD, Rockcraft,
passwordless sudo and registry read access. Install Python 3.10 or newer,
uv, crane v0.21.5 and the GitHub CLI. Authenticate `gh` with Actions read
access to `canonical/ceph-containers`. Run as a normal user from the repo
root. Set `BETA_RUN` and `ATTEMPT` to the publication numbers. The live
runner rejects inherited `ROBOT_OPTIONS` to prevent accidental dry runs.

```sh
set -e
out=$(mktemp -d)
echo "$out"
python3 -B scripts/candidate.py tentacle "${BETA_RUN:?}" "${ATTEMPT:?}" "$out/inputs.json"
uv run --no-project --with-requirements test/robot/requirements-cephadm-smoke.txt \
  python -B test/robot/run_candidate.py "$out"
```

1. Rook runs on three Kubernetes VMs. The runner removes them and checks
   that the domains and disk directory are gone before it starts Cephadm.
2. Cephadm runs on three fresh LXD VMs. Both tests use the same Beta digest.
   Each runs for two hours once healthy. Every five minutes, including the
   start and end, check cluster identity, health, quorum, running images,
   storage and crashes. Read the original and previous objects. Write a
   fresh object and compare the bytes.
3. If available, start a new Cephadm cluster on same-series Stable, write
   data, upgrade to Beta and check old and new data. Check `<line>-stable`
   and `<line>-stable-amd64`. Skip only when both are absent or Stable
   already matches Beta. Lookup errors, conflicting tags, a newer Stable
   point release or a different series fail qualification.

A failed test or cleanup stops the run. Check `qualification.json` for the
inputs, phase results, cluster IDs, elapsed times and sample counts.
A pass requires 25 healthy samples for each soak and one readback on the
upgraded cluster when applicable. Each phase has `report.html`, `log.html`,
`output.xml` and diagnostics. Successful probes append to `samples.jsonl`.
CI uploads the directory as `<line>-candidate-<run>-<attempt>`.

## Check without VMs

The dry run checks syntax and keywords. The offline scenarios exercise
publication retries, rejected inputs, timing, data loss and cleanup.

```sh
uvx --from robotframework==7.5.1 robot --dryrun --outputdir "$(mktemp -d)" test/robot/candidate.robot
test/promotion/run.sh --suite candidate --suite workflows --outputdir "$(mktemp -d)"
```
