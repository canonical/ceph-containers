"""Check release policy at the Actions boundary, not YAML formatting."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"
REGISTRY_TESTS = "./.github/workflows/tentacle_promotion_registry_tests.yaml"


def load(name):
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def step(job, name):
    return next(item for item in job["steps"] if item.get("name") == name)


class ReleaseWorkflowTests(unittest.TestCase):
    def test_legacy_publishers_are_gone(self):
        for name in ("publish_release.yaml", "publish_hotfix.yaml"):
            with self.subTest(name=name):
                self.assertFalse((WORKFLOWS / name).exists())

    def test_edge_preflight_and_admission(self):
        edge = load("publish_edge.yaml")
        self.assertEqual(edge["on"]["push"], {"branches": ["main"]})
        self.assertEqual(set(edge["on"]), {"push", "workflow_dispatch"})
        jobs = edge["jobs"]
        preflight = jobs["promotion-registry-tests"]
        self.assertEqual(preflight["uses"], REGISTRY_TESTS)
        self.assertEqual(preflight["permissions"], {"contents": "read"})
        self.assertIn("github.repository == 'canonical/ceph-containers'",
                      preflight["if"])
        self.assertIn("github.ref == 'refs/heads/main'", preflight["if"])
        self.assertEqual(jobs["release_to_registry"]["needs"],
                         "promotion-registry-tests")
        self.assertEqual(jobs["admit"]["needs"], "release_to_registry")
        self.assertEqual(jobs["publish_receipt"]["needs"], "admit")
        # Without an override, Actions requires successful dependencies.
        for name in ("release_to_registry", "admit"):
            self.assertNotIn("if", jobs[name])
        self.assertNotIn("always()", jobs["publish_receipt"]["if"])
        stage = jobs["release_to_registry"]
        self.assertEqual(stage["outputs"]["digest"],
                         "${{ steps.revision.outputs.digest }}")
        self.assertEqual(stage["outputs"]["revision"],
                         "${{ steps.revision.outputs.tag }}")
        qualify = next(item for item in stage["steps"]
                       if item.get("id") == "revision")
        self.assertNotIn("continue-on-error", qualify)
        self.assertEqual(qualify["env"]["REPO"], "ghcr.io/canonical/ceph")
        self.assertEqual(qualify["run"].strip().splitlines()[-1],
                         'bash scripts/qualify-tentacle-edge '
                         '"$REPO" "$revision" "$VERSION"')
        self.assertNotIn("GITHUB_OUTPUT", qualify["run"])
        self.assertNotIn("--all-tags", str(stage["steps"]))
        admit = step(jobs["admit"],
                     "Prepare inventory release before moving edge")
        self.assertEqual(admit["env"]["DIGEST"],
                         "${{ needs.release_to_registry.outputs.digest }}")
        final = jobs["publish_receipt"]
        self.assertIn("needs.admit.outputs.release != ''", final["if"])
        self.assertEqual(final["steps"][0]["env"]["TAG"],
                         "${{ needs.admit.outputs.release }}")
        self.assertIn("--latest=false", final["steps"][0]["run"])
        self.assertEqual(edge["concurrency"]["cancel-in-progress"], "false")

    def test_only_main_can_publish_verified_qualification_results(self):
        self.assertFalse((WORKFLOWS / "promote_tentacle_beta.yaml").exists())
        beta = load("promote_beta.yaml")
        self.assertEqual(set(beta["on"]), {"schedule", "workflow_dispatch"})
        self.assertEqual(beta["permissions"], {})
        manual = beta["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(manual, load("qualify_beta.yaml")["on"][
            "workflow_dispatch"]["inputs"])
        jobs = beta["jobs"]
        self.assertEqual(jobs["promotion-registry-tests"]["uses"],
                         REGISTRY_TESTS)
        call = jobs["qualification"]
        self.assertEqual(call["needs"], "promotion-registry-tests")
        self.assertEqual(call["uses"], "./.github/workflows/qualify_beta.yaml")
        self.assertEqual(call["with"]["skip_unchanged"], "true")
        self.assertEqual(call["with"]["line"],
                         "${{ github.event_name == 'schedule' && "
                         "'tentacle' || inputs.line }}")
        writer = jobs["publish"]
        self.assertEqual(writer["needs"], "qualification")
        self.assertEqual({part.strip() for part in writer["if"].split("&&")}, {
            "github.repository == 'canonical/ceph-containers'",
            "github.ref == 'refs/heads/main'",
            "(github.event_name == 'schedule' || "
            "github.event_name == 'workflow_dispatch')",
            "needs.qualification.result == 'success'",
            "needs.qualification.outputs.state == 'qualify'",
            "needs.qualification.outputs.cephadm == 'success'",
            "needs.qualification.outputs.rook == 'success'",
        })
        self.assertEqual(writer["concurrency"], {
            "group": "ceph-${{ inputs.line || 'tentacle' }}-beta-writer",
            "cancel-in-progress": "false",
        })
        publish = step(writer, "Publish and verify the qualified Beta digest")
        self.assertEqual(publish["run"], "python3 scripts/promote-beta")
        env = publish["env"]
        self.assertEqual(env["LINE"], call["with"]["line"])
        for key in ("SUBJECT", "CEPHADM_RESULT", "ROOK_RESULT"):
            field = key.split("_")[0].lower()
            expected = "${{ needs.qualification.outputs." + field + " }}"
            self.assertEqual(env[key], expected)
        self.assertEqual({name for name, job in jobs.items()
                          if job["permissions"].get("packages") == "write"},
                         {"publish"})
        self.assertEqual(writer["steps"][-1]["with"]["path"],
                         "publication.json")

    def test_qualification_evidence_and_no_change_policy(self):
        job = load("qualify_beta.yaml")["jobs"]["evidence"]
        record, upload, gate = job["steps"]
        for state, skip, cephadm, rook, passed in [
                ("qualify", True, "success", "success", True),
                ("qualify", True, "failure", "success", False),
                ("qualify", True, "success", "cancelled", False),
                ("qualify", True, "skipped", "skipped", False),
                ("no-change", True, "skipped", "skipped", True),
                ("no-change", False, "skipped", "skipped", False),
                ("no-change", False, "success", "success", True)]:
            with tempfile.TemporaryDirectory() as directory:
                subject = {"image": "image", "line": "squid", "state": state}
                env = {
                    **os.environ, "GITHUB_SERVER_URL": "https://github.com",
                    "GITHUB_REPOSITORY": "canonical/ceph-containers",
                    "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
                    "GITHUB_SHA": "a" * 40, "GITHUB_OUTPUT": "outputs",
                    "GITHUB_STEP_SUMMARY": "summary",
                    "SUBJECT": json.dumps(subject, indent=2),
                    "RESOLVE": "success", "SKIP_UNCHANGED": json.dumps(skip),
                    "CEPHADM": cephadm, "ROOK": rook,
                }
                subprocess.run(["bash", "-eu", "-c", record["run"]],
                               cwd=directory, env=env, check=True)
                path = Path(directory) / upload["with"]["path"]
                proof = json.loads(path.read_text())
                self.assertEqual(proof["subject"], subject)
                self.assertEqual(proof["results"], {
                    "resolve": "success", "cephadm": cephadm, "rook": rook})
                lines = (Path(directory) / "outputs").read_text().splitlines()
                outputs = dict(line.split("=", 1) for line in lines)
                self.assertEqual(json.loads(outputs["subject"]), subject)
                self.assertEqual(outputs["cephadm"], cephadm)
                self.assertEqual(outputs["rook"], rook)
                result = subprocess.run(["bash", "-eu", "-c", gate["run"]],
                                        cwd=directory, env=env,
                                        capture_output=True)
                self.assertEqual(result.returncode == 0, passed, result.stderr)

    def test_canary_runs_the_read_only_registry_suite(self):
        canary = load("build_and_test.yaml")
        check = canary["jobs"]["promotion-registry-tests"]
        self.assertIn("pull_request", canary["on"])
        self.assertEqual(check["uses"], REGISTRY_TESTS)
        self.assertEqual(check["permissions"], {"contents": "read"})
        self.assertNotIn("if", check)
        suite = load(Path(REGISTRY_TESTS).name)
        self.assertEqual(suite["permissions"], {"contents": "read"})

    def test_manual_rehearsal_records_both_smokes_on_one_admission(self):
        rehearsal = load("qualify_beta.yaml")
        self.assertEqual(set(rehearsal["on"]),
                         {"workflow_dispatch", "workflow_call"})
        inputs = rehearsal["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), {"line"})
        self.assertEqual(inputs["line"]["options"],
                         ["tentacle", "squid", "quincy"])
        self.assertIn("github.ref == 'refs/heads/main'",
                      rehearsal["jobs"]["resolve"]["if"])
        jobs = rehearsal["jobs"]
        self.assertEqual(set(jobs), {"resolve", "cephadm", "rook", "evidence"})
        self.assertEqual(rehearsal["permissions"], {"contents": "read"})
        for job in jobs.values():
            perms = job.get("permissions", {})
            self.assertTrue(all(perm == "read" for perm in perms.values()))
        pin = next(step for step in jobs["resolve"]["steps"]
                   if step.get("id") == "pin")
        self.assertEqual(pin["run"],
                         'python3 scripts/ceph_release.py "$LINE"')
        self.assertEqual(pin["env"]["LINE"], "${{ inputs.line }}")
        self.assertEqual(jobs["resolve"]["outputs"]["image"],
                         "${{ steps.pin.outputs.image }}")
        for job, workflow in (("cephadm", "cephadm_feature_smoke.yaml"),
                              ("rook", "rook_image_smoke.yaml")):
            self.assertEqual(jobs[job]["needs"], "resolve")
            self.assertEqual(jobs[job]["uses"],
                             f"./.github/workflows/{workflow}")
            expected = {"image": "${{ needs.resolve.outputs.image }}"}
            if job == "rook":
                expected["line"] = "${{ needs.resolve.outputs.line }}"
            self.assertEqual(jobs[job]["with"], expected)
            self.assertEqual(jobs[job]["if"], "${{ !inputs.skip_unchanged || "
                             "needs.resolve.outputs.state == 'qualify' }}")
            self.assertEqual(load(workflow)["permissions"],
                             {"contents": "read"})
        evidence = jobs["evidence"]
        self.assertEqual(set(evidence["needs"]),
                         {"resolve", "cephadm", "rook"})
        self.assertEqual(evidence["if"], "always()")
        env = evidence["steps"][0]["env"]
        self.assertEqual(env["SUBJECT"],
                         "${{ toJSON(needs.resolve.outputs) }}")
        for job in ("resolve", "cephadm", "rook"):
            self.assertEqual(env[job.upper()],
                             "${{ needs." + job + ".result }}")
        upload = next(s for s in evidence["steps"] if "uses" in s)
        self.assertTrue(upload["uses"].startswith("actions/upload-artifact@"))
        self.assertEqual(upload["with"]["path"], "qualification.json")


if __name__ == "__main__":
    unittest.main()
