"""Verify the immutable GitHub records shared by Beta and Candidate."""
from hashlib import sha256
from io import BytesIO
import json
import re
from zipfile import BadZipFile, ZipFile

from ceph_release import (DIGEST, IMAGE_REPO, RELEASES, PromotionError,
                          github, github_get, require)


def retained_artifact(artifact_id, name, run_id, sha):
    """Look up an immutable Actions artifact by ID, including on retries."""
    require(re.fullmatch(r"[1-9][0-9]*", artifact_id or ""),
            f"invalid artifact ID for {name}")
    artifact = github(f"actions/artifacts/{artifact_id}")
    run = artifact.get("workflow_run") or {}
    require(str(artifact.get("id")) == artifact_id
            and artifact.get("name") == name
            and artifact.get("expired") is False
            and artifact.get("size_in_bytes", 0) > 0
            and DIGEST.fullmatch(artifact.get("digest") or "")
            and str(run.get("id")) == run_id and run.get("head_sha") == sha,
            f"missing, expired or inconsistent artifact: {name}")
    return artifact


CLIENTS = ("cephadm", "rook")


def check_results(record, line, attempt):
    subject = record["subject"]
    digest = subject["digest"]
    require(subject["line"] == line and line in RELEASES
            and DIGEST.fullmatch(digest)
            and subject["image"] == f"{IMAGE_REPO}@{digest}",
            "unexpected release or digest")
    require(all(value == "success" for value in record["results"].values()),
            "both clients must pass")
    require(set(record["results"]) == {"resolve", *CLIENTS}
            and set(record["reports"]) == set(CLIENTS),
            "missing Beta results or reports")
    ids = set()
    for client, report in record["reports"].items():
        produced = report.get("attempt", "")
        artifact = report.get("artifact_id", "")
        require(report.get("digest") == digest
                and re.fullmatch(r"[1-9][0-9]*", produced)
                and int(produced) <= int(attempt)
                and re.fullmatch(r"[1-9][0-9]*", artifact)
                and artifact not in ids, f"invalid {client} report")
        ids.add(artifact)


def read_archive(artifact_id, name, run_id, sha):
    artifact = retained_artifact(artifact_id, name, run_id, sha)
    data = github_get(f"actions/artifacts/{artifact_id}/zip")
    require("sha256:" + sha256(data).hexdigest() == artifact["digest"],
            "evidence archive checksum mismatch")
    return BytesIO(data)


def read_record(artifact_id, name, member, run_id, sha):
    data = read_archive(artifact_id, name, run_id, sha)
    try:
        with ZipFile(data) as archive:
            require(archive.namelist() == [member]
                    and archive.infolist()[0].file_size <= 65536,
                    "invalid evidence archive")
            return json.loads(archive.read(member))
    except (BadZipFile, ValueError) as error:
        raise PromotionError("unreadable evidence archive") from error


def qualification_record(line, artifact_id, attempt, run_id, sha,
                         expected=None):
    name = f"{line}-beta-qualification-{run_id}-{attempt}"
    record = read_record(artifact_id, name, "qualification.json", run_id, sha)
    if expected is not None:
        require(record == expected, "qualification differs from test results")
    else:
        check_results(record, line, attempt)
    for client, report in record["reports"].items():
        name = f"{line}-beta-{client}-{run_id}-{report['attempt']}"
        retained_artifact(report["artifact_id"], name, run_id, sha)
    return record
