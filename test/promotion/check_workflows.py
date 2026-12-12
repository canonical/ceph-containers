"""Check release policy at the Actions boundary, not YAML formatting."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"
REGISTRY_TESTS = "./.github/workflows/squid_edge_registry_tests.yaml"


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
        self.assertEqual(edge["on"]["push"], {"branches": ["stable/squid"]})
        self.assertEqual(set(edge["on"]), {"push", "workflow_dispatch"})
        jobs = edge["jobs"]
        preflight = jobs["edge-registry-tests"]
        self.assertEqual(preflight["uses"], REGISTRY_TESTS)
        self.assertEqual(preflight["permissions"], {"contents": "read"})
        self.assertIn("github.repository == 'canonical/ceph-containers'",
                      preflight["if"])
        self.assertIn("github.ref == 'refs/heads/stable/squid'",
                      preflight["if"])
        self.assertEqual(jobs["release_to_registry"]["needs"],
                         "edge-registry-tests")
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
                         'bash scripts/qualify-squid-edge '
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

    def test_stable_squid_does_not_own_beta(self):
        self.assertFalse((WORKFLOWS / "promote_squid_beta.yaml").exists())

    def test_canary_runs_the_read_only_registry_suite(self):
        canary = load("build_and_test.yaml")
        check = canary["jobs"]["edge-registry-tests"]
        self.assertIn("pull_request", canary["on"])
        self.assertEqual(check["uses"], REGISTRY_TESTS)
        self.assertEqual(check["permissions"], {"contents": "read"})
        for job in ("edge-registry-tests", "build-rock", "flake8-lint"):
            self.assertEqual(canary["jobs"][job]["if"],
                             "${{ !inputs.qualify_squid_beta }}")
        for name in ("CephadmTest", "RookTest"):
            with self.subTest(name=name):
                self.assertEqual(set(canary["jobs"][name]["needs"]),
                                 {"build-rock", "flake8-lint"})
        suite = load(Path(REGISTRY_TESTS).name)
        self.assertEqual(suite["permissions"], {"contents": "read"})

    def test_beta_is_an_opt_in_read_only_dispatch(self):
        canary = load("build_and_test.yaml")
        inputs = canary["on"]["workflow_dispatch"]["inputs"]
        option = inputs["qualify_squid_beta"]
        self.assertEqual((option["type"], option["default"]),
                         ("boolean", "false"))
        entry = canary["jobs"]["qualify-squid-beta"]
        self.assertEqual(
            entry["if"], "github.event_name == 'workflow_dispatch' "
            "&& inputs.qualify_squid_beta")
        self.assertEqual(entry["uses"],
                         "./.github/workflows/qualify_squid_beta.yaml")
        self.assertEqual(entry["permissions"],
                         {"contents": "read", "actions": "read"})
        rehearsal = load("qualify_squid_beta.yaml")
        self.assertEqual(set(rehearsal["on"]), {"workflow_call"})
        self.assertEqual(rehearsal["permissions"], {"contents": "read"})
        jobs = rehearsal["jobs"]
        self.assertEqual(set(jobs), {"resolve", "cephadm", "rook", "evidence"})
        pin = next(s for s in jobs["resolve"]["steps"] if s.get("id") == "pin")
        self.assertEqual(pin["run"], "python3 test/scripts/squid_edge.py")
        for key in ("digest", "image", "revision", "source", "edge_run",
                    "receipt"):
            self.assertEqual(jobs["resolve"]["outputs"][key],
                             "${{ steps.pin.outputs." + key + " }}")
        for key, workflow in (("cephadm", "cephadm_feature_smoke.yaml"),
                              ("rook", "rook_image_smoke.yaml")):
            self.assertEqual(jobs[key]["needs"], "resolve")
            self.assertEqual(jobs[key]["with"],
                             {"image": "${{ needs.resolve.outputs.image }}"})
            self.assertEqual(jobs[key]["uses"],
                             "./.github/workflows/" + workflow)
            self.assertNotIn("if", jobs[key])
            smoke = load(workflow)
            self.assertEqual(set(smoke["on"]), {"workflow_call"})
            self.assertEqual(smoke["permissions"], {"contents": "read"})
            for job in smoke["jobs"].values():
                self.assertNotIn("permissions", job)
        for job in jobs.values():
            self.assertTrue(all(value == "read" for value in
                                job.get("permissions", {}).values()))

    def test_rook_uses_supported_squid_pairing_and_csi_prerequisites(self):
        smoke = load("rook_image_smoke.yaml")["jobs"]["smoke"]
        self.assertEqual(smoke["env"]["ROOK_VERSION"], "v1.19.11")
        setup = next(s for s in smoke["steps"] if s.get("uses") ==
                     "./.github/workflows/canary-test-config")
        self.assertEqual(setup["with"]["rook-version"],
                         "${{ env.ROOK_VERSION }}")
        config = load("canary-test-config/action.yaml")
        self.assertEqual(config["inputs"]["rook-version"]["default"],
                         "v1.19.11")
        deploy = step(smoke, "Deploy a single-node cluster "
                      "with two disposable OSDs")
        self.assertIn('kubectl create -f "$examples/csi-operator.yaml"',
                      deploy["run"])

    def test_evidence_records_both_results_before_enforcing_success(self):
        evidence = load("qualify_squid_beta.yaml")["jobs"]["evidence"]
        self.assertEqual(evidence["if"], "always()")
        self.assertEqual(set(evidence["needs"]),
                         {"resolve", "cephadm", "rook"})
        record, upload, check = evidence["steps"]
        self.assertEqual(record["env"]["SUBJECT"],
                         "${{ toJSON(needs.resolve.outputs) }}")
        for name in evidence["needs"]:
            self.assertEqual(record["env"][name.upper()],
                             "${{ needs." + name + ".result }}")
        self.assertTrue(upload["uses"].startswith("actions/upload-artifact@"))
        self.assertEqual(upload["with"]["path"], "qualification.json")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = dict(os.environ, GITHUB_STEP_SUMMARY=f"{tmp.name}/summary",
                   GITHUB_SHA="test-sha", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_RUN_ID="123", GITHUB_SERVER_URL="https://github.com",
                   GITHUB_REPOSITORY="test/repo")
        for resolve, cephadm, rook, passes in [
                ("success", "success", "success", True),
                ("failure", "skipped", "skipped", False),
                ("success", "success", "failure", False),
                ("success", "cancelled", "success", False)]:
            with self.subTest(resolve=resolve, cephadm=cephadm, rook=rook):
                digest = "sha256:" + "a" * 64
                subject = {"digest": digest,
                           "image": "ghcr.io/canonical/ceph@" + digest}
                if resolve != "success":
                    subject = {}
                results = dict(resolve=resolve, cephadm=cephadm, rook=rook)
                env.update(SUBJECT=json.dumps(subject), RESOLVE=resolve,
                           CEPHADM=cephadm, ROOK=rook)
                subprocess.run(["bash", "-eo", "pipefail", "-c",
                                record["run"]], check=True, env=env,
                               cwd=tmp.name)
                path = Path(tmp.name) / "qualification.json"
                report = json.loads(path.read_text())
                self.assertEqual(report["subject"], subject)
                self.assertEqual(report["results"], results)
                result = subprocess.run(["bash", "-c", check["run"]],
                                        cwd=tmp.name, capture_output=True)
                self.assertEqual(result.returncode == 0, passes)


if __name__ == "__main__":
    unittest.main()
