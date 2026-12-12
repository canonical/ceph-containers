"""Simulate Quincy registry reads, GitHub releases and publisher attempts."""

from io import BytesIO
from pathlib import Path
import sys
from unittest.mock import Mock, patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ceph_release as edge  # noqa: E402
import quincy_inventory as resolver  # noqa: E402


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
        "published_at": "2026-12-12T10:00:00Z",
        "body": body,
        "assets": [
            {
                "name": n,
                "state": "uploaded",
                "size": len(data),
                "digest": resolver.digest(data),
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
        {"name": n, "status": "completed", "conclusion": "success"}
        for n in (
            "Stage and qualify a permanent Quincy revision",
            "admit",
            "publish_receipt",
        )
    ]
    artifact = {
        "id": 777,
        "name": f"inventory-{revision}",
        "expired": False,
        "workflow_run": {"id": run},
    }
    return dict(
        pinned=pinned,
        source=source,
        revision=revision,
        tag=tag,
        version=version,
        package=package,
        run=run,
        attempt=attempt,
        assets=assets,
        release=release,
        run_data=run_data,
        jobs=jobs,
        artifact=artifact,
    )


def publisher_logs(case, artifact_id=777, *, admit_digest=None,
                   downloaded_id=777):
    stage = "Stage and qualify a permanent Quincy revision"
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            f"2_{stage}.txt",
            "##[group]Run set -euo pipefail\n"
            'bash scripts/quincy-inventory "$REPO@$DIGEST"\n'
            f"2026-12-12T09:38:12Z   DIGEST: {case['pinned']}\n"
            "##[endgroup]\n##[group]Run actions/upload-artifact@v4\n"
            "##[endgroup]\n"
            f"2026-12-12T09:38:34Z Artifact inventory-{case['revision']}.zip "
            f"successfully finalized. Artifact ID {artifact_id}\n",
        )
        archive.writestr(
            "1_admit.txt",
            "##[group]Run actions/download-artifact@v4\n"
            f"  artifact-ids: {downloaded_id}\n##[endgroup]\n"
            '##[group]Run bash scripts/admit-quincy-edge "inventory"\n'
            f"  DIGEST: {admit_digest or case['pinned']}\n"
            f"  REVISION: {case['revision']}\n##[endgroup]\n",
        )
    return buffer.getvalue()


class ReceiptFixture:
    def reset(self):
        self.case = fixture("17.2.9", "20261212T093654718Z", "a", "b", 100, 1)
        self.downloaded = None
        self.previous = None
        self.manifests = []
        self.api_paths = []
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
        c = self.case
        responses = {
            "releases?per_page=100": [[c["release"]]],
            "git/ref/tags/" + c["tag"].replace("/", "%2F"): {
                "object": {"type": "commit", "sha": c["source"]}
            },
            f"actions/runs/{c['run']}/attempts/{c['attempt']}": c["run_data"],
            (
                f"actions/runs/{c['run']}/attempts/"
                f"{c['attempt']}/jobs?per_page=100"
            ): [{"jobs": c["jobs"]}],
            f"actions/runs/{c['run']}/artifacts?per_page=100": [
                {"artifacts": [c["artifact"]]}
            ],
        }
        if self.previous:
            previous = self.previous
            responses["releases?per_page=100"][0].append(previous["release"])
            tag = previous["tag"].replace("/", "%2F")
            run = f"actions/runs/{previous['run']}"
            attempt = f"{run}/attempts/{previous['attempt']}"
            responses[f"git/ref/tags/{tag}"] = {
                "object": {"type": "commit", "sha": previous["source"]}
            }
            responses[attempt] = previous["run_data"]
            responses[attempt + "/jobs?per_page=100"] = [
                {"jobs": previous["jobs"]}
            ]
            responses[run + "/artifacts?per_page=100"] = [
                {"artifacts": [previous["artifact"]]}
            ]
        return responses[path]

    def command(self, *args, **kwargs):
        c = self.case
        if args[0] == "bash":
            return self.actual_command(*args, **kwargs)
        logs = (f"repos/{resolver.REPO}/actions/runs/{c['run']}"
                f"/attempts/{c['attempt']}/logs")
        if args == ("gh", "api", logs):
            return publisher_logs(c)
        if args[:3] in (
            ("gh", "release", "download"),
            ("gh", "run", "download"),
        ):
            target = Path(args[args.index("--dir") + 1])
            files = (
                c["assets"]
                if args[1] == "release" or self.downloaded is None
                else self.downloaded
            )
            for name, data in files.items():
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
    prior["release"]["published_at"] = "2026-12-11T10:00:00Z"
    prior["artifact"]["expired"] = True
    registry.previous = prior
    return registry


def resolve_quincy(history):
    return history.execute()
