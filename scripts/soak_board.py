"""Copy completed Cephadm soak records to one release's GitHub Project."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test/robot"))
from soak_log import complete_evidence  # noqa: E402


LINES = ("tentacle", "squid", "quincy")
QUERY = """
query($id: ID!, $cursor: String) {
  node(id: $id) {
    ... on ProjectV2 {
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { id options { id name } }
      }
      items(first: 100, after: $cursor) {
        nodes {
          id
          content {
            ... on DraftIssue { title body }
            ... on Issue { title body }
          }
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { optionId }
          }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}"""
ADD = """
mutation($id: ID!, $title: String!, $body: String!) {
  addProjectV2DraftIssue(input: {projectId: $id, title: $title, body: $body}) {
    projectItem { id }
  }
}"""
SET = """
mutation($id: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $id, itemId: $item, fieldId: $field,
    value: {singleSelectOptionId: $option}
  }) { projectV2Item { id } }
}"""


def graphql(query, **variables):
    data = json.dumps(dict(query=query, variables=variables))
    reply = json.loads(subprocess.check_output(
        ["gh", "api", "graphql", "--input", "-"], input=data, text=True,
        timeout=60))
    if reply.get("errors"):
        raise RuntimeError("GitHub rejected the project operation")
    return reply["data"]


def card(row, line, job):
    phase = row["phase"]
    status, digest = row["status"], row["digest"]
    if (row["line"] != line or row["job"] != str(UUID(job))
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            or row["rock"] != f"ghcr.io/canonical/ceph@{digest}"
            or not re.fullmatch(r"quay\.io/ceph/ceph@sha256:[0-9a-f]{64}",
                                row["upstream"])
            or phase not in ("upstream", "migration", "round", "cleanup")
            or status not in ("PASS", "FAIL")):
        raise ValueError("Result does not match this release and reservation")
    name = f"round {int(row['round'])}" if phase == "round" else phase
    if phase != "cleanup" and status == "PASS" and not complete_evidence(row):
        raise ValueError(f"Cannot post incomplete {phase} evidence")
    if phase == "cleanup":
        name = "overall"
        status = row["overall"]
        if status not in ("PASS", "FAIL") or (
                status == "PASS" and (row["status"] != "PASS"
                                      or row["rounds"] < 1)):
            raise ValueError("Invalid overall result")
    title = f"{line} · {name} · {status} · {digest[7:19]} · {job}"
    # Preserve the card keys of reservations recorded before attempt IDs.
    if "attempt" in row:
        title += f"/{UUID(str(row['attempt']))}"
    url = f"https://testflinger.canonical.com/jobs/{job}"
    body = [f"[Testflinger reservation]({url})",
            f"Upstream `{row['upstream']}`", f"ROCK `{row['rock']}`",
            f"Cluster `{row.get('fsid', 'not deployed')}`",
            f"{row['started']} to {row['ended']}"]
    if "cycles" in row:
        body.append(f"{row['cycles']} verified RADOS cycles "
                    f"in {row['seconds']:.1f} seconds")
    if phase == "cleanup":
        body.append(f"Cleanup {row['status']} after {row['rounds']} rounds")
    if row.get("running_digest"):
        body.append(f"Running manifest `{row['running_digest']}`")
    if row.get("service_drift"):
        body.append("Check daemon placement, status and digest for "
                    + ", ".join(row["service_drift"]))
    for check, result in row["checks"].items():
        body.append(f"- {result} — {check}")
    return title, "\n\n".join(body), status


def release_cards(rows, line, job):
    """Require one append-only run, including its unsuccessful phases."""
    cards = [card(row, line, job) for row in rows]
    if not rows:
        raise ValueError("No completed results yet")
    phases = [r["phase"] for r in rows]
    rounds = [r["round"] for r in rows if r["phase"] == "round"]
    expected = ["upstream"]
    # Robot can stop after deployment but before migration starts.
    if (rows[0]["status"] == "PASS" and len(rows) > 1
            and phases[1] != "cleanup"):
        expected.append("migration")
    if len(rows) > 1 and rows[1]["status"] == "PASS":
        expected.extend(["round"] * len(rounds))
    if phases[-1] == "cleanup":
        expected.append("cleanup")
        end = rows[-1]
        failed = any(r["status"] != "PASS" for r in rows)
        if end["rounds"] != len(rounds) or (end["overall"] == "PASS"
                                            and failed):
            raise ValueError("Overall verdict contradicts recorded results")
    if (phases != expected or rounds != list(range(1, len(rounds) + 1))
            or len({r.get("attempt") for r in rows}) != 1
            or len({(r["upstream"], r["rock"]) for r in rows}) != 1
            or len({r.get("fsid") for r in rows}) != 1
            or any(r.get("daemons") != rows[0].get("daemons") for r in rows
                   if r["phase"] != "cleanup" and r["status"] == "PASS")):
        raise ValueError("Missing, reordered or unrelated soak results")
    return cards


def card_key(title):
    # Status, digest and release are evidence. Never let a replay change them.
    parts = title.split(" · ")
    if len(parts) == 5:
        return parts[-1], parts[1]


def sync(project, line, cards, columns):
    """A retry after a partial write repairs the existing card's status."""
    existing, cursor = {}, None
    expected = {card_key(t): (t, body) for t, body, _ in cards}
    while True:
        board = graphql(QUERY, id=project, cursor=cursor)["node"]
        if not board or not board.get("field"):
            raise ValueError("Need an accessible project with a Status field")
        field = board["field"]
        options = {item["name"]: item["id"] for item in field["options"]}
        for item in board["items"]["nodes"]:
            content = item["content"] or {}
            title = content.get("title", "")
            key = card_key(title)
            # Check every page before the first write, including prior jobs.
            release = title.partition(" · ")[0]
            if (key and release in LINES and release != line
                    and (content.get("body") or "").startswith(
                        "[Testflinger reservation](")):
                raise ValueError(f"Project already has {release} soak results")
            if key in expected:
                if (title in existing
                        or expected[key] != (title, content.get("body"))):
                    raise ValueError("Conflicting evidence for this job")
                existing[title] = item
        page = board["items"]["pageInfo"]
        if not page["hasNextPage"]:
            break
        cursor = page["endCursor"]
    desired = set(columns.values())
    if len(desired) != 2 or not desired <= options.keys():
        raise ValueError("Project needs distinct pass and fail Status options")
    for title, body, status in cards:
        item = existing.get(title)
        if item is None:
            result = graphql(ADD, id=project, title=title, body=body)
            item = result["addProjectV2DraftIssue"]["projectItem"]
            existing[title] = dict(item, content=dict(body=body))
        current = item.get("fieldValueByName") or {}
        option = options[columns[status]]
        if current.get("optionId") != option:
            reply = graphql(SET, id=project, item=item["id"],
                            field=field["id"], option=option)
            updated = reply["updateProjectV2ItemFieldValue"]["projectV2Item"]
            if updated["id"] != item["id"]:
                raise RuntimeError("Project updated the wrong item")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for line in LINES:
        parser.add_argument(f"--{line}-project", required=True, metavar="ID",
                            help=f"ProjectV2 node ID for {line}")
    parser.add_argument("--line", required=True, choices=LINES)
    parser.add_argument("--job", required=True, type=UUID)
    parser.add_argument("--passed", default="Pass")
    parser.add_argument("--failed", default="Fail")
    parser.add_argument("--follow", action="store_true")
    parser.add_argument("--host", help="Read results over SSH")
    parser.add_argument("ledger", type=Path, help="Local copy of rounds.jsonl")
    args = parser.parse_args()
    projects = {line: getattr(args, f"{line}_project") for line in LINES}
    if (len(set(projects.values())) != len(LINES)
            or not all(re.fullmatch(r"\S+", p) for p in projects.values())):
        parser.error("Give each release a distinct project ID")
    job = str(args.job)
    previous = None
    while True:
        try:
            if args.host:
                data = subprocess.check_output(
                    ["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                     "-oForwardAgent=no", "--", args.host, "sudo", "-n", "cat",
                     f"/var/lib/ceph-soak/{job}-{args.line}/rounds.jsonl"],
                    timeout=45)
                if args.ledger.exists() and not data.startswith(
                        args.ledger.read_bytes()):
                    raise ValueError("Remote record changed or was truncated")
            else:
                data = args.ledger.read_bytes()
            if not data.endswith(b"\n"):
                raise RuntimeError("Waiting for a complete record")
            if data != previous:
                rows = [json.loads(s) for s in data.splitlines()]
                cards = release_cards(rows, args.line, job)
                if args.host:
                    temp = args.ledger.with_suffix(".tmp")
                    temp.write_bytes(data)
                    temp.replace(args.ledger)
                sync(projects[args.line], args.line, cards,
                     {"PASS": args.passed, "FAIL": args.failed})
                previous = data
                print(f"Synced {len(cards)} cards for {job}", flush=True)
                if rows[-1]["phase"] == "cleanup":
                    break
            if not args.follow:
                break
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            if not args.follow:
                raise
            print(f"Project sync pending ({type(exc).__name__})", flush=True)
        time.sleep(60)


if __name__ == "__main__":
    main()
