"""Coordinate the existing per-branch Edge publishers from main."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from urllib.parse import quote

from beta_evidence import read_record
from ceph_release import (GITHUB_REPO, RECEIPT, RELEASES, command, github,
                          require, verify_receipt)
import quincy_inventory

WORKFLOW = "actions/workflows/publish_edge.yaml"
RECORD = "edge-dispatch.json"
PERIOD = timedelta(days=1)


def timestamp(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def scheduled_slot(created):
    """Return the most recent 10:17 UTC slot, even after a delayed start."""
    anchor = created.replace(hour=10, minute=17, second=0, microsecond=0)
    return anchor if created >= anchor else anchor - PERIOD


def coordinator(run):
    return (
        run["event"] == "schedule"
        and run["head_branch"] == "main"
        and run["path"] == ".github/workflows/publish_edge.yaml"
        and run["repository"]["full_name"] == GITHUB_REPO
        and run["head_repository"]["full_name"] == GITHUB_REPO
    )


def artifact_name(line, slot):
    return f"edge-dispatch-{line}-{slot:%Y%m%dT%H%MZ}"


def dispatched_run(line, slot):
    """Only a scheduled run on main may identify a dispatch as automatic."""
    name = artifact_name(line, slot)
    query = f"actions/artifacts?name={name}&per_page=100"
    for page in github(query, paginate=True):
        for artifact in page["artifacts"]:
            owner = str(artifact["workflow_run"]["id"])
            run = github(f"actions/runs/{owner}")
            if (not coordinator(run)
                    or scheduled_slot(timestamp(run["created_at"])) != slot):
                continue
            record = read_record(str(artifact["id"]), name, RECORD, owner,
                                 run["head_sha"])
            child = record["workflow_run_id"]
            require(record["line"] == line
                    and record["slot"] == slot.isoformat()
                    and type(child) is int and child > 0,
                    "inconsistent Edge dispatch record")
            return child


def branch_builds(branch):
    query = f"{WORKFLOW}/runs?branch={quote(branch, safe='')}&per_page=100"
    for page in github(query, paginate=True):
        for build in page["workflow_runs"]:
            if (build["event"] in {"push", "workflow_dispatch"}
                    and build["head_branch"] == branch):
                yield build


def automated(build):
    # If the upload failed after GitHub accepted a POST, its GITHUB_TOKEN
    # dispatch is still identifiable. A bot-authored push always counts.
    actor = build.get("actor") or {}
    return (build["event"] == "workflow_dispatch"
            and actor.get("login") == "github-actions[bot]")


def recent_publication(line, slot, builds):
    """Use the authenticated receipt time, even for reruns of older builds."""
    start = slot - PERIOD
    pattern = quincy_inventory.RECEIPT if line == "quincy" else RECEIPT
    for page in github("releases?per_page=100", paginate=True):
        for release in page:
            if (release["draft"]
                    or not release["tag_name"].startswith(f"rock/{line}/")
                    or not start <= timestamp(release["published_at"]) < slot):
                continue
            match = pattern.match(release["body"] or "")
            if not match:
                continue
            receipt = verify_receipt(github, release, match["digest"],
                                     line, inventory=False)
            publisher = int(receipt["edge_run"])
            build = builds[publisher]
            if build["event"] == "workflow_dispatch":
                # The previous tick usually dispatched this build. A queued
                # build may have originated even earlier.
                origin = scheduled_slot(timestamp(build["created_at"]))
                if (dispatched_run(line, origin) == publisher
                        or automated(build)):
                    continue
            return publisher


def schedule(line, now):
    require(line in RELEASES and os.environ["GITHUB_REPOSITORY"] == GITHUB_REPO
            and os.environ["GITHUB_REF"] == "refs/heads/main"
            and os.environ["GITHUB_EVENT_NAME"] == "schedule",
            "Edge scheduling requires the canonical main schedule")
    run = github(f"actions/runs/{os.environ['GITHUB_RUN_ID']}")
    require(coordinator(run), "untrusted Edge scheduler")
    slot = scheduled_slot(timestamp(run["created_at"]))
    if slot != scheduled_slot(now):
        return "skipped stale schedule", None
    current = dispatched_run(line, slot)
    if current:
        return "already dispatched", current

    branch = RELEASES[line].branch
    builds = {}
    for build in branch_builds(branch):
        if build["status"] != "completed":
            return "build already active", build["id"]
        if automated(build) and timestamp(build["created_at"]) >= slot:
            return "already dispatched", build["id"]
        builds[build["id"]] = build
    published = recent_publication(line, slot, builds)
    if published:
        return "already published by push or manual run", published

    # This API version returns the child run ID. Never retry a POST blindly.
    response = command("gh", "api", "--method", "POST",
                       "-H", "X-GitHub-Api-Version: 2026-03-10",
                       f"repos/{GITHUB_REPO}/{WORKFLOW}/dispatches",
                       "-f", f"ref={branch}")
    child = json.loads(response)["workflow_run_id"]
    require(type(child) is int and child > 0, "missing Edge dispatch run ID")
    Path(RECORD).write_text(json.dumps(dict(
        slot=slot.isoformat(), line=line, workflow_run_id=child)))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"artifact={artifact_name(line, slot)}", file=output)
    return "dispatched", child


def main(line):
    message, child = schedule(line, datetime.now(timezone.utc))
    if child:
        url = f"https://github.com/{GITHUB_REPO}/actions/runs/{child}"
        message += f" [#{child}]({url})"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(f"**{line} Edge** — {message}", file=summary)


if __name__ == "__main__":
    main(sys.argv[1])
