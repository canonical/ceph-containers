"""Validate the immutable inputs for the Tentacle upgrade fixture."""
import json
import re

from cephadm_fixture import pinned_reference


MANIFEST_TYPES = {
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
}


def upgrade_reference(value):
    name, separator, digest = value.partition("@")
    if not separator or ":" in name.rsplit("/", 1)[-1]:
        raise ValueError("Use a registry/repository@sha256:… reference")
    return pinned_reference(value, digest)


def inspect_upgrade_image(cmd, reference, *, require_label):
    uri = f"docker://{reference}"
    inspect = ["rockcraft.skopeo", "--override-os", "linux", "--override-arch",
               "amd64", "inspect", "--retry-times", "3"]
    manifest = json.loads(cmd.run([*inspect, "--raw", uri]))
    if manifest.get("mediaType") not in MANIFEST_TYPES:
        raise ValueError(f"Use a platform manifest digest: {reference}")
    info = json.loads(cmd.run([*inspect, "--no-tags", uri]))
    if (info.get("Os"), info.get("Architecture")) != ("linux", "amd64"):
        raise ValueError(f"Expected a linux/amd64 image: {reference}")
    if info.get("Digest") != reference.rpartition("@")[2]:
        raise ValueError(f"Registry returned a different digest: {reference}")
    labels = info.get("Labels") or {}
    if require_label and labels.get("ceph") != "True":
        raise ValueError(f"Candidate lacks ceph=True: {reference}")
    return labels


def source_guest(labels):
    version = labels.get("org.opencontainers.image.version") or ""
    series = labels.get("CEPH_REF")
    if version.startswith("19.2.") or (not version and series == "squid"):
        return "ubuntu:24.04"
    if version.startswith("20.2.") or (not version and series == "tentacle"):
        return "ubuntu:26.04"
    raise ValueError("The source image must identify Squid or Tentacle")


def ceph_version(output):
    found = re.search(r"^ceph version (\d+\.\d+\.\d+)\b", output, re.M)
    if not found:
        raise ValueError("Could not read the Ceph version from the image")
    return found[1]


def check_upgrade_path(source_version, target_version):
    source = tuple(map(int, source_version.split(".")))
    target = tuple(map(int, target_version.split(".")))
    if source[:2] not in {(19, 2), (20, 2)} or target[:2] != (20, 2):
        raise ValueError("The fixture covers Squid or Tentacle to Tentacle")
    if target < source:
        raise ValueError("Ceph point-release downgrades are unsupported")
    if source[:2] == (19, 2) and source[2] >= 6 and target < (20, 2, 4):
        raise ValueError("Squid 19.2.6+ requires Tentacle 20.2.4+")
