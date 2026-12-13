"""Simulate the published Edge receipt and an old publisher's stale rerun."""

from copy import deepcopy
from unittest.mock import Mock

from BetaFixture import BetaFixture


def publisher_history(line):
    history = BetaFixture()
    history.configure_beta_fixture("ghcr.io/canonical/ceph")
    version = {"tentacle": "20.2.4", "squid": "19.2.3"}[line]
    previous, current = ("sha256:" + digit * 64 for digit in "ab")
    history.add_edge_receipt(f"{version}-amd64-20261204T004000000Z", previous)
    history.add_edge_receipt(f"{version}-amd64-20261204T014000000Z", current)
    for receipt in history.receipts:
        original = receipt["tag_name"]
        tag = original.replace("/tentacle/", f"/{line}/")
        receipt["tag_name"] = tag
        history.refs[tag] = history.refs.pop(original)
    for run in history.runs.values():
        run["head_branch"] = "main" if line == "tentacle" else "stable/squid"
    history.line = line
    history.current = current
    history.previous = previous
    history.registry = Mock(repo="ghcr.io/canonical/ceph")
    history.registry.manifest.side_effect = lambda ref, optional=False: (
        previous if ref in {f"{line}-beta", f"{line}-beta-amd64"} else current,
        "application/vnd.oci.image.manifest.v1+json",
    )
    history.registry.config.return_value = {
        "os": "linux",
        "architecture": "amd64",
        "config": {"Labels": {
            "ceph": "True", "org.opencontainers.image.version": version,
        }},
    }
    return history


def add_stale_rerun(history):
    original = history.jobs["1"][0]
    rerun = dict(
        original, run_attempt=2, conclusion="skipped",
        started_at="2026-12-04T03:00:00Z", completed_at="2026-12-04T03:00:01Z",
        steps=[],
    )
    history.jobs["1"].insert(0, rerun)
    history.runs["1", 2] = dict(history.runs["1", 1], run_attempt=2)


def exclude_original_success(history, problem):
    original = history.jobs["1"][-1]
    if problem == "skipped":
        original["conclusion"] = "skipped"
    elif problem == "different time":
        history.receipts[-1]["published_at"] = "2026-12-04T01:00:20Z"
    elif problem == "ambiguous":
        duplicate = deepcopy(original)
        duplicate["run_attempt"] = 2
        history.jobs["1"].append(duplicate)
    else:
        raise AssertionError(problem)


def resolve_standard(history):
    return history.beta.resolve(history.registry, history.api, history.line)
