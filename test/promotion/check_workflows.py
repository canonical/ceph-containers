"""Check release policy at the Actions boundary, not YAML formatting."""
from pathlib import Path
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

    def test_beta_uses_the_pinned_digest_and_only_the_writer_can_write(self):
        beta = load("promote_tentacle_beta.yaml")
        self.assertEqual(set(beta["on"]), {"schedule", "workflow_dispatch"})
        jobs = beta["jobs"]
        preflight = jobs["promotion-registry-tests"]
        self.assertEqual(preflight["uses"], REGISTRY_TESTS)
        resolve = jobs["resolve"]
        self.assertEqual(resolve["needs"], "promotion-registry-tests")
        self.assertNotIn("if", resolve)
        pin = next(item for item in resolve["steps"]
                   if item.get("id") == "pin")
        self.assertEqual(pin["run"].split(), [
            "python3", "scripts/promote-tentacle-beta", "resolve",
        ])
        for name in ("image", "digest"):
            self.assertEqual(resolve["outputs"][name],
                             f"${{{{ steps.pin.outputs.{name} }}}}")
        self.assertEqual(jobs["qualify"]["needs"], "resolve")
        self.assertEqual(jobs["qualify"]["with"]["image"],
                         "${{ needs.resolve.outputs.image }}")
        self.assertEqual(jobs["qualify"]["uses"],
                         "./.github/workflows/cephadm_feature_smoke.yaml")
        writer = jobs["publish"]
        self.assertEqual(set(writer["needs"]), {"resolve", "qualify"})
        self.assertIn("needs.qualify.result == 'success'", writer["if"])
        self.assertIn("github.ref == 'refs/heads/main'", writer["if"])
        self.assertIn("github.repository == 'canonical/ceph-containers'",
                      writer["if"])
        self.assertEqual(writer["concurrency"]["cancel-in-progress"], "false")
        writer_step = "Publish and verify only the two Tentacle beta aliases"
        publish_step = step(writer, writer_step)
        env = publish_step["env"]
        self.assertEqual(env["DIGEST"], "${{ needs.resolve.outputs.digest }}")
        self.assertEqual(env["SMOKE_RESULT"], "${{ needs.qualify.result }}")
        self.assertEqual({name for name, job in jobs.items()
                          if job["permissions"].get("packages") == "write"},
                         {"publish"})
        for name in ("qualify", "publish"):
            self.assertNotIn("always()", jobs[name]["if"])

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
        self.assertEqual(set(rehearsal["on"]), {"workflow_dispatch"})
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
            self.assertNotIn("if", jobs[job])  # Also runs on no-change.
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
