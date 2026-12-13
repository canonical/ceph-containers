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
    jobs = [
        job
        for page in pages
        for job in page["jobs"]
        if str(job.get("run_id")) == run_id
        and job.get("head_sha") == source
        and type(job.get("run_attempt")) is int
        and job["run_attempt"] > 0
        and in_window(job, job.get("started_at"))
    ]
    # A partial rerun can assign new job IDs to reused dependencies. Those
    # records were created after the original execution had already finished.
    # Match the execution and its steps before using the earlier attempt's
    # logs. Two actual executions must remain distinct even on the same SHA.
    originals = []
    fields = ("name", "started_at", "completed_at", "runner_id", "status",
              "conclusion", "steps")
    for job in sorted(jobs, key=lambda j: j["run_attempt"]):
        created = job.get("created_at")
        if created is None or created <= job["completed_at"]:
            originals.append(job)
            continue
        matches = [
            other for other in originals
            if other["run_attempt"] < job["run_attempt"]
            and all(other.get(k) == job.get(k) for k in fields)
        ]
        if len(matches) != 1:
            raise ValueError("unmatched copied publisher job")
    return originals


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
