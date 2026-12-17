#!/usr/bin/env python3
"""Resolve a release from its own authenticated Edge publisher."""

import hashlib
import json
import os
from typing import NamedTuple
import re
import subprocess
import sys
import time
from urllib.parse import quote

import edge_publisher
import quincy_inventory


class Release(NamedTuple):
    branch: str
    version: str
    rook: str
    kubernetes: str
    edge: tuple[str, ...]
    beta: tuple[str, ...]


# Only repository policy chooses tag names, producers and deployment tools.
RELEASES = {
    "tentacle": Release(
        "main",
        r"20\.2\.[1-9][0-9]*",
        "v1.20.11",
        "v1.35.0",
        ("tentacle-edge-amd64", "tentacle-edge"),
        ("tentacle-beta-amd64", "tentacle-beta"),
    ),
    "squid": Release(
        "stable/squid",
        r"19\.2\.3",
        "v1.19.11",
        "v1.35.0",
        ("squid-edge-amd64", "squid-edge"),
        ("squid-beta-amd64", "squid-beta"),
    ),
    "quincy": Release(
        "stable/quincy",
        r"17\.2\.[0-9]+",
        "v1.12.8",
        "v1.35.0",
        ("quincy-edge",),
        ("quincy-beta",),
    ),
}

GITHUB_REPO = edge_publisher.REPO
IMAGE_REPO = "ghcr.io/canonical/ceph"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
REVISION = re.compile(r"([0-9]+\.2\.[0-9]+)-amd64-([0-9]{8}T[0-9]{9}Z)")
SOURCE = re.compile(r"[0-9a-f]{40}")
RECEIPT = re.compile(
    rf"^Image revision: `{re.escape(IMAGE_REPO)}:"
    rf"(?P<revision>{REVISION.pattern})`\n\n"
    rf"Pull by digest: `{re.escape(IMAGE_REPO)}@"
    rf"(?P<digest>{DIGEST.pattern})`\n\n"
    rf"Source: `(?P<source>{SOURCE.pattern})` · \[Qualification run\]"
    rf"\(https://github\.com/{GITHUB_REPO}/actions/runs/"
    r"(?P<edge_run>[1-9][0-9]*)\)$",
    re.MULTILINE,
)
IMAGE_MEDIA_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}


class PromotionError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise PromotionError(message)


def command(*args, missing=None):
    result = subprocess.run(args, capture_output=True, timeout=60, check=False)
    if result.returncode != 0:
        error = result.stderr.decode(errors="replace").strip()
        if missing and missing.fullmatch(error):
            return None
        raise PromotionError(f"{args[0]} {args[1]} failed: {error}")
    return result.stdout


class Registry:
    def __init__(self, repo):
        self.repo = repo

    def manifest(self, ref, optional=False):
        image = f"{self.repo}{'@' if DIGEST.fullmatch(ref) else ':'}{ref}"
        missing = None
        if optional:
            host, repo = self.repo.split("/", 1)
            # With the pinned crane, only this Distribution error denotes an
            # absent manifest. Fail on auth, protocol and transport errors.
            missing = re.compile(
                rf"Error: fetching manifest {re.escape(image)}: GET https?://"
                rf"{re.escape(host)}/v2/{re.escape(repo)}/manifests/"
                rf"{re.escape(ref)}:"
                r" MANIFEST_UNKNOWN: [^\n]+"
            )
        raw = command("crane", "manifest", image, missing=missing)
        if raw is None:
            return None
        return "sha256:" + hashlib.sha256(raw).hexdigest(), json.loads(
            raw
        ).get("mediaType")

    def config(self, digest):
        return json.loads(command("crane", "config", f"{self.repo}@{digest}"))

    def tag(self, digest, alias):
        command("crane", "tag", f"{self.repo}@{digest}", alias)


def github_get(path, paginate=False):
    """Retry timed-out Actions reads at the original GitHub endpoint."""
    flags = ("--paginate", "--slurp") if paginate else ()
    endpoint = f"repos/{GITHUB_REPO}/{path}"
    target = path.partition("?")[0]
    for attempt in range(1, 4):
        try:
            return command("gh", "api", *flags, endpoint)
        except subprocess.TimeoutExpired:
            reason = "request timed out"
        except PromotionError as exc:
            # gh can print a temporary signed download URL on failure.
            if not str(exc).endswith("net/http: TLS handshake timeout"):
                error = re.sub(r'https?://[^"\s]+', '[URL]', str(exc))
                raise PromotionError(error) from None
            reason = "TLS handshake timeout"
        if attempt == 3 or not path.startswith("actions/"):
            raise PromotionError(f"GET {target} failed: {reason}")
        print(f"GET {target} failed: {reason}. Retrying in {attempt}s.",
              file=sys.stderr)
        time.sleep(attempt)


def github(path, paginate=False):
    return json.loads(github_get(path, paginate))


def read_aliases(registry, aliases, optional=False):
    return tuple(
        manifest[0]
        if (manifest := registry.manifest(alias, optional=optional))
        else "absent"
        for alias in aliases
    )


def receipt_tag(revision, line="tentacle"):
    match = REVISION.fullmatch(revision)
    require(
        match and re.fullmatch(RELEASES[line].version, match[1]),
        f"invalid {line} amd64 revision",
    )
    version, stamp = match.groups()
    return f"rock/{line}/{version}/amd64/{stamp}"


def verify_receipt(api, release, digest, line="tentacle", *, inventory=True):
    if line == "quincy":
        receipt = quincy_inventory.verify_receipt(release, digest)
        jobs = quincy_inventory.verify_publisher(api, release, receipt)
        subject = {k: receipt[k] for k in ("revision", "digest", "source")}
        subject.update(
            edge_run=receipt["run"], edge_attempt=receipt["attempt"]
        )
    else:
        subject = standard_receipt(api, release, digest, line)
    obj = api(f"git/ref/tags/{quote(release['tag_name'], safe='')}")["object"]
    require(
        obj.get("type") == "commit" and obj.get("sha") == subject["source"],
        "edge inventory tag does not point to the recorded source",
    )
    if line == "quincy" and inventory:
        quincy_inventory.verify_inventory(api, release, receipt, jobs)
    return subject


def standard_receipt(api, release, digest, line):
    match = RECEIPT.match(release.get("body") or "")
    published = release.get("published_at") or ""
    require(
        match
        and match["digest"] == digest
        and release.get("tag_name") == receipt_tag(match["revision"], line)
        and release.get("target_commitish") == match["source"]
        and release.get("draft") is False
        and release.get("prerelease") is True
        and edge_publisher.TIMESTAMP.fullmatch(published)
        and release.get("author", {}).get("login") == "github-actions[bot]"
        and {"sbom.spdx.json", "packages.tsv", "kubectl.txt"}
        <= {a["name"] for a in release.get("assets", []) if a["size"] > 0},
        "invalid or withdrawn edge inventory receipt",
    )
    subject = {
        key: match[key] for key in ("revision", "digest", "source", "edge_run")
    }
    run_id = subject["edge_run"]
    jobs = edge_publisher.publisher_jobs(api, run_id, subject["source"])
    # Legacy notes name the run. The publication timestamp identifies the
    # successful execution even if a later rerun skipped the receipt job.
    job = edge_publisher.publication_job(jobs, published)
    require(job, "edge run did not publish a unique receipt "
                 "at the recorded time")
    attempt = job["run_attempt"]
    run = api(f"actions/runs/{run_id}/attempts/{attempt}")
    require(
        edge_publisher.trusted_attempt(
            run, run_id, subject["source"], RELEASES[line].branch, attempt
        ),
        "untrusted edge workflow run",
    )
    return subject


def receipt_candidates(releases, digest, line):
    tag = re.compile(
        rf"rock/{line}/{RELEASES[line].version}/amd64/[0-9]{{8}}T[0-9]{{9}}Z"
    )
    candidates = [
        release
        for release in releases
        if tag.fullmatch(release.get("tag_name") or "")
        and f"\nPull by digest: `{IMAGE_REPO}@{digest}`\n"
        in (release.get("body") or "")
    ]
    require(candidates, f"no published edge receipt for {digest}")
    return sorted(
        candidates, key=lambda release: release.get("published_at") or ""
    )


def verify_edge(api, candidates, digest, line):
    for candidate in candidates:
        try:
            return verify_receipt(api, candidate, digest, line)
        except quincy_inventory.InventoryUnavailable:
            # The publisher and tag have already been authenticated. Another
            # receipt may still have a complete inventory for this manifest.
            continue
    raise PromotionError(f"no retained Quincy inventory for {digest}")


def check_revision(registry, revision, digest):
    observed, media_type = registry.manifest(revision)
    require(
        observed == digest,
        "revision digest no longer matches the pinned edge digest",
    )
    require(
        media_type in IMAGE_MEDIA_TYPES,
        "the pinned digest is not a single image manifest",
    )


def resolve(registry, api, line="tentacle"):
    policy = RELEASES[line]
    # Read the destination first. Any writer since that snapshot must either
    # have admitted this digest or cause the comparison to fail.
    dest = read_aliases(registry, policy.beta, optional=True)
    previous = dest[0]
    require(
        len(set(dest)) == 1,
        "beta aliases disagree; rerun the original failed publish job",
    )
    edge = read_aliases(registry, policy.edge)
    digest = edge[0]
    require(len(set(edge)) == 1, "edge aliases disagree")
    releases = [
        release
        for page in api("releases?per_page=100", paginate=True)
        for release in page
    ]
    candidates = receipt_candidates(releases, digest, line)
    subject = verify_edge(api, candidates, digest, line)
    check_revision(registry, subject["revision"], digest)
    require(
        registry.manifest(digest)[0] == digest,
        "registry did not serve the pinned digest",
    )
    config = registry.config(digest)
    labels = config.get("config", {}).get("Labels") or {}
    require(
        config.get("os") == "linux"
        and config.get("architecture") == "amd64"
        and labels.get("ceph") == "True"
        and labels.get("org.opencontainers.image.version")
        == REVISION.fullmatch(subject["revision"])[1],
        f"not a linux/amd64 {line.title()} image",
    )
    if previous not in ("absent", digest):
        prior_receipt = receipt_candidates(releases, previous, line)[0]
        verify_receipt(api, prior_receipt, previous, line, inventory=False)
        # Multiple builds can have the same manifest. A newer inventory
        # cannot move the digest's first authenticated admission forward.
        require(
            prior_receipt["published_at"] < candidates[0]["published_at"],
            "beta is not older than the sampled edge admission",
        )
    return dict(
        subject,
        line=line,
        rook=policy.rook,
        kubernetes=policy.kubernetes,
        previous=previous,
        image=f"{registry.repo}@{digest}",
        state="no-change" if digest == previous else "qualify",
    )


def emit(subject):
    print(json.dumps(subject, indent=2))
    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a") as stream:
            print("subject=" + json.dumps(subject), file=stream)
            print("state=" + subject["state"], file=stream)
            print("image=" + subject["image"], file=stream)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in RELEASES:
        sys.exit("expected tentacle, squid or quincy")
    emit(resolve(Registry(IMAGE_REPO), github, sys.argv[1]))
