"""Simulate Quincy registry reads, GitHub releases and publisher attempts."""

from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
import sys
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ceph_release as edge  # noqa: E402
import quincy_inventory as resolver  # noqa: E402


def zip_files(files):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo(name), data)
    return buffer.getvalue()


def timestamp(stamp, seconds):
    instant = datetime.strptime(stamp, "%Y%m%dT%H%M%S%fZ")
    shifted = instant + timedelta(seconds=seconds)
    return shifted.strftime("%Y-%m-%dT%H:%M:%SZ")


def execution(name, stamp, start, end):
    return {
        "name": name,
        "status": "completed",
        "conclusion": "success",
        "started_at": timestamp(stamp, start),
        "completed_at": timestamp(stamp, end),
    }


def publisher_job(name, stamp, run, source, attempt, offset=0):
    start, end, steps = {
        resolver.STAGE: (
            -2, 7,
            [(resolver.REVISION_STEP, -1, 2), (resolver.UPLOAD_STEP, 4, 6)]
        ),
        "admit": (8, 14, [(resolver.ADMIT_STEP, 9, 13)]),
        "publish_receipt": (
            15, 19, [(resolver.edge_publisher.PUBLISH_STEP, 16, 18)]
        ),
    }[name]
    return dict(
        execution(name, stamp, start + offset, end + offset),
        run_id=run, head_sha=source, run_attempt=attempt,
        steps=[
            execution(step, stamp, first + offset, last + offset)
            for step, first, last in steps
        ],
    )


def fixture(version, stamp, hex_digit, source_digit, run, attempt):
    pinned = "sha256:" + hex_digit * 64
    source = source_digit * 40
    revision = f"{version}-amd64-{stamp}"
    tag = f"rock/quincy/{version}/amd64/{stamp}"
    package = f"{version}-0ubuntu0.22.04.4"
    assets = {
        "kubectl.txt": b"kubectl metadata",
        "sbom.spdx.json": b"SBOM",
        "packages.tsv": (
            f"package\tversion\tarchitecture\nceph-common\t{package}\tamd64\n"
        ).encode(),
    }
    body = (
        f"Image revision: `{resolver.IMAGE_REPO}:{revision}`\n\n"
        f"Pull by digest: `{resolver.IMAGE_REPO}@{pinned}`\n\n"
        "Built on Ubuntu 22.04 (Jammy) for `linux/amd64`; "
        f"installed `ceph-common` version: `{package}`.\n\n"
        f"Source: [{source}](https://github.com/{resolver.REPO}/commit/"
        f"{source}) · "
        f"[Qualification run](https://github.com/{resolver.REPO}/actions/"
        f"runs/{run}/attempts/{attempt})\n\n"
        "Assets from the tested digest: SPDX SBOM, Ubuntu package inventory "
        "and kubectl binary/build metadata.\n"
    )
    release = {
        "tag_name": tag,
        "target_commitish": source,
        "draft": False,
        "prerelease": True,
        "author": {"login": "github-actions[bot]"},
        "published_at": timestamp(stamp, 17),
        "body": body,
        "assets": [
            {
                "name": n,
                "state": "uploaded",
                "size": len(data),
                "digest": resolver.digest(data),
                "updated_at": timestamp(stamp, 11),
            }
            for n, data in assets.items()
        ],
    }
    run_data = {
        "id": run,
        "run_attempt": attempt,
        "path": ".github/workflows/publish_edge.yaml",
        "head_branch": "stable/quincy",
        "head_sha": source,
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "head_repository": {"full_name": resolver.REPO},
        "repository": {"full_name": resolver.REPO},
    }
    jobs = [
        publisher_job(n, stamp, run, source, attempt)
        for n in (resolver.STAGE, "admit", "publish_receipt")
    ]
    artifact = {
        "id": 777,
        "name": f"inventory-{revision}",
        "expired": False,
        "created_at": timestamp(stamp, 5),
        "digest": resolver.digest(zip_files(assets)),
        "workflow_run": {
            "id": run, "head_sha": source, "head_branch": "stable/quincy"
        },
    }
    return dict(
        pinned=pinned,
        source=source,
        stamp=stamp,
        revision=revision,
        tag=tag,
        version=version,
        package=package,
        run=run,
        attempt=attempt,
        assets=assets,
        release=release,
        run_data=run_data,
        attempts={attempt: run_data},
        jobs=jobs,
        artifact=artifact,
    )


def publisher_logs(case, attempt, *, artifact_id=None, admit_digest=None,
                   downloaded_id=None, published_tag=None):
    actual_id = case["artifact"]["id"]
    files = {
        resolver.STAGE: (
            "##[group]Run set -euo pipefail\n"
            'bash scripts/quincy-inventory "$REPO@$DIGEST"\n'
            f"2026-12-12T09:38:12Z   DIGEST: {case['pinned']}\n"
            "##[endgroup]\n##[group]Run actions/upload-artifact@v4\n"
            "##[endgroup]\n"
            f"2026-12-12T09:38:34Z Artifact inventory-{case['revision']}.zip "
            f"successfully finalized. Artifact ID {artifact_id or actual_id}\n"
        ),
        "admit": (
            "##[group]Run actions/download-artifact@v4\n"
            f"  artifact-ids: {downloaded_id or actual_id}\n##[endgroup]\n"
            '##[group]Run bash scripts/admit-quincy-edge "inventory"\n'
            f"  DIGEST: {admit_digest or case['pinned']}\n"
            f"  REVISION: {case['revision']}\n"
            f"  PKG_VERSION: {case['package']}\n##[endgroup]\n"
        ),
        "publish_receipt": (
            '##[group]Run gh release edit "$TAG" --repo "$GITHUB_REPOSITORY"\n'
            f"  TAG: {published_tag or case['tag']}\n##[endgroup]\n"
        ),
    }
    return zip_files({
        f"{index}_{job['name']}.txt": files[job["name"]]
        for index, job in enumerate(case["jobs"])
        if job["run_attempt"] == attempt and not job.get("copied")
    })


def retry_quincy(case, *, retry_admit=False, original_draft=True):
    first = case["attempt"]
    attempt = first + 1
    case["run_data"]["conclusion"] = "failure"
    case["jobs"][-1]["conclusion"] = "failure"
    case["attempts"][attempt] = dict(
        case["run_data"], run_attempt=attempt, conclusion="success"
    )
    args = (case["stamp"], case["run"], case["source"], attempt, 60)
    if retry_admit:
        case["jobs"][1]["conclusion"] = "failure"
        case["jobs"][1]["steps"][0]["conclusion"] = "failure"
        case["jobs"].append(publisher_job("admit", *args))
        for asset in case["release"]["assets"]:
            asset["updated_at"] = timestamp(case["stamp"], 71)
        if not original_draft:
            body = case["release"]["body"]
            case["release"]["body"] = body.replace(
                f"/attempts/{first})", f"/attempts/{attempt})"
            )
    case["release"]["published_at"] = timestamp(case["stamp"], 77)
    case["jobs"].append(publisher_job("publish_receipt", *args))


def copy_dependency_records(case, *, changed=False):
    # GitHub lists reused dependencies under new IDs in the retry. The
    # original times and steps survive, but there are no new execution logs.
    attempt = case["attempt"] + 1
    rerun = {j["name"] for j in case["jobs"] if j["run_attempt"] == attempt}
    for number, job in enumerate(list(case["jobs"])):
        if job["name"] in rerun:
            continue
        job["id"] = 500 + number
        job["created_at"] = job["started_at"]
        copied = dict(job, id=600 + number, run_attempt=attempt, copied=True,
                      created_at=timestamp(case["stamp"], 60))
        if changed:
            copied["steps"] = []
        case["jobs"].append(copied)


class ReceiptFixture:
    def reset(self):
        self.case = fixture("17.2.9", "20261212T093654718Z", "a", "b", 100, 1)
        self.downloaded = None
        self.other_receipts = []
        self.previous = None
        self.manifests = []
        self.api_paths = []
        self.artifact_reads = []
        self.log_reads = []
        self.log_overrides = {}
        self.actual_command = resolver.command
        self.registry = Mock(repo=resolver.IMAGE_REPO)
        self.registry.manifest.side_effect = self.manifest

    def manifest(self, ref, optional=False):
        self.manifests.append(ref)
        if optional:
            if not self.previous:
                return None
            return self.previous["pinned"], next(iter(edge.IMAGE_MEDIA_TYPES))
        return self.case["pinned"], next(iter(edge.IMAGE_MEDIA_TYPES))

    def api(self, path, paginate=False):
        self.api_paths.append((path, paginate))
        cases = self.cases()
        responses = {"releases?per_page=100": [[c["release"] for c in cases]]}
        for case in cases:
            tag = case["tag"].replace("/", "%2F")
            run = f"actions/runs/{case['run']}"
            responses[f"git/ref/tags/{tag}"] = {
                "object": {"type": "commit", "sha": case["source"]}
            }
            responses.update({
                f"{run}/attempts/{attempt}": data
                for attempt, data in case["attempts"].items()
            })
            responses[run + "/jobs?filter=all&per_page=100"] = [
                {"jobs": case["jobs"][-1:]}, {"jobs": case["jobs"][:-1]}
            ]
            responses[run + "/artifacts?per_page=100"] = [
                {"artifacts": [case["artifact"]] if case["artifact"] else []}
            ]
        return responses[path]

    def cases(self):
        cases = [self.case, *self.other_receipts]
        if self.previous:
            cases.append(self.previous)
        return cases

    def command(self, *args, **kwargs):
        if args[0] == "bash":
            return self.actual_command(*args, **kwargs)
        if args[:2] == ("gh", "api") and args[2].endswith("/logs"):
            run, _, attempt, _ = args[2].split("/")[-4:]
            key = (int(run), int(attempt))
            self.log_reads.append(key)
            case = next(c for c in self.cases() if c["run"] == int(run))
            return publisher_logs(
                case, int(attempt), **self.log_overrides.get(key, {})
            )
        if args[:2] == ("gh", "api") and args[2].endswith("/zip"):
            artifact_id = int(args[2].split("/")[-2])
            self.artifact_reads.append(artifact_id)
            case = next(
                c for c in self.cases() if c["artifact"]["id"] == artifact_id
            )
            return zip_files(self.downloaded or case["assets"])
        if args[:3] == ("gh", "release", "download"):
            target = Path(args[args.index("--dir") + 1])
            case = next(c for c in self.cases() if c["tag"] == args[3])
            for name, data in case["assets"].items():
                (target / name).write_bytes(data)
            return b""
        raise AssertionError(args)

    def execute(self):
        labels = {
            "ceph": "True",
            "org.opencontainers.image.version": self.case["version"],
        }
        self.registry.config.return_value = {
            "os": "linux",
            "architecture": "amd64",
            "config": {"Labels": labels},
        }
        with patch.object(resolver, "command", side_effect=self.command):
            return edge.resolve(self.registry, self.api, "quincy")


def quincy_history():
    registry = ReceiptFixture()
    registry.reset()
    prior = fixture("17.2.9", "20261211T093654718Z", "c", "d", 99, 2)
    prior["artifact"].update(expired=True, id=776)
    registry.previous = prior
    return registry


def quincy_history_with_duplicate():
    registry = quincy_history()
    duplicate = fixture("17.2.9", "20261210T093654718Z", "a", "e", 98, 1)
    duplicate["artifact"].update(expired=True, id=775)
    registry.other_receipts.append(duplicate)
    return registry


def remove_quincy_beta(history):
    history.previous = None


def resolve_quincy(history):
    return history.execute()
