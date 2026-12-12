"""Check the attempt and package inventory in a Jammy publisher receipt."""

import hashlib
from io import BytesIO
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

REPO = "canonical/ceph-containers"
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
        and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",
            release.get("published_at") or "",
        ),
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


def verify_run(run, jobs, subject):
    require(
        str(run.get("id")) == subject["run"]
        and str(run.get("run_attempt")) == subject["attempt"]
        and run.get("path") == ".github/workflows/publish_edge.yaml"
        and run.get("head_branch") == "stable/quincy"
        and run.get("head_sha") == subject["source"]
        and run.get("event") in {"push", "workflow_dispatch"}
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        and run.get("repository", {}).get("full_name") == REPO
        and run.get("head_repository", {}).get("full_name") == REPO,
        "untrusted publisher run or attempt",
    )
    names = {
        STAGE,
        "admit",
        "publish_receipt",
    }
    selected = [j for j in jobs if j.get("name") in names]
    require(
        len(selected) == len(names)
        and {j["name"] for j in selected} == names
        and all(
            j.get("status") == "completed" and j.get("conclusion") == "success"
            for j in selected
        ),
        "publisher jobs did not all succeed in this attempt",
    )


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


def verify_logs(data, subject, artifact_id):
    with ZipFile(BytesIO(data)) as archive:
        stage = job_log(archive, STAGE)
        admit = job_log(archive, "admit")
    inventory, _ = run_step(stage, "bash scripts/quincy-inventory ")
    admission, _ = run_step(admit, "bash scripts/admit-quincy-edge ")
    for header in (inventory, admission):
        require(
            any(line.endswith(f" DIGEST: {subject['digest']}")
                for line in header),
            "missing digest in publisher step",
        )
    require(
        any(line.endswith(f" REVISION: {subject['revision']}")
            for line in admission),
        "publisher admitted another revision",
    )
    _, upload = run_step(stage, "actions/upload-artifact@")
    expected = (f"Artifact inventory-{subject['revision']}.zip "
                f"successfully finalized. Artifact ID {artifact_id}")
    require(
        any(line.endswith(expected) for line in upload),
        "publisher attempt did not upload the inventory artifact",
    )
    download, _ = run_step(admit, "actions/download-artifact@")
    require(
        any(line.endswith(f" artifact-ids: {artifact_id}")
            for line in download),
        "publisher did not use the verified inventory artifact",
    )


def verify_publisher(api, subject):
    run = api(f"actions/runs/{subject['run']}/attempts/{subject['attempt']}")
    job_pages = api(
        f"actions/runs/{subject['run']}/attempts/{subject['attempt']}"
        "/jobs?per_page=100",
        paginate=True,
    )
    jobs = [j for page in job_pages for j in page["jobs"]]
    verify_run(run, jobs, subject)


def verify_inventory(api, release, subject):
    artifact_pages = api(
        f"actions/runs/{subject['run']}/artifacts?per_page=100", paginate=True
    )
    artifacts = [
        a
        for page in artifact_pages
        for a in page["artifacts"]
        if a.get("name") == f"inventory-{subject['revision']}"
    ]
    require(
        len(artifacts) == 1
        and artifacts[0].get("expired") is False
        and str(artifacts[0].get("workflow_run", {}).get("id"))
        == subject["run"],
        "missing or ambiguous publisher inventory artifact",
    )
    artifact = artifacts[0]
    log = command(
        "gh", "api", f"repos/{REPO}/actions/runs/{subject['run']}"
        f"/attempts/{subject['attempt']}/logs", timeout=360,
    )
    verify_logs(log, subject, artifact["id"])
    with TemporaryDirectory(prefix="quincy-inventory-") as tmp:
        release_dir, artifact_dir = (
            Path(tmp) / "release",
            Path(tmp) / "artifact",
        )
        release_dir.mkdir()
        artifact_dir.mkdir()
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
        command(
            "gh",
            "run",
            "download",
            subject["run"],
            "--repo",
            REPO,
            "--name",
            artifact["name"],
            "--dir",
            str(artifact_dir),
        )
        for asset in release["assets"]:
            name = asset["name"]
            data = (release_dir / name).read_bytes()
            require(
                data
                and len(data) == asset["size"]
                and data == (artifact_dir / name).read_bytes()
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
