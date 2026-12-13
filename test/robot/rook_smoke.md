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
    --outputdir "$out/dryrun" test/robot/{rook_smoke,collector_policy}.robot
```

Run the positive and negative cases using local `crane` and `kubectl`
stand-ins. They exercise the same two Robot invocations as CI on all three
release lines. They exercise delayed deployment creation, operator
availability, version mismatches, health convergence, crash handling and RADOS
readback. The shared release CI preflight runs this suite through
`test/promotion/run.sh`. To run just the Rook cases:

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

## Disposable cluster setup

Beta tests a fresh cluster on one manifest. There is no upgrade in this
suite. Its Rook checks cover cluster membership, daemon identity, crashes,
health and RADOS. Cephadm tests the Prometheus manager endpoint separately.

For Tentacle, leave the exporter enabled on its default port 9926. After
RADOS readback, the suite verifies the ready exporter's image digest and
queries its local metrics endpoint. Both OSD socket gauges must be up.
The report directory contains the observed image and gauges in
`exporter.json`. This covers the exporter itself. It does not deploy a
Prometheus server or test scraping from a remote client.

On Squid set `spec.monitoring.metricsDisabled: true` in the CephCluster
**before** creation. The Noble image has no `ceph-exporter` executable.
Setting `monitoring.enabled: false` alone still creates the exporter Pod.
This profile excludes the Rook metrics stack. The live suite rejects an
unexpected exporter Deployment or a missing opt-out. Keep the crash
collector enabled on every line.

### Tentacle and Squid on Kubernetes 1.35

The stock Rook collector starts as 167:167. The Ubuntu `ceph` account
and crash directories use 64045:64045. For these disposable clusters
use the built-in [Kubernetes 1.35 admission API](https://v1-35.docs.kubernetes.io/docs/reference/access-authn-authz/mutating-admission-policy/).
Use a fresh Linux VM, Docker, Minikube v1.38.1 and kubectl v1.35.0.
The selected context must be an isolated single-node Minikube cluster
that you administer. The setup creates cluster-scoped policy objects and
uses server-side Pod dry runs under both your identity and the ReplicaSet
controller identity. Do not run it on a shared cluster.

```sh
minikube start --driver=docker --kubernetes-version=v1.35.0 --cpus=2 --memory=6g \
  --extra-config=apiserver.feature-gates=MutatingAdmissionPolicy=true \
  --extra-config=apiserver.runtime-config=admissionregistration.k8s.io/v1beta1=true
```

Create the Rook namespace, CRDs and RBAC from the release selected by
preflight. Before installing the operator, use the same setup command as CI.

```sh
kubectl config current-context
test/robot/setup-rook-collector "$evidence"
```

The policy applies only to newly created ReplicaSet collector Pods in
the opted-in `rook-ceph` namespace that match the pinned image, labels,
container and command. It changes only the explicit 167:167 pair.
Validation rejects an unexpected identity. Rook retains control of the
Deployment and init containers. No change is made to the ROCK, ownership
on existing volumes or permissions on the host. Keep `collector.yaml`
and the Robot reports in `collector-unlabelled/` and `collector-policy/`
under the evidence directory. Destroy the disposable cluster after use.

### Historical Quincy fixture on Kubernetes 1.28

Kubernetes v1.28.15 lacks the native mutation API. This disposable
fixture runs a temporary admission webhook for the same two fields.
It tests compatibility with Rook v1.12.8. This combination is outside
current upstream support. The webhook is a test fixture and has no
production deployment instructions.

Use the same prerequisites as above with kubectl v1.28.15 and a fresh
default Minikube profile on a dedicated Linux VM. Use the Docker driver
and the Minikube v1.38.1 node image with Python 3, OpenSSL and timeout.
The local account needs Docker access. The renderer uses PyYAML via uv.

```sh
sudo modprobe nbd
sudo modprobe rbd
osds=$(mktemp -d)
devices=()
for i in 1 2; do
    truncate -s 6G "$osds/disk-$i.img"
    devices+=("$(sudo losetup --find --show "$osds/disk-$i.img")")
done
export ROOK_CEPH_DEVICES="${devices[0]},${devices[1]}" ALLOW_LOOP_DEVICES=true
minikube start --driver=docker --kubernetes-version=v1.28.15 --cpus=2 --memory=6g
for device in "${devices[@]}"; do
    docker exec minikube test -b "$device" &&
        test "$(stat -c '%t:%T' "$device")" = "$(docker exec minikube stat -c '%t:%T' "$device")" || exit 1
done
# Create the Quincy Rook CRDs, namespace and RBAC as in the CI workflow.
test/robot/setup-rook-collector "$evidence"
```

The helper checks the node version, profile and boot ID. It starts an
unprivileged process on a random loopback port inside Minikube. The
webhook receives no Kubernetes credentials. Its ephemeral TLS key stays
inside the node. Kubernetes selects Pod requests using the same namespace,
owner, controller, command and image conditions as the 1.35 fixture.
The validating webhook rejects an unexpected identity. Keep both hooks
running during the test and retain the same Robot admission reports as
above. The listener expires after 45 minutes. A remaining configuration
will deny new matching Pods after expiry. Destroy the disposable profile
as soon as the test is complete and discard its VM along with both test disks.

## Live cluster

Use a disposable single-node cluster provisioned with the versions and image
from the successful preflight above. CI uses the existing Minikube setup and
two new loopback OSDs. The suite expects namespace `rook-ceph`, CephCluster
`my-cluster`, CephBlockPool `replicapool` and the canary's monitor, manager,
two OSD deployments, toolbox and one crash collector. Set
`spec.crashCollector.disable` to `false` in the test manifest. The upstream
test manifests disable the collector, which can leave the cluster crash
list empty even when the node has crash files. Provisioning CI requires root on
its disposable runner. Use the release-matched `kubectl` for provisioning and
validation. The preflight record selects v1.28.15 for Quincy and v1.35.0 for
Squid and Tentacle. The local context needs permission to read and watch
resources and exec into the operator, toolbox and crash collector. The toolbox needs read
access to Ceph status and crash reports and read/write access to `replicapool`.
[CI provisioning steps](../../.github/workflows/rook_image_smoke.yaml)

On linux/amd64, use the Kubernetes version selected by preflight to download
and verify the client before deploying the cluster.
[Kubernetes installation instructions](https://kubernetes.io/docs/tasks/tools/install-kubectl-linux/)

```sh
kubernetes=$(jq -er '.kubernetes' "$evidence/preflight.json")
kubectl_bin=$(mktemp -d)
url="https://dl.k8s.io/release/$kubernetes/bin/linux/amd64/kubectl"
curl -fsSL "$url" -o "$kubectl_bin/kubectl" &&
    curl -fsSL "$url.sha256" -o "$kubectl_bin/kubectl.sha256" &&
    printf '%s  %s\n' "$(cat "$kubectl_bin/kubectl.sha256")" "$kubectl_bin/kubectl" |
    sha256sum --check &&
    chmod +x "$kubectl_bin/kubectl" &&
    export PATH="$kubectl_bin:$PATH"
```

Confirm the current Kubernetes context and reuse the exact preflight inputs
and evidence directory. The live phase records and verifies the actual client
and server versions. It requires the operator rollout and one available
operator running the expected image and `rook version`. Before and after I/O,
it gives Ceph a four-minute convergence window to reach a healthy cluster
with one monitor, one available manager, two up/in OSDs and the expected Ceph
build. Only `PG_AVAILABILITY` and `PG_DEGRADED` warnings can clear during this
window. The four CephX compatibility mutes configured by Rook are recognized
by ID and retained in the evidence. An active CephX warning, an unexpected
mute or warning, a crash report or a daemon container restart fails the
suite. The collector must run the pinned image. Robot checks both
`ceph crash ls` and the collector's local crash directory before and after
I/O. Robot runs a read-only Python 3 probe as the collector. The collector
must be non-root and able to read, write and traverse both the crash directory
and its `posted` subdirectory. Moving a submitted report needs access to both.
The `crash-collector-*.json` records retain the pod identity, runtime image,
process and image account IDs, and directory permissions even when access
fails. The local crash count is present only after a successful scan.
The RADOS case verifies every byte of a uniquely named
`qualification-*` object, which stays in the disposable pool.

```sh
kubectl config current-context
kubectl version -o json
uvx --from robotframework==7.5.1 robot --include live --exitonfailure \
    --variable "LINE:$line" --variable "IMAGE:$image" --variable "EVIDENCE:$evidence" \
    --outputdir "$evidence/live" test/robot/rook_smoke.robot
```

Each invocation produces `output.xml`, `log.html` and `report.html` in its
output directory. The CI artifact `rook-image-smoke-<run_id>-<attempt>`
contains the reports for phases that ran, the verified version, preflight
record, actual Kubernetes versions, runtime image IDs, the running operator
version, Ceph health and crash evidence, daemon versions and job outcome.
