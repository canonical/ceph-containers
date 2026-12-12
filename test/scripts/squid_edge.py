"""Resolve the public Squid edge aliases to one authenticated admission."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote


GITHUB_REPO = "canonical/ceph-containers"
IMAGE_REPO = "ghcr.io/canonical/ceph"
VERSION = "19.2.3"
STAMP = r"[0-9]{8}T[0-9]{9}Z"
DIGEST = r"sha256:[0-9a-f]{64}"
IMAGE = re.compile(rf"{re.escape(IMAGE_REPO)}@({DIGEST})")
TAG_PREFIX = f"rock/squid/{VERSION}/amd64/"
TAG = re.compile(re.escape(TAG_PREFIX) + STAMP)
RECEIPT = re.compile(
    rf"Image revision: `{re.escape(IMAGE_REPO)}:"
    rf"(?P<revision>{re.escape(VERSION)}-amd64-(?P<stamp>{STAMP}))`\n\n"
    rf"Pull by digest: `{re.escape(IMAGE_REPO)}@(?P<digest>{DIGEST})`\n\n"
    r"Source: `(?P<source>[0-9a-f]{40})` · \[Qualification run\]"
    rf"\(https://github\.com/{GITHUB_REPO}/actions/runs/"
    r"(?P<edge_run>[1-9][0-9]*)\)(?:\n|$)"
)
MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}


def github(path, paginate=False):
    flags = ("--paginate", "--slurp") if paginate else ()
    return json.loads(subprocess.check_output(
        ["gh", "api", *flags, f"repos/{GITHUB_REPO}/{path}"], timeout=60))


def manifest(image):
    raw = subprocess.check_output(["crane", "manifest", image], timeout=60)
    if json.loads(raw).get("mediaType") not in MANIFEST_TYPES:
        raise ValueError(f"expected a single image manifest for {image}")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def check_image(image):
    match = IMAGE.fullmatch(image)
    if not match:
        raise ValueError("expected ghcr.io/canonical/ceph@sha256:<64 hex>")
    if manifest(image) != match[1]:
        raise ValueError("manifest bytes differ from the input digest")
    config = json.loads(subprocess.check_output(
        ["crane", "config", image], timeout=60))
    labels = config.get("config", {}).get("Labels") or {}
    if (config.get("os") != "linux" or config.get("architecture") != "amd64"
            or labels.get("ceph") != "True"
            or labels.get("org.opencontainers.image.version") != VERSION):
        raise ValueError(f"expected a linux/amd64 Squid {VERSION} Ceph image")
    return VERSION


def find_receipt(digest):
    pages = github("releases?per_page=100", paginate=True)
    candidates = [
        release for page in pages for release in page
        if TAG.fullmatch(release.get("tag_name") or "") and
        f"\nPull by digest: `{IMAGE_REPO}@{digest}`\n" in
        (release.get("body") or "")
    ]
    if not candidates:
        raise ValueError(f"no Squid inventory receipt for {digest}")
    # Identical manifests can have multiple published build revisions.
    return min(candidates, key=lambda r: r.get("published_at") or "")


def authenticate(release, digest):
    match = RECEIPT.match(release.get("body") or "")
    assets = {a["name"] for a in release["assets"] if a["size"] > 0}
    if (not match or match["digest"] != digest or
            release["tag_name"] != TAG_PREFIX + match["stamp"] or
            release.get("draft") is not False or
            release.get("prerelease") is not True or
            not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T"
                             r"[0-9]{2}:[0-9]{2}:[0-9]{2}Z",
                             release.get("published_at") or "") or
            release.get("author", {}).get("login") != "github-actions[bot]" or
            release.get("target_commitish") != match["source"] or
            not {"sbom.spdx.json", "packages.tsv", "kubectl.txt"} <= assets):
        raise ValueError("invalid or withdrawn Squid inventory receipt")

    run = github(f"actions/runs/{match['edge_run']}")
    if (str(run.get("id")) != match["edge_run"] or
            run.get("path") != ".github/workflows/publish_edge.yaml" or
            run.get("head_branch") != "stable/squid" or
            run.get("head_sha") != match["source"] or
            run.get("event") not in {"push", "workflow_dispatch"} or
            run.get("conclusion") != "success" or
            run.get("head_repository", {}).get("full_name") != GITHUB_REPO or
            run.get("repository", {}).get("full_name") != GITHUB_REPO):
        raise ValueError("untrusted Squid edge workflow run")
    # A stale source tip exits the admission job successfully and skips
    # publish_receipt. The overall run conclusion alone cannot prove admission.
    pages = github(f"actions/runs/{match['edge_run']}/jobs?per_page=100",
                   paginate=True)
    if not any(job["name"] == "publish_receipt" and
               job["conclusion"] == "success"
               for page in pages for job in page["jobs"]):
        raise ValueError("edge run did not publish an inventory receipt")
    tag = release["tag_name"]
    obj = github(f"git/ref/tags/{quote(tag, safe='')}")["object"]
    if obj.get("type") != "commit" or obj.get("sha") != match["source"]:
        raise ValueError("inventory tag does not point to the recorded source")
    return {key: match[key] for key in ("revision", "source", "edge_run")}


def resolve():
    digest = manifest(f"{IMAGE_REPO}:squid-edge-amd64")
    if manifest(f"{IMAGE_REPO}:squid-edge") != digest:
        raise ValueError("Squid edge aliases disagree")
    release = find_receipt(digest)
    subject = authenticate(release, digest)
    if manifest(f"{IMAGE_REPO}:{subject['revision']}") != digest:
        raise ValueError("revision no longer matches the admitted digest")
    image = f"{IMAGE_REPO}@{digest}"
    check_image(image)
    return dict(subject, image=image, digest=digest,
                receipt=release["tag_name"])


if __name__ == "__main__":
    try:
        subject = resolve()
        print(json.dumps(subject, indent=2))
        if output := os.getenv("GITHUB_OUTPUT"):
            with Path(output).open("a") as file:
                for key, value in subject.items():
                    print(f"{key}={value}", file=file)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Squid edge resolution failed: {exc}")
