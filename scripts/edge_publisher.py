"""Authenticate GitHub Actions jobs for the canonical Edge publishers."""

import re

REPO = "canonical/ceph-containers"
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
)
PUBLISH_STEP = "Publish the inventory as a prerelease (never Latest)"


def trusted_attempt(run, run_id, source, branch, attempt):
    return (
        str(run.get("id")) == run_id
        and run.get("run_attempt") == attempt
        and run.get("path") == ".github/workflows/publish_edge.yaml"
        and run.get("head_branch") == branch
        and run.get("head_sha") == source
        and run.get("event") in {"push", "workflow_dispatch"}
        and succeeded(run)
        and (run.get("head_repository") or {}).get("full_name") == REPO
        and (run.get("repository") or {}).get("full_name") == REPO
    )


def publisher_jobs(api, run_id, source):
    pages = api(
        f"actions/runs/{run_id}/jobs?filter=all&per_page=100", paginate=True
    )
    return [
        job
        for page in pages
        for job in page["jobs"]
        if str(job.get("run_id")) == run_id
        and job.get("head_sha") == source
        and type(job.get("run_attempt")) is int
        and job["run_attempt"] > 0
        and in_window(job, job.get("started_at"))
    ]


def succeeded(record):
    return (
        record.get("status") == "completed"
        and record.get("conclusion") == "success"
    )


def in_window(record, timestamp):
    start = record.get("started_at") or ""
    end = record.get("completed_at") or ""
    return (
        TIMESTAMP.fullmatch(start)
        and TIMESTAMP.fullmatch(end)
        and TIMESTAMP.fullmatch(timestamp or "")
        and start <= timestamp <= end
    )


def job_step(job, name):
    steps = [step for step in job.get("steps", []) if step["name"] == name]
    if len(steps) == 1:
        return steps[0]
    return {}


def publication_job(jobs, published_at):
    candidates = []
    for job in jobs:
        if job["name"] != "publish_receipt" or not succeeded(job):
            continue
        step = job_step(job, PUBLISH_STEP)
        if (succeeded(step) and in_window(step, published_at)
                and in_window(job, published_at)):
            candidates.append(job)
    if len(candidates) == 1:
        return candidates[0]
    return None
