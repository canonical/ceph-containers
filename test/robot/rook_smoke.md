# Rook image qualification

Run these commands from the repository root with Python 3.10+ and `uv`.
The Rook suite accepts a release line and a single canonical GHCR linux/amd64
manifest reference of the form `ghcr.io/canonical/ceph@sha256:<64 hex digits>`.
It gets the Ceph version range and the Rook and Kubernetes versions for
Tentacle, Squid or Quincy from [the release policy](../../scripts/ceph_release.py).

## Dry run and local fixtures

Check the live suite's syntax and keyword resolution without a cluster or
registry credentials.

```sh
out=$(mktemp -d)
uvx --from robotframework==7.5.1 robot --dryrun \
    --outputdir "$out/dryrun" test/robot/rook_smoke.robot
```

Run the positive and negative cases using local `crane` and `kubectl`
stand-ins. They exercise the same two Robot invocations as CI on all three
release lines. They simulate manifest, deployment, membership, daemon-version
and RADOS readback mismatches. The shared release CI preflight runs this suite
through `test/promotion/run.sh`. To run just the Rook cases:

```sh
uvx --from robotframework==7.5.1 robot \
    --outputdir "$out/fixtures" test/robot/rook_smoke_mock.robot
```

## Registry preflight

Install `crane` (CI uses v0.21.5) and allow read access to GHCR. Supply the
admitted image and its release line from the qualification run. To obtain that
pair locally using the repository resolver, install `jq` and authenticate
`gh` with read access to the repository and its Actions runs.

```sh
line=tentacle
image=$(python3 scripts/ceph_release.py "$line" | jq -er '.image')
evidence=$(mktemp -d)
uvx --from robotframework==7.5.1 robot --include preflight \
    --variable "LINE:$line" --variable "IMAGE:$image" --variable "EVIDENCE:$evidence" \
    --outputdir "$evidence/preflight" test/robot/rook_smoke.robot
cat "$evidence/preflight.json"
```

Preflight verifies the manifest bytes, media type, OS, architecture and Ceph
labels before CI provisions any cluster. Its record binds the image and line
to the approved Ceph, Rook and Kubernetes versions.

## Live cluster

Use a disposable single-node cluster provisioned with the versions and image
from the successful preflight above. CI uses the existing Minikube setup and
two new loopback OSDs. The suite expects namespace `rook-ceph`, CephCluster
`my-cluster`, CephBlockPool `replicapool` and the canary's monitor, manager,
two OSD deployments and toolbox. Provisioning the CI fixture requires root on
its disposable runner. The validation needs `kubectl` configured for this
cluster with permission to read and watch resources and exec into the toolbox.
The toolbox needs read/write access to `replicapool`.
[CI provisioning steps](../../.github/workflows/rook_image_smoke.yaml)

Confirm the current Kubernetes context and reuse the exact preflight inputs
and evidence directory. The live phase checks the requested and running
images, health, quorum, available manager and both up/in OSDs. It waits for
one monitor, one manager and both OSDs to report the same expected Ceph
build before I/O. It then writes a uniquely named `qualification-*` object and checks
every byte on readback. The object stays in the disposable pool.

```sh
kubectl config current-context
uvx --from robotframework==7.5.1 robot --include live --exitonfailure \
    --variable "LINE:$line" --variable "IMAGE:$image" --variable "EVIDENCE:$evidence" \
    --outputdir "$evidence/live" test/robot/rook_smoke.robot
```

Each invocation produces `output.xml`, `log.html` and `report.html` in its
output directory. The CI artifact `rook-image-smoke-<run_id>-<attempt>`
contains the reports for phases that ran, the verified version, preflight
record, runtime image IDs, Ceph status, daemon versions and job outcome.
