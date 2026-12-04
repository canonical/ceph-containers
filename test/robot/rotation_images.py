"""Registry image selection and platform pinning for upgrade validation."""
import json
import re

from cephadm_fixture import pinned_reference


CANONICAL = "ghcr.io/canonical/ceph"
UPSTREAM = "quay.io/ceph/ceph"
SERIES = {17: "quincy", 18: "reef", 19: "squid", 20: "tentacle",
          21: "umbrella"}
POINT = r"([0-9]+)\.([0-9]+)\.([0-9]+)"


def point_release(value, *, exact=False):
    suffix = "" if exact else r"(?:[+._~-][A-Za-z0-9+._~-]+)?"
    match = re.fullmatch(POINT + suffix, value or "")
    return tuple(map(int, match.groups())) if match else None


def baseline_reference(target_version, tags, alias_version=None):
    """Use upstream only when the canonical repository has no stable tag."""
    target = point_release(target_version)
    if target is None or target[0] not in SERIES:
        raise RuntimeError("Cannot determine candidate series; set from_image")
    alias = SERIES[target[0]]
    stable = [(version, tag) for tag in tags
              if (version := point_release(tag.removeprefix("v"), exact=True))
              and version[:2] == target[:2]]
    if alias in tags:
        version = point_release(alias_version)
        if version is None or version[:2] != target[:2]:
            raise RuntimeError(f"Unexpected version on Canonical {alias}; "
                               "set from_image explicitly")
        stable.append((version, alias))
    if stable:
        older = [(v, t) for v, t in stable if v < target]
        if not older:
            raise RuntimeError("No older point release among Canonical stable "
                               "images; set from_image explicitly")
        _, tag = max(older)
        return f"{CANONICAL}:{tag}", "canonical-stable"
    major, minor, patch = target
    if not patch:
        raise RuntimeError("No previous point release in this series; "
                           "set from_image explicitly")
    ref = f"{UPSTREAM}:v{major}.{minor}.{patch - 1}"
    return ref, "upstream-previous-point"


def platform_digest(manifest, original):
    if "manifests" not in manifest:
        return original
    digests = {entry["digest"] for entry in manifest["manifests"]
               if (entry.get("platform") or {}).get("architecture") == "amd64"
               and (entry.get("platform") or {}).get("os") == "linux"}
    if len(digests) != 1:
        raise RuntimeError("Expected one Linux/AMD64 manifest in image index")
    return digests.pop()


def resolve_upgrade_image(cluster):
    """Resolve tag/index to one Linux/AMD64 manifest before copying it."""
    source = cluster.resolve_source()
    raw = cluster.cmd.run(["rockcraft.skopeo", "inspect", "--retry-times", "3",
                           "--raw", source])
    digest = platform_digest(json.loads(raw), source.rsplit("@", 1)[1])
    repository = source.removeprefix("docker://").split("@", 1)[0]
    pinned = pinned_reference(repository + "@" + digest, digest)
    cluster.source_metadata["source_image"] = pinned
    if not cluster.source_metadata.get("source_version"):
        reference = cluster.requested_image.split("@", 1)[0].rsplit("/", 1)[-1]
        _, separator, tag = reference.partition(":")
        if separator and point_release(tag.removeprefix("v"), exact=True):
            cluster.source_metadata["source_version"] = tag.removeprefix("v")
    return f"docker://{pinned}"
