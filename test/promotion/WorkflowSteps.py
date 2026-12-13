"""Robot keywords for the checked-in release workflow definitions."""

from pathlib import Path

import yaml
from robot.api.deco import keyword
from robot.utils.asserts import assert_equal


WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"
REGISTRY_TESTS = "./.github/workflows/tentacle_promotion_registry_tests.yaml"


def load(name):
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def step(job, name):
    return next(item for item in job["steps"] if item.get("name") == name)


class WorkflowSteps:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def the_workflow_file(self, name):
        self.name = name
        assert (WORKFLOWS / name).is_file(), name

    @keyword
    def the_workflow_is_parsed(self):
        self.workflow = load(self.name)
        self.jobs = self.workflow["jobs"]

    @keyword
    def the_parsed_workflow(self):
        return self.workflow

    @keyword
    def the_canary_setup_steps(self):
        return load("canary-test-config/action.yaml")["runs"]["steps"]

    @keyword
    def only_main_can_start_the_edge_writer(self):
        edge = self.workflow
        assert_equal(edge["on"]["push"], {"branches": ["main"]})
        assert_equal(set(edge["on"]), {"push", "workflow_dispatch"})
        jobs = edge["jobs"]
        preflight = jobs["promotion-registry-tests"]
        assert_equal(preflight["uses"], REGISTRY_TESTS)
        assert_equal(preflight["permissions"], {"contents": "read"})
        assert (
            "github.repository == 'canonical/ceph-containers'"
            in preflight["if"]
        )
        assert "github.ref == 'refs/heads/main'" in preflight["if"]

    @keyword
    def edge_admission_requires_a_successful_registry_preflight(self):
        jobs = self.jobs
        assert_equal(
            jobs["release_to_registry"]["needs"], "promotion-registry-tests"
        )
        assert_equal(jobs["admit"]["needs"], "release_to_registry")
        assert_equal(jobs["publish_receipt"]["needs"], "admit")
        # Without an override, Actions requires successful dependencies.
        for name in ("release_to_registry", "admit"):
            assert "if" not in jobs[name]
        assert "always()" not in jobs["publish_receipt"]["if"]

    @keyword
    def admission_uses_the_digest_verified_before_publication(self):
        jobs = self.jobs
        stage = jobs["release_to_registry"]
        assert_equal(
            stage["outputs"]["digest"], "${{ steps.revision.outputs.digest }}"
        )
        assert_equal(
            stage["outputs"]["revision"], "${{ steps.revision.outputs.tag }}"
        )
        qualify = next(
            item for item in stage["steps"] if item.get("id") == "revision"
        )
        assert "continue-on-error" not in qualify
        assert_equal(qualify["env"]["REPO"], "ghcr.io/canonical/ceph")
        assert_equal(
            qualify["run"].strip().splitlines()[-1],
            "bash scripts/qualify-tentacle-edge "
            '"$REPO" "$revision" "$VERSION"',
        )
        assert "GITHUB_OUTPUT" not in qualify["run"]
        assert "--all-tags" not in str(stage["steps"])
        admit = step(
            jobs["admit"], "Prepare inventory release before moving edge"
        )
        assert_equal(
            admit["env"]["DIGEST"],
            "${{ needs.release_to_registry.outputs.digest }}",
        )

    @keyword
    def only_an_admitted_release_can_publish_its_receipt(self):
        edge = self.workflow
        jobs = self.jobs
        final = jobs["publish_receipt"]
        assert "needs.admit.outputs.release != ''" in final["if"]
        assert_equal(
            final["steps"][0]["env"]["TAG"],
            "${{ needs.admit.outputs.release }}",
        )
        assert "--latest=false" in final["steps"][0]["run"]
        assert_equal(edge["concurrency"]["cancel-in-progress"], "false")

    @keyword
    def the_pilot_sends_the_pinned_image_to_cephadm(self):
        beta = self.workflow
        assert_equal(set(beta["on"]), {"schedule", "workflow_dispatch"})
        jobs = beta["jobs"]
        preflight = jobs["promotion-registry-tests"]
        assert_equal(preflight["uses"], REGISTRY_TESTS)
        resolve = jobs["resolve"]
        assert_equal(resolve["needs"], "promotion-registry-tests")
        assert "if" not in resolve
        pin = next(
            item for item in resolve["steps"] if item.get("id") == "pin"
        )
        assert_equal(
            pin["run"].split(),
            [
                "python3",
                "scripts/promote-tentacle-beta",
                "resolve",
            ],
        )
        for name in ("image", "digest"):
            assert_equal(
                resolve["outputs"][name],
                f"${{{{ steps.pin.outputs.{name} }}}}",
            )
        assert_equal(jobs["qualify"]["needs"], "resolve")
        assert_equal(
            jobs["qualify"]["with"]["image"],
            "${{ needs.resolve.outputs.image }}",
        )
        assert_equal(
            jobs["qualify"]["uses"],
            "./.github/workflows/cephadm_feature_smoke.yaml",
        )

    @keyword
    def only_main_can_publish_after_a_successful_smoke(self):
        jobs = self.jobs
        writer = jobs["publish"]
        assert_equal(set(writer["needs"]), {"resolve", "qualify"})
        assert "needs.qualify.result == 'success'" in writer["if"]
        assert "github.ref == 'refs/heads/main'" in writer["if"]
        assert (
            "github.repository == 'canonical/ceph-containers'" in writer["if"]
        )
        assert_equal(writer["concurrency"]["cancel-in-progress"], "false")
        writer_step = "Publish and verify only the two Tentacle beta aliases"
        publish_step = step(writer, writer_step)
        env = publish_step["env"]
        assert_equal(env["DIGEST"], "${{ needs.resolve.outputs.digest }}")
        assert_equal(env["SMOKE_RESULT"], "${{ needs.qualify.result }}")

    @keyword
    def only_the_writer_has_package_write_access(self):
        jobs = self.jobs
        assert_equal(
            {
                name
                for name, job in jobs.items()
                if job["permissions"].get("packages") == "write"
            },
            {"publish"},
        )
        for name in ("qualify", "publish"):
            assert "always()" not in jobs[name]["if"]

    @keyword
    def pull_requests_run_the_registry_suite_read_only(self):
        canary = self.workflow
        assert "CephadmFeatureSmoke" not in canary["jobs"]
        check = canary["jobs"]["promotion-registry-tests"]
        assert "pull_request" in canary["on"]
        assert_equal(check["uses"], REGISTRY_TESTS)
        assert_equal(check["permissions"], {"contents": "read"})
        assert "if" not in check
        suite = load(Path(REGISTRY_TESTS).name)
        assert_equal(suite["permissions"], {"contents": "read"})

    @keyword
    def the_rook_preflight_should_gate_cluster_setup(self):
        job = self.jobs["smoke"]
        steps = job["steps"]
        setup = next(
            i
            for i, s in enumerate(steps)
            if s.get("uses") == "./.github/workflows/canary-test-config"
        )
        preflight, live = [
            i
            for i, s in enumerate(steps)
            if "test/robot/rook_smoke.robot" in s.get("run", "")
        ]
        assert preflight < setup < live
        assert "--include preflight" in steps[preflight]["run"]
        assert "--include live" in steps[live]["run"]
        for i in (preflight, setup, live):
            assert "continue-on-error" not in steps[i]
            assert "if" not in steps[i]

    @keyword(
        "Both Rook phases should check the same image and retain their reports"
    )
    def check_rook_inputs_and_reports(self):
        job = self.jobs["smoke"]
        assert_equal(job["env"]["CEPH_IMAGE"], "${{ inputs.image }}")
        assert_equal(job["env"]["LINE"], "${{ inputs.line }}")
        for item in job["steps"]:
            script = item.get("run", "")
            if "test/robot/rook_smoke.robot" in script:
                assert "IMAGE:$CEPH_IMAGE" in script
                assert "LINE:$LINE" in script
                assert "--outputdir" in script
        upload = next(
            s
            for s in job["steps"]
            if s.get("uses", "").startswith("actions/upload-artifact@")
        )
        assert_equal(upload["if"], "always()")
        assert_equal(upload["with"]["path"], "${{ runner.temp }}/rook-smoke")

    @keyword
    def manual_qualification_is_read_only_on_main(self):
        rehearsal = self.workflow
        assert_equal(set(rehearsal["on"]), {"workflow_dispatch"})
        inputs = rehearsal["on"]["workflow_dispatch"]["inputs"]
        assert_equal(set(inputs), {"line"})
        assert_equal(
            inputs["line"]["options"], ["tentacle", "squid", "quincy"]
        )
        assert (
            "github.ref == 'refs/heads/main'"
            in rehearsal["jobs"]["resolve"]["if"]
        )
        jobs = rehearsal["jobs"]
        assert_equal(set(jobs), {"resolve", "cephadm", "rook", "evidence"})
        assert_equal(rehearsal["permissions"], {"contents": "read"})
        for job in jobs.values():
            perms = job.get("permissions", {})
            assert all(perm == "read" for perm in perms.values()), perms

    @keyword
    def cephadm_and_rook_receive_the_same_pinned_image(self):
        jobs = self.jobs
        pin = next(
            step
            for step in jobs["resolve"]["steps"]
            if step.get("id") == "pin"
        )
        assert_equal(pin["run"], 'python3 scripts/ceph_release.py "$LINE"')
        assert_equal(pin["env"]["LINE"], "${{ inputs.line }}")
        assert_equal(
            jobs["resolve"]["outputs"]["image"],
            "${{ steps.pin.outputs.image }}",
        )
        for job, workflow in (
            ("cephadm", "cephadm_feature_smoke.yaml"),
            ("rook", "rook_image_smoke.yaml"),
        ):
            assert_equal(jobs[job]["needs"], "resolve")
            assert_equal(jobs[job]["uses"], f"./.github/workflows/{workflow}")
            expected = {"image": "${{ needs.resolve.outputs.image }}"}
            if job == "rook":
                expected["line"] = "${{ needs.resolve.outputs.line }}"
            assert_equal(jobs[job]["with"], expected)
            assert "if" not in jobs[job]
            assert_equal(load(workflow)["permissions"], {"contents": "read"})

    @keyword
    def evidence_records_the_subject_and_both_results_even_on_failure(self):
        jobs = self.jobs
        evidence = jobs["evidence"]
        assert_equal(set(evidence["needs"]), {"resolve", "cephadm", "rook"})
        assert_equal(evidence["if"], "always()")
        env = evidence["steps"][0]["env"]
        assert_equal(env["SUBJECT"], "${{ toJSON(needs.resolve.outputs) }}")
        for job in ("resolve", "cephadm", "rook"):
            assert_equal(env[job.upper()], "${{ needs." + job + ".result }}")
        upload = next(s for s in evidence["steps"] if "uses" in s)
        assert upload["uses"].startswith("actions/upload-artifact@")
        assert_equal(upload["with"]["path"], "qualification.json")
