"""Feed Ceph and Skopeo responses to the production upgrade keyword."""
from contextlib import nullcontext
from itertools import count
import json
from pathlib import Path
from unittest.mock import Mock, patch

from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn

import cephadm_fixture


@library(auto_keywords=False)
class UpgradeFixture:
    @keyword
    def a_stable_cluster(self, line, stable, beta, mirror, fault=""):
        robot = BuiltIn()
        output = Path(robot.get_variable_value("${OUTPUT DIR}"))
        cluster = cephadm_fixture.Cluster(None, output, beta_line=line)
        robot.get_library_instance("CephadmSteps").cluster = cluster
        cluster.image = stable
        cluster.cmd = Mock(run=self.reply)
        cluster.cmd.activity.side_effect = lambda _: nullcontext()
        self.commands = []
        idle = ("There are no upgrades in progress currently."
                if line == "tentacle" else json.dumps(dict(
                    in_progress=False, is_paused=False, message="")))
        target = stable if fault == "wrong-target" else mirror
        rolling = dict(in_progress=True, is_paused=fault == "paused",
                       message="", target_image=target)
        self.status = iter((idle, json.dumps(rolling), idle))
        running = stable if fault == "stale-daemons" else mirror
        rows = [dict(daemon_type=kind, daemon_id=node, hostname=node,
                     status_desc="running", container_image_digests=[running])
                for kind, replicas in (("mon", 3), ("mgr", 2), ("osd", 3))
                for node in cluster.nodes[:replicas]]
        if fault == "missing-daemon":
            rows.pop()
        quorum = cluster.nodes[:2] if fault == "quorum" else cluster.nodes
        up = 2 if fault == "osd-down" else 3
        self.replies = {
            ("copy", f"docker://{beta}", f"docker://{mirror}"): "",
            ("inspect", f"docker://{mirror}"): json.dumps(
                dict(Digest=beta.split("@")[1], Labels={"ceph": "True"})),
            ("orch", "upgrade", "start", "--image", mirror): "Upgrade started",
            ("config", "dump", "--format=json"): json.dumps([
                dict(section="mgr", name="container_image", mask="",
                     value=mirror),
                dict(section="global", name="container_image",
                     mask="host:other" if fault == "masked" else "",
                     value=stable if fault == "wrong-image" else mirror)]),
            ("orch", "ps", "--refresh", "--format=json"): json.dumps(rows),
            ("quorum_status", "--format=json"): json.dumps(
                dict(quorum_names=quorum)),
            ("status", "--format=json"): json.dumps(dict(osdmap=dict(
                num_osds=3, num_up_osds=up, num_in_osds=3))),
        }
        return cluster, self.commands

    def reply(self, argv, **_):
        if argv[0] == "lxc":
            command = tuple(argv[argv.index("ceph") + 1:])
        elif "copy" in argv:
            command = ("copy", *argv[-2:])
        else:
            command = ("inspect", argv[-1])
        self.commands.append(command)
        if command == ("orch", "upgrade", "status", "--format=json"):
            return next(self.status)
        return self.replies[command]

    @keyword
    def the_upgrade_is_attempted(self, beta):
        clock = Mock()
        # Keep the real polling loop and drive its deadlines without sleeping.
        clock.monotonic.side_effect = count(0, 300)
        with patch.object(cephadm_fixture, "time", clock):
            BuiltIn().run_keyword("Upgrade To Pinned Beta", beta)
