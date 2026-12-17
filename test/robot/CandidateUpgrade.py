"""Roll the live Cephadm fixture to a pinned Beta manifest."""
from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn

from cephadm_fixture import beta_target_digest, upgrade_in_progress, wait_for


@library(scope="SUITE", auto_keywords=False)
class CandidateUpgrade:
    @keyword("Upgrade To Pinned Beta")
    def upgrade_to_pinned_beta(self, reference):
        digest = beta_target_digest(reference)
        cluster = BuiltIn().get_library_instance("CephadmSteps").cluster
        if cluster is None or not cluster.image:
            raise RuntimeError("Provision the Stable cluster before upgrading")
        repository, _, current_digest = cluster.image.partition("@")
        if current_digest == digest:
            raise ValueError("Stable and Beta must have different digests")

        target = f"{repository}@{digest}"
        status_args = ("orch", "upgrade", "status", "--format=json")
        if upgrade_in_progress(cluster.ceph(*status_args), target):
            raise ValueError("A Cephadm upgrade is already in progress")
        target = cluster.mirror_candidate(f"docker://{reference}", target)
        cluster.ceph("orch", "upgrade", "start", "--image", target)

        def complete():
            if upgrade_in_progress(cluster.ceph(*status_args), target):
                return False
            # Both a stopped and a completed upgrade report an idle status.
            configured = cluster.ceph(
                "config", "get", "global", "container_image").strip()
            if configured != target:
                raise ValueError("Cephadm upgrade ended before setting the "
                                 f"target image: {configured!r}")
            return True

        with cluster.cmd.activity("Waiting for the Cephadm rolling upgrade"):
            wait_for("Cephadm upgrade completion", complete,
                     timeout=2700, interval=15)
        with cluster.cmd.activity("Checking the upgraded Cephadm daemons"):
            wait_for("Cephadm daemons on the Beta digest",
                     lambda: cluster.beta_cluster_digest(target) == digest,
                     timeout=600)
        cluster.image = target
