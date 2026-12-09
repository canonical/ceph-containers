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
