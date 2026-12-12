# Squid edge publishing

`stable/squid` owns only `squid-edge-amd64` and `squid-edge`. It builds Squid
19.2.3 for `linux/amd64` from the Noble archive. The recipe and version policy
are unchanged. This branch no longer publishes legacy version-tag releases
or PR-labeled hotfixes. Beta promotion and its schedule are outside this
change; neither edge publication nor PR CI changes beta, `squid`, `latest`,
`dev-edge`, or another release line.

On a push to `stable/squid`, or a manual edge dispatch targeting that branch,
GitHub Actions runs the same read-only regression job as PR CI. If the job
fails, the edge build and registry writes do not start. The publisher builds
once, stages a timestamped revision, smoke-tests its registry digest, and
collects inventory from that digest. A staged revision by itself is not proof
of edge admission.

Admission rechecks the tip of `stable/squid` and the staged digest, uploads
inventory to a draft receipt, and moves the two edge aliases to the tested
manifest. It reads back each alias before passing the receipt to the final job.
That job publishes the GitHub prerelease with `--latest=false`.

GHCR cannot update tags atomically. If the edge aliases split during a write,
retry the failed admission job while the same commit is still the tip of
`stable/squid`. If only release receipt publication failed, rerun that job
instead of rebuilding the image. Do not delete a manifest to remove an alias;
other tags may still reference it.

See [local validation](../test/promotion/README.md) for the disposable-registry
checks. They do not dispatch Actions or use production registry credentials.

## Manual Squid beta qualification

Select **Canary image testing** and enable `qualify_squid_beta` to test one
admitted public image. This manual mode needs only Actions and contents read
access. It samples both Squid edge aliases, verifies the published inventory
receipt, the release tag's commit and the successful `publish_receipt` job
in the canonical `stable/squid` edge run, then checks the revision and raw
manifest by digest. The image must be a single `linux/amd64` manifest labeled
`ceph=True` and `19.2.3`. Both smoke jobs receive the same digest reference.
The qualification outputs are Actions artifacts and a run summary.

The Cephadm suite uses three Noble guests, copies the public manifest into a
disposable registry with digest preservation, and verifies the running daemon
digests. All ten Robot scenarios and teardown must pass. The Rook smoke uses
the Squid canary's Minikube v1.38.1, Kubernetes v1.35.0 and Rook v1.19.11.
It installs that release's separate CSI operator manifest, verifies the
running monitor, manager, two OSDs and toolbox against the public digest,
checks Ceph membership and version, and reads back a RADOS write. Rook
v1.19.11 supports Squid v19.2.0 and newer and Kubernetes v1.30–v1.35.
Rook limits upstream image support to official Ceph images. Canonical
qualifies its own ROCK with this version pairing.
[Tagged Ceph policy](https://github.com/rook/rook/blob/v1.19.11/Documentation/Upgrade/ceph-upgrade.md#supported-versions)
and [Kubernetes prerequisites](https://github.com/rook/rook/blob/v1.19.11/Documentation/Getting-Started/Prerequisites/prerequisites.md).

The Dec 9 admission for `19.2.3-amd64-20261209T221411219Z` recorded
`sha256:3aefb6e7eb4bbf8e9f6e3a9650a311e76504d1f2b4804cfdfcd581d4136d8f35`.
Cephadm run 48780660907, attempt 2, passed all ten scenarios on that manifest
using fixture commit `b921e01`. Each qualification runs both clients again.
[Squid receipt](https://github.com/canonical/ceph-containers/releases/tag/rock/squid/19.2.3/amd64/20261209T221411219Z)
and [Cephadm results](https://github.com/canonical/ceph-containers/actions/runs/48780660907/attempts/2).

### Pre-merge and stable-branch rehearsal

Run the [disposable edge suite](../test/promotion/README.md) and these checks
from the candidate checkout. The last command uses the pinned `crane` from
the edge suite and an authenticated `gh` to resolve the current public receipt.

```bash
python3 -m unittest discover -s test/unit -v
uv run --no-project --with pyyaml==6.0.3 python test/promotion/check_workflows.py
uvx --with tox-uv tox -e cephadm-smoke-dryrun
actionlint .github/workflows/{build_and_test,qualify_squid_beta,cephadm_feature_smoke,rook_image_smoke}.yaml
PATH="$bin:$PATH" python3 test/scripts/squid_edge.py
```

For the live pre-merge run, the candidate ref must be available in
`canonical/ceph-containers`. Dispatch the already registered canary workflow
at that ref. The flag selects qualification only, bypassing the ROCK build
and its canaries. This entry point also works after merge by setting
`ref=stable/squid`. The Cephadm job uses
`self-hosted-linux-amd64-noble-large` and Rook uses a hosted Jammy runner.

```bash
repo=canonical/ceph-containers
ref=ceph-2170-squid-qualification
gh workflow run build_and_test.yaml --repo "$repo" --ref "$ref" -f qualify_squid_beta=true
```

Set `run_id` to the numeric ID from the returned run URL. Download the
evidence even when a job fails. For a successful first attempt, check the
recorded image against both clients' diagnostics.

```bash
gh run watch "$run_id" --repo "$repo" --exit-status
attempt=$(gh run view "$run_id" --repo "$repo" --json attempt --jq .attempt)
out="squid-qualification-$run_id-$attempt"
gh run download "$run_id" --repo "$repo" -n "squid-beta-qualification-$run_id-$attempt" --dir "$out"
jq -e 'all(.results[]; . == "success")' "$out/qualification.json"
jq '{subject, results, run, workflow_sha}' "$out/qualification.json"
image=$(jq -er .subject.image "$out/qualification.json")
gh run download "$run_id" --repo "$repo" -n "cephadm-feature-smoke-$run_id-$attempt" --dir "$out/cephadm"
gh run download "$run_id" --repo "$repo" -n "rook-image-smoke-$run_id-$attempt" --dir "$out/rook"
jq -e --arg image "$image" '.source_image == $image and .manifest_digest == ($image | split("@")[1])' "$out/cephadm/candidate.json"
jq -e --arg image "$image" '.image == $image and .rook == "v1.19.11" and .result == "success"' "$out/rook/outcome.json"
jq -e --arg image "$image" 'length == 5 and all(.[]; .image == $image and (.imageID | ltrimstr("docker-pullable://")) == $image)' "$out/rook/running-images.json"
```

Check `workflow_sha` against the reviewed commit. To claim coverage for the
Dec 9 admission specifically, verify the expected subject as well.

```bash
jq -e '.subject.edge_run == "48415973105" and .subject.digest == "sha256:3aefb6e7eb4bbf8e9f6e3a9650a311e76504d1f2b4804cfdfcd581d4136d8f35"' "$out/qualification.json"
```

A failed resolution skips both smokes. A failed smoke keeps
its diagnostics and the other job's result. Use `gh run rerun "$run_id"
--repo "$repo" --failed` to retry failed jobs, and take diagnostics for a
reused successful job from the attempt that ran it. A new dispatch or rerun
of the resolver samples edge again. Qualification makes no public tag or
release changes and requires no Beta alias to exist.
