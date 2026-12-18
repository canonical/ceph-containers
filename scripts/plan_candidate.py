"""Plan Candidate work before allocating a large runner."""
import argparse
from datetime import date
import json
import os
import re

from candidate import UnpublishedAttempt, publication
from ceph_release import (GITHUB_REPO, IMAGE_REPO, RELEASES, PromotionError,
                          Registry, github, read_aliases, require)


# A day-of-month cron restarts at each month boundary.
FIRST_SLOT = date(2026, 12, 18)


def releases(event, run_id, line):
    if event == "workflow_dispatch":
        require(line in RELEASES, "select a Ceph release")
        return [line]
    require(event == "schedule", "unexpected Candidate trigger")
    # The original creation date is stable across workflow retries.
    created = github(f"actions/runs/{run_id}")["created_at"]
    day = date.fromisoformat(created[:10])
    return list(RELEASES) if (day - FIRST_SLOT).days % 2 == 0 else []


def published_attempts(line):
    """Find publication records, including earlier runs followed by no-ops."""
    pattern = re.compile(
        f"{line}-beta-publication-([1-9][0-9]*)-([1-9][0-9]*)")
    pages = github("actions/artifacts?per_page=100", paginate=True)
    records = [item for page in pages for item in page["artifacts"]
               if not item["expired"] and pattern.fullmatch(item["name"])]
    for item in sorted(records, key=lambda r: (r["created_at"], r["id"]),
                       reverse=True):
        run_id, attempt = pattern.fullmatch(item["name"]).groups()
        run = item["workflow_run"]
        if (run["head_branch"] == "main" and run["id"] == int(run_id)
                and run["head_repository_id"] == run["repository_id"]):
            yield run_id, attempt


def select(registry, line, dry_run, run_id="", attempt=""):
    beta = set(read_aliases(registry, RELEASES[line].beta))
    require(len(beta) == 1, "Beta aliases disagree")
    digest, = beta
    current, = read_aliases(registry, (f"{line}-candidate",), optional=True)
    result = dict(digest=digest, current=current)
    if current == digest and not dry_run:
        return dict(result, state="no-change")

    require(run_id or not attempt, "attempt requires a Beta run ID")
    records = ([(run_id, attempt or "1")] if run_id
               else published_attempts(line))
    for run, number in records:
        try:
            proof = publication(line, run, number)
        except UnpublishedAttempt as error:
            # An artifact can appear before its writer or siblings finish.
            # A pinned manual request must never switch to another run.
            if run_id:
                raise
            print(f"Skipping Beta {run}/{number}: {error}")
            continue
        if proof["publication"]["digest"] == digest:
            return dict(result, state="qualify", beta_run=run, attempt=number)
    raise PromotionError("no verified publication for the current Beta digest")


def report(outputs, summary):
    print(summary)
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            for key, value in outputs.items():
                print(f"{key}={value}", file=stream)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
            print(summary, file=stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "resolve"))
    args = parser.parse_args()
    env = os.environ
    line = env["LINE"]
    if args.action == "plan":
        lines = releases(env["GITHUB_EVENT_NAME"], env["GITHUB_RUN_ID"], line)
        report(dict(lines=json.dumps(lines)),
               "Candidate releases: " + (", ".join(lines) if lines else
                                         "skipped on the intervening day"))
        return
    result = select(Registry(IMAGE_REPO), line, env["DRY_RUN"] == "true",
                    env["BETA_RUN"], env["ATTEMPT"])
    summary = (f"### {line} Candidate\n\nBeta `{result['digest']}`  \n"
               f"Candidate `{result['current']}`\n\n")
    if result["state"] == "qualify":
        url = (f"https://github.com/{GITHUB_REPO}/actions/runs/"
               f"{result['beta_run']}/attempts/{result['attempt']}")
        summary += f"Qualifying the [verified Beta publication]({url})."
    else:
        summary += "Digests match. Skipping qualification and publication."
    report(result, summary)


if __name__ == "__main__":
    try:
        main()
    except PromotionError as error:
        raise SystemExit(str(error))
