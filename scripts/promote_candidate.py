"""Verify this run's qualification and optionally advance one Candidate."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from beta_evidence import read_archive
from candidate import resolve
from ceph_release import (GITHUB_REPO, IMAGE_REPO, RELEASES, SOURCE,
                          PromotionError, Registry, read_aliases, require)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test/robot"))
from run_candidate import live_evidence  # noqa: E402


def qualification(line, ref):
    """Rebuild phase results from Robot reports and the original samples."""
    name = f"{line}-candidate-{ref['run_id']}-{ref['attempt']}"
    data = read_archive(ref["artifact_id"], name, ref["run_id"],
                        ref["workflow_sha"])
    with ZipFile(data) as archive:
        require(len(set(archive.namelist())) == len(archive.namelist()),
                "duplicate Candidate archive member")

        def read(path, limit=65536):
            require(archive.getinfo(path).file_size <= limit,
                    f"oversized Candidate record: {path}")
            return archive.read(path)

        inputs = json.loads(read("inputs.json"))
        record = json.loads(read("qualification.json"))
        evidence = {}
        for client in ("rook", "cephadm"):
            report = read(f"{client}/output.xml", 64 * 1024 * 1024)
            suite, = ElementTree.fromstring(report).findall("./suite")
            test, = suite.findall("test")
            require(client in [tag.text for tag in test.findall("tag")]
                    and test.find("status").get("status") == "PASS"
                    and suite.find("status").get("status") == "PASS",
                    f"missing passing {client} Robot result")
            samples = read(f"{client}/samples.jsonl", 1024 * 1024)
            rows = [json.loads(row) for row in samples.splitlines()]
            if client == "cephadm" and inputs["stable"]:
                evidence["upgrade"] = live_evidence(
                    "upgrade", rows[:1], inputs, evidence)
                rows = rows[1:]
            evidence[client] = live_evidence(client, rows, inputs, evidence)
    results = dict(rook="PASS", cephadm="PASS",
                   upgrade="PASS" if inputs["stable"] else "SKIP")
    require(record["passed"] is True
            and record == dict(inputs, evidence=evidence, results=results,
                               passed=True), "inconsistent Candidate results")
    return inputs, evidence, results


def promote(registry, line, artifact_id, attempt, publish=False):
    env = os.environ
    run, current, sha = (env["GITHUB_RUN_ID"], env["GITHUB_RUN_ATTEMPT"],
                         env["GITHUB_SHA"])
    require(line in RELEASES and SOURCE.fullmatch(sha)
            and all(re.fullmatch("[1-9][0-9]*", n)
                    for n in (run, attempt, current))
            and int(attempt) <= int(current), "invalid Candidate run")
    if publish:
        caller = (f"{GITHUB_REPO}/.github/workflows/qualify_candidate.yaml"
                  "@refs/heads/main")
        require(env.get("GITHUB_REPOSITORY") == GITHUB_REPO
                and env.get("GITHUB_REF") == "refs/heads/main"
                and env.get("GITHUB_WORKFLOW_REF") == caller
                and env.get("GITHUB_EVENT_NAME") in ("workflow_dispatch",
                                                     "schedule")
                and env.get("DRY_RUN") == "false",
                "publication requires a publishing run on canonical main")
    ref = dict(run_id=run, attempt=attempt, workflow_sha=sha,
               artifact_id=artifact_id)
    inputs, evidence, results = qualification(line, ref)
    beta = inputs["publication"]
    alias = f"{line}-candidate"
    previous, = read_aliases(registry, (alias,), optional=True)
    # Revalidate all Beta proof and both channels under the Beta writer lock.
    fresh = resolve(registry, line, beta["run_id"], beta["attempt"])
    require(inputs == fresh, "Beta publication or Stable baseline changed")
    digest = beta["digest"]
    result = dict(line=line, alias=alias, digest=digest, previous=previous,
                  qualification=ref, beta_id=inputs["publication_id"],
                  beta_run=beta["run_id"], beta_attempt=beta["attempt"],
                  stable_tags=inputs["stable_tags"],
                  skip_reason=inputs["skip_reason"],
                  evidence=evidence, results=results)
    if publish:
        if previous != digest:
            registry.tag(digest, alias)
        require(registry.manifest(alias)[0] == digest,
                "Candidate verification failed")
        mode = "verified-only" if previous == digest else "written"
        result.update(mode=mode, verified=True, run_id=run, attempt=current,
                      workflow_sha=sha)
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("line", choices=RELEASES)
    cli.add_argument("artifact_id")
    cli.add_argument("attempt")
    cli.add_argument("--publish", action="store_true")
    args = cli.parse_args(argv)
    try:
        result = promote(Registry(IMAGE_REPO), args.line, args.artifact_id,
                         args.attempt, args.publish)
    except (PromotionError, BadZipFile, ElementTree.ParseError, KeyError,
            TypeError, ValueError, AttributeError, IndexError) as error:
        cli.error(str(error))
    report = json.dumps(result, indent=2)
    print(report)
    if args.publish:
        Path("publication.json").write_text(report + "\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        ref = result["qualification"]
        url = (f"https://github.com/{GITHUB_REPO}/actions/runs/"
               f"{ref['run_id']}/artifacts/{ref['artifact_id']}")
        with open(summary, "a") as log:
            print(f"### {result['alias']} ({result.get('mode', 'dry run')})",
                  f"Beta digest `{result['digest']}`",
                  f"Previous Candidate `{result['previous']}`",
                  f"[Qualification evidence]({url})", sep="\n\n", file=log)


if __name__ == "__main__":
    main()
