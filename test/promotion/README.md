# Tentacle promotion rehearsal

`tentacle.robot` exercises tag movement on a real, disposable loopback registry.
It creates two tiny distinct OCI images without Docker, Ceph or a registry login.
The assertions read the manifests back from the registry. They cover edge moving
while beta tests an earlier digest and digest equality for a no-change decision;
they do not exercise scheduling, a production writer, or real Ceph workloads.

With Go, tar, and `uv` installed, from the repository root:

```sh
bin=$(mktemp -d)
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/crane@v0.21.5
GOBIN="$bin" go install github.com/google/go-containerregistry/cmd/registry@v0.21.5
PATH="$bin:$PATH" uvx --from robotframework==7.5.1 robot --outputdir /tmp/tentacle-robot test/promotion/tentacle.robot
```

The separate `tentacle_beta_shadow.yaml` workflow is a manual, read-only
integration rehearsal: it resolves public `tentacle-edge` once and passes the
pinned reference to the reusable three-node Cephadm Robot workflow from PR #104.
A green `qualify` job is beta functionality evidence for the digest in the run
summary, **not** publication of `tentacle-beta`. No fake verifier can award a
public tag. Enable scheduled promotion only after edge produces trusted revision
records, the stable writer policy is settled, and a real LXD run passes.
