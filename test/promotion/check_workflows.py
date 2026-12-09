"""Check release policy at the Actions boundary, not YAML formatting."""
from pathlib import Path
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
        self.assertNotIn("if", check)
        for name in ("CephadmTest", "RookTest"):
            with self.subTest(name=name):
                self.assertEqual(set(canary["jobs"][name]["needs"]),
                                 {"build-rock", "flake8-lint"})
        suite = load(Path(REGISTRY_TESTS).name)
        self.assertEqual(suite["permissions"], {"contents": "read"})


if __name__ == "__main__":
    unittest.main()
