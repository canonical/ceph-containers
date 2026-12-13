"""Authenticate publication and package inventory for a Quincy receipt."""

from datetime import datetime
import hashlib
from io import BytesIO
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import NamedTuple
from zipfile import ZipFile

import edge_publisher

REPO = edge_publisher.REPO
IMAGE_REPO = "ghcr.io/canonical/ceph"
DIGEST = r"sha256:[0-9a-f]{64}"
VERSION = r"17\.2\.[0-9]+"
STAMP = r"[0-9]{8}T[0-9]{9}Z"
SHA = r"[0-9a-f]{40}"
RECEIPT = re.compile(
    rf"^Image revision: `{re.escape(IMAGE_REPO)}:"
    rf"(?P<revision>(?P<version>{VERSION})-amd64-(?P<stamp>{STAMP}))`\n\n"
    rf"Pull by digest: `{re.escape(IMAGE_REPO)}@(?P<digest>{DIGEST})`\n\n"
    r"Built on Ubuntu 22\.04 \(Jammy\) for `linux/amd64`"
    r"; installed `ceph-common` version: `(?P<package>[^`\n]+)`\.\n\n"
    rf"Source: \[(?P<source>{SHA})\]\(https://github\.com/"
    rf"{REPO}/commit/(?P=source)\) · "
    r"\[Qualification run\]\(https://github\.com/"
    rf"{REPO}/actions/runs/(?P<run>[1-9][0-9]*)/"
    r"attempts/(?P<attempt>[1-9][0-9]*)\)\n\n"
    r"Assets from the tested digest: SPDX SBOM, Ubuntu package inventory "
    r"and kubectl binary/build metadata\.\n?$"
)
FILES = {"sbom.spdx.json", "packages.tsv", "kubectl.txt"}
STAGE = "Stage and qualify a permanent Quincy revision"
REVISION_STEP = ("Stage the unique Quincy revision and smoke-test "
                 "its registry digest")
UPLOAD_STEP = "Hand inventory to the publisher"
ADMIT_STEP = "Prepare inventory release, then update and verify quincy-edge"


class InventoryUnavailable(ValueError):
    pass


class PublisherJobs(NamedTuple):
    stage: dict
    draft: dict
    admit: dict
    publish: dict


def require(condition, message):
    if not condition:
        raise ValueError(message)


def command(*args, timeout=180):
    return subprocess.run(
        args, check=True, capture_output=True, timeout=timeout
    ).stdout


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def verify_receipt(release, pinned):
    match = RECEIPT.fullmatch(release.get("body") or "")
    require(match is not None, "malformed Quincy receipt")
    subject = match.groupdict()
    require(
        subject["digest"] == pinned
        and release.get("tag_name")
        == f"rock/quincy/{subject['version']}/amd64/{subject['stamp']}"
        and release.get("target_commitish") == subject["source"]
        and release.get("draft") is False
        and release.get("prerelease") is True
        and release.get("author", {}).get("login") == "github-actions[bot]"
        and edge_publisher.TIMESTAMP.fullmatch(
            release.get("published_at") or ""),
        "untrusted or inconsistent release receipt",
    )
    require(
        command(
            "bash",
            str(Path(__file__).with_name("quincy-version")),
            subject["package"],
        )
        .decode()
        .strip()
        == subject["version"],
        "installed package version does not match receipt revision",
    )
    assets = release.get("assets", [])
    require(
        len(assets) == len(FILES)
        and {a.get("name") for a in assets} == FILES
        and all(
            a.get("state") == "uploaded"
            and a.get("size", 0) > 0
            and re.fullmatch(DIGEST, a.get("digest") or "")
            for a in assets
        ),
        "invalid release inventory assets",
    )
    return subject


def dependency(jobs, name, downstream):
    # A partial rerun can reuse a dependency's last outputs.
    candidates = [
        job for job in jobs
        if job["name"] == name
        and job["run_attempt"] <= downstream["run_attempt"]
    ]
    attempt = max((job["run_attempt"] for job in candidates), default=0)
    selected = [job for job in candidates if job["run_attempt"] == attempt]
    require(
        len(selected) == 1
        and edge_publisher.succeeded(selected[0])
        and selected[0]["completed_at"] <= downstream["started_at"],
        f"missing or untrusted successful Quincy {name} job",
    )
    return selected[0]


def verify_publisher(api, release, subject):
    run_id = subject["run"]
    jobs = edge_publisher.publisher_jobs(api, run_id, subject["source"])
    publish = edge_publisher.publication_job(jobs, release["published_at"])
    require(
        publish, "no unique successful Quincy receipt publication "
                 "at the recorded time"
    )
    attempt = publish["run_attempt"]
    run = api(f"actions/runs/{run_id}/attempts/{attempt}")
    require(
        edge_publisher.trusted_attempt(
            run, run_id, subject["source"], "stable/quincy", attempt
        ),
        "untrusted publisher run or attempt",
    )
    admit = dependency(jobs, "admit", publish)
    stage = dependency(jobs, STAGE, admit)
    drafts = [
        job for job in jobs if job["name"] == "admit"
        and job["run_attempt"] == int(subject["attempt"])
        and job["run_attempt"] <= admit["run_attempt"]
    ]
    # The script leaves the original notes in place when it recovers a draft.
    require(len(drafts) == 1, "missing or ambiguous Quincy draft attempt")
    draft = drafts[0]
    draft_step = edge_publisher.job_step(draft, ADMIT_STEP)
    require(
        draft_step.get("status") == "completed"
        and draft_step.get("conclusion") in {"success", "failure", "cancelled"}
        and dependency(jobs, STAGE, draft) is stage,
        "Quincy draft attempt does not match the admitted build",
    )
    revision_step = edge_publisher.job_step(stage, REVISION_STEP)
    revision_time = datetime.strptime(
        subject["stamp"], "%Y%m%dT%H%M%S%fZ"
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    admit_step = edge_publisher.job_step(admit, ADMIT_STEP)
    # Retained GitHub metadata binds historical receipts to their build and
    # final upload even after the Actions artifact and logs expire.
    require(
        edge_publisher.succeeded(revision_step)
        and edge_publisher.in_window(revision_step, revision_time),
        "Quincy revision does not match the successful stage",
    )
    require(
        edge_publisher.succeeded(admit_step)
        and all(
            edge_publisher.in_window(admit_step, asset.get("updated_at"))
            for asset in release["assets"]
        ),
        "Quincy release assets were not uploaded by the successful admission",
    )
    return PublisherJobs(stage, draft, admit, publish)


def job_log(archive, job):
    pattern = re.compile(rf"[0-9]+_{re.escape(job)}\.txt")
    files = [f for f in archive.infolist() if pattern.fullmatch(f.filename)]
    require(len(files) == 1, f"missing or ambiguous publisher job: {job}")
    return archive.read(files[0]).decode("utf-8-sig")


def run_step(log, command):
    # GitHub can retain only the combined job logs. Locate the exact runner
    # group so an unrelated command cannot supply the expected environment.
    matches = []
    for block in log.split("##[group]Run ")[1:]:
        header, end, output = block.partition("##[endgroup]")
        if end and command in header:
            matches.append((header.splitlines(), output.splitlines()))
    require(len(matches) == 1, f"missing or ambiguous step: {command}")
    return matches[0]


def verify_stage_log(stage, subject, artifact_id):
    inventory, _ = run_step(stage, "bash scripts/quincy-inventory ")
    require(
        any(line.endswith(f" DIGEST: {subject['digest']}")
            for line in inventory),
        "missing digest in publisher step",
    )
    _, upload = run_step(stage, "actions/upload-artifact@")
    expected = (f"Artifact inventory-{subject['revision']}.zip "
                f"successfully finalized. Artifact ID {artifact_id}")
    require(
        any(line.endswith(expected) for line in upload),
        "publisher attempt did not upload the inventory artifact",
    )


def verify_admit_log(admit, subject, artifact_id):
    admission, _ = run_step(admit, "bash scripts/admit-quincy-edge ")
    for name, key in (
        ("DIGEST", "digest"), ("REVISION", "revision"),
        ("PKG_VERSION", "package"),
    ):
        require(
            any(line.endswith(f" {name}: {subject[key]}")
                for line in admission),
            f"missing or mismatched {name.lower()} in Quincy admission",
        )
    download, _ = run_step(admit, "actions/download-artifact@")
    require(
        any(line.endswith(f" artifact-ids: {artifact_id}")
            for line in download),
        "publisher did not use the verified inventory artifact",
    )


def verify_logs(subject, jobs, tag, artifact_id):
    logs = {}

    def load(job):
        attempt = job["run_attempt"]
        if attempt not in logs:
            logs[attempt] = command(
                "gh", "api", f"repos/{REPO}/actions/runs/{subject['run']}"
                f"/attempts/{attempt}/logs", timeout=360,
            )
        with ZipFile(BytesIO(logs[attempt])) as archive:
            return job_log(archive, job["name"])

    verify_stage_log(load(jobs.stage), subject, artifact_id)
    verify_admit_log(load(jobs.admit), subject, artifact_id)
    if jobs.draft != jobs.admit:
        verify_admit_log(load(jobs.draft), subject, artifact_id)
    publish, _ = run_step(load(jobs.publish), 'gh release edit "$TAG" ')
    require(
        any(line.endswith(f" TAG: {tag}") for line in publish),
        "Quincy receipt job published a different tag",
    )


def verify_inventory(api, release, subject, jobs):
    artifact_pages = api(
        f"actions/runs/{subject['run']}/artifacts?per_page=100", paginate=True
    )
    artifacts = [
        a
        for page in artifact_pages
        for a in page["artifacts"]
        if a.get("name") == f"inventory-{subject['revision']}"
    ]
    if not artifacts:
        raise InventoryUnavailable("publisher inventory artifact is missing")
    require(len(artifacts) == 1, "ambiguous publisher inventory artifact")
    artifact = artifacts[0]
    workflow = artifact.get("workflow_run") or {}
    upload = edge_publisher.job_step(jobs.stage, UPLOAD_STEP)
    require(
        str(workflow.get("id")) == subject["run"]
        and workflow.get("head_sha") == subject["source"]
        and workflow.get("head_branch") == "stable/quincy"
        and edge_publisher.succeeded(upload)
        and edge_publisher.in_window(upload, artifact.get("created_at")),
        "inventory artifact does not match the successful Quincy stage",
    )
    if artifact.get("expired") is True:
        raise InventoryUnavailable("publisher inventory artifact has expired")
    artifact_id = artifact.get("id")
    require(
        artifact.get("expired") is False
        and type(artifact_id) is int and artifact_id > 0
        and re.fullmatch(DIGEST, artifact.get("digest") or ""),
        "invalid publisher inventory artifact metadata",
    )
    verify_logs(subject, jobs, release["tag_name"], artifact_id)
    url = f"repos/{REPO}/actions/artifacts/{artifact_id}/zip"
    data = command("gh", "api", url)
    require(digest(data) == artifact["digest"],
            "inventory archive digest mismatch")
    with ZipFile(BytesIO(data)) as archive:
        require(
            sorted(archive.namelist()) == sorted(FILES),
            "invalid publisher inventory archive",
        )
        inventory = {name: archive.read(name) for name in FILES}
    with TemporaryDirectory(prefix="quincy-inventory-") as tmp:
        release_dir = Path(tmp)
        command(
            "gh",
            "release",
            "download",
            release["tag_name"],
            "--repo",
            REPO,
            "--dir",
            str(release_dir),
        )
        for asset in release["assets"]:
            name = asset["name"]
            data = (release_dir / name).read_bytes()
            require(
                data
                and len(data) == asset["size"]
                and data == inventory[name]
                and digest(data) == asset["digest"],
                f"inventory mismatch: {name}",
            )
        rows = (release_dir / "packages.tsv").read_text().splitlines()
        ceph = [
            line.split("\t")
            for line in rows
            if line.startswith("ceph-common\t")
        ]
        require(
            len(ceph) == 1
            and len(ceph[0]) == 3
            and ceph[0][1:] == [subject["package"], "amd64"],
            "installed ceph-common inventory does not match receipt",
        )
