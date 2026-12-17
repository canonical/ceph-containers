"""Pin a published Beta and an optional same-series Stable for Candidate."""
import argparse
import json
from pathlib import Path
import re

from beta_evidence import qualification_record, read_record
from ceph_release import (DIGEST, GITHUB_REPO, IMAGE_MEDIA_TYPES, IMAGE_REPO,
                          RELEASES, REVISION, SOURCE, PromotionError,
                          Registry, github,
                          read_aliases, require)


class UnpublishedAttempt(PromotionError):
    """The run has no completed, successful publication for this release."""


def publication(line, run_id, attempt):
    require(all(re.fullmatch(r"[1-9][0-9]*", n) for n in (run_id, attempt)),
            "expected a Beta run ID and attempt")
    path = f"actions/runs/{run_id}/attempts/{attempt}"
    run = github(path)
    sha = run["head_sha"]
    require(run["id"] == int(run_id) and run["run_attempt"] == int(attempt)
            and run["repository"]["full_name"] == GITHUB_REPO
            and run["head_repository"]["full_name"] == GITHUB_REPO
            and run["path"] == ".github/workflows/promote_beta.yaml"
            and run["event"] in ("schedule", "workflow_dispatch")
            and run["head_branch"] == "main" and SOURCE.fullmatch(sha),
            "untrusted Beta run")
    if run["status"] != "completed":
        raise UnpublishedAttempt("Beta run has not finished")
    # A failed sibling release does not invalidate a successful publication.
    jobs = github(f"{path}/jobs?per_page=100")["jobs"]
    writers = [j for j in jobs if j["name"] == f"release ({line}) / publish"]
    require(len(writers) == 1 and str(writers[0]["run_attempt"]) == attempt
            and writers[0]["head_sha"] == sha,
            "missing successful Beta writer")
    if writers[0]["conclusion"] != "success":
        raise UnpublishedAttempt("missing successful Beta writer")
    name = f"{line}-beta-publication-{run_id}-{attempt}"
    items = github(f"actions/runs/{run_id}/artifacts?name={name}")["artifacts"]
    require(len(items) == 1, "missing or ambiguous publication record")
    artifact = str(items[0]["id"])
    pub = read_record(artifact, name, "publication.json", run_id, sha)
    ref = pub["qualification"]
    require(pub["line"] == line and pub["run_id"] == run_id
            and pub["attempt"] == attempt and pub["workflow_sha"] == sha
            and pub["verified"] is True and DIGEST.fullmatch(pub["digest"])
            and pub["mode"] in ("written", "verified-only")
            and pub["aliases"] == list(RELEASES[line].beta)
            and re.fullmatch(r"[1-9][0-9]*", ref["attempt"])
            and int(ref["attempt"]) <= int(attempt),
            "inconsistent Beta publication")
    record = qualification_record(line, ref["artifact_id"], ref["attempt"],
                                  run_id, sha)
    subject = record["subject"]
    url = f"https://github.com/{GITHUB_REPO}/actions/runs/{run_id}/attempts"
    require(record["run"] == f"{url}/{ref['attempt']}"
            and record["workflow_sha"] == sha and subject["state"] == "qualify"
            and subject["digest"] == pub["digest"]
            and subject["previous"] == pub["previous"],
            "publication and qualification disagree")
    return dict(publication_id=artifact, publication=pub, qualification=record)


def version(registry, digest):
    actual, media = registry.manifest(digest)
    cfg = registry.config(digest)
    labels = cfg["config"]["Labels"]
    require(actual == digest and media in IMAGE_MEDIA_TYPES
            and cfg["os"] == "linux" and cfg["architecture"] == "amd64"
            and labels.get("ceph") == "True", "invalid Ceph amd64 image")
    return labels["org.opencontainers.image.version"]


def resolve(registry, line, run_id, attempt):
    proof = publication(line, run_id, attempt)
    subject = proof["qualification"]["subject"]
    digest = subject["digest"]
    policy = RELEASES[line]
    beta = version(registry, digest)
    revision = REVISION.fullmatch(subject["revision"])
    require(re.fullmatch(policy.version, beta)
            and revision and revision[1] == beta,
            "unexpected Beta version")
    aliases = (f"{line}-stable-amd64", f"{line}-stable")
    stable = read_aliases(registry, aliases, optional=True)
    available = set(stable) - {"absent"}
    require(len(available) <= 1, "Stable aliases disagree")
    source = ""
    reason = "No same-series Stable image is published"
    if available:
        old, = available
        if old == digest:
            reason = "Stable already has the Beta digest"
        else:
            previous = version(registry, old)
            series, point = beta.rsplit(".", 1)
            require(re.fullmatch(re.escape(series) + r"\.[0-9]+", previous)
                    and int(previous.split(".")[-1]) <= int(point),
                    "Stable must be in the same series and no newer than Beta")
            source, reason = f"{IMAGE_REPO}@{old}", ""
    require(read_aliases(registry, aliases, optional=True) == stable,
            "Stable changed during resolution")
    require(set(read_aliases(registry, policy.beta)) == {digest},
            "current Beta tags do not match the publication")
    return dict(line=line, image=subject["image"], stable=source,
                stable_tags=dict(zip(aliases, stable)), skip_reason=reason,
                **proof)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("line", choices=RELEASES)
    parser.add_argument("run_id")
    parser.add_argument("attempt")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = resolve(Registry(IMAGE_REPO), args.line, args.run_id,
                         args.attempt)
    except PromotionError as error:
        parser.error(str(error))
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"Testing {result['image']}", result["skip_reason"])
