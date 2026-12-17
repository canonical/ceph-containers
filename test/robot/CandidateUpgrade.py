"""Roll the live Cephadm fixture to a pinned Beta manifest."""
import json

from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn

from cephadm_fixture import beta_target_digest, upgrade_in_progress, wait_for


@library(scope="SUITE", auto_keywords=False)
class CandidateUpgrade:
    @keyword("Upgrade To Pinned Beta")
    def upgrade_to_pinned_beta(self, reference):
        cluster = BuiltIn().get_library_instance("CephadmSteps").cluster
        self.roll_to_image(cluster, reference)

    @staticmethod
    def roll_to_image(cluster, reference, before_start=None):
        digest = beta_target_digest(reference)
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
        if before_start is not None:
            before_start(target)
        cluster.ceph("orch", "upgrade", "start", "--image", target)

        with cluster.cmd.activity("Waiting for the Cephadm rolling upgrade"):
            wait_for("Cephadm upgrade completion",
                     lambda: not upgrade_in_progress(
                         cluster.ceph(*status_args), target),
                     timeout=2700, interval=15)
        # Idle also means stopped. 'global' is a config section, not a
        # daemon entity accepted by 'config get'. Keep other options private.
        settings = json.loads(cluster.ceph(
            "config", "dump", "--format=json", sensitive=True))
        images = [row["value"] for row in settings
                  if row["section"] == "global" and not row["mask"]
                  and row["name"] == "container_image"]
        if images != [target]:
            raise ValueError("Cephadm upgrade ended before setting the "
                             f"target image: {images!r}")
        with cluster.cmd.activity("Checking the upgraded Cephadm daemons"):
            wait_for("Cephadm daemons on the target digest",
                     lambda: cluster.beta_cluster_digest(target) == digest,
                     timeout=600)
        cluster.image = target
