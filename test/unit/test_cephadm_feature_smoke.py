"""Fast checks for the multi-node smoke harness; no LXD or Ceph required."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "test/robot/cephadm_fixture.py"
smoke = None
if SCRIPT.exists():
    spec = importlib.util.spec_from_file_location("smoke", SCRIPT)
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(smoke, "multi-node smoke harness is missing")

    def test_large_capacity(self):
        smoke.check_capacity(8, 32 * 1024**3, 60 * 1024**3, True)

    def test_managed_bridge_adds_no_extra_host_commands(self):
        cluster = smoke.Cluster(None, Path("."))
        cluster.lxc = mock.Mock(return_value="local\n")
        cluster.cmd.run = mock.Mock()
        with mock.patch.dict(smoke.os.environ, CEPH_SMOKE_NETWORK="lxd"):
            cluster.create_bridge()
        self.assertIn("ipv4.firewall=true", cluster.lxc.call_args.args)
        cluster.cmd.run.assert_not_called()
        self.assertEqual(cluster.cleanup_commands(), [
            ["lxc", "network", "delete", cluster.network]])

    def test_host_bridge_cleanup_mirrors_the_forwarding_rules(self):
        cluster = smoke.Cluster(None, Path("."))
        cluster.lxc = mock.Mock(return_value="local\n")
        cluster.cmd.run = mock.Mock()
        with mock.patch.dict(smoke.os.environ, CEPH_SMOKE_NETWORK="host"), \
                mock.patch.object(smoke.os, "geteuid", return_value=0):
            cluster.create_bridge()
        calls = cluster.cmd.run.call_args_list
        self.assertEqual(len(calls), 2)
        for call, cleanup in zip(calls, cluster.cleanup_commands()):
            self.assertEqual(call.args[0][:3], ["iptables", "-I", "FORWARD"])
            self.assertIn(cluster.network, call.args[0])
            self.assertEqual(cleanup, ["iptables", "-D", *call.args[0][2:]])

    def test_managed_bridge_rejects_a_remote_before_creation(self):
        cluster = smoke.Cluster(None, Path("."))
        cluster.lxc = mock.Mock(return_value="other\n")
        with mock.patch.dict(smoke.os.environ, CEPH_SMOKE_NETWORK="lxd"):
            with self.assertRaisesRegex(RuntimeError, "local LXD"):
                cluster.create_bridge()
        cluster.lxc.assert_called_once_with("remote", "get-default")
        self.assertEqual(cluster.cleanup_commands(), [])

    def test_insufficient_resources_fail_without_selecting_xlarge(self):
        for args in ((4, 32, 60, True), (8, 16, 60, True),
                     (8, 32, 20, True), (8, 32, 60, False)):
            with self.subTest(args=args), self.assertRaises(RuntimeError):
                cpu, mem, disk, kvm = args
                smoke.check_capacity(cpu, mem * 1024**3,
                                     disk * 1024**3, kvm)

    def test_service_matches_repo_digest_not_runtime_image_id(self):
        image = "registry.example/ceph@sha256:" + "a" * 64
        daemon = {"status_desc": "running", "container_image_name": image,
                  "container_image_digests": [image]}
        # Runtime image IDs may be config or manifest digests. Neither is
        # needed when the reported repository digest identifies the image.
        for image_id in ("a" * 64, "b" * 64, None):
            with self.subTest(image_id=image_id):
                daemon["container_image_id"] = image_id
                try:
                    ready = smoke.daemons_ready([daemon], 1, image)
                except RuntimeError as error:
                    self.fail(f"Correct repository digest rejected: {error}")
                self.assertTrue(ready)
        self.assertFalse(smoke.daemons_ready([], 1, image))
        self.assertFalse(smoke.daemons_ready([daemon], 2, image))
        stopped = dict(daemon, status_desc="starting")
        self.assertFalse(smoke.daemons_ready([stopped], 1, image))

    def test_image_name_alone_does_not_prove_actual_image(self):
        image = "registry.example/ceph@sha256:" + "a" * 64
        daemon = {"status_desc": "running", "container_image_name": image,
                  "container_image_id": "a" * 64}
        for digests in (None, [], image):
            daemon["container_image_digests"] = digests
            try:
                ready = smoke.daemons_ready([daemon], 1, image)
            except RuntimeError as error:
                self.fail(
                    f"Missing digest metadata should be pending: {error}")
            self.assertFalse(ready)
        daemon["container_image_digests"] = [
            "registry.example/ceph@sha256:" + "b" * 64]
        with self.assertRaisesRegex(RuntimeError, "candidate image"):
            smoke.daemons_ready([daemon], 1, image)

    def test_image_input_accepts_explicit_tags_and_digests(self):
        validate = getattr(smoke, "image_reference", None)
        self.assertIsNotNone(validate)
        for image in ("ghcr.io/canonical/ceph:tentacle-edge",
                      "registry.example:5000/team/ceph:v20.2.4",
                      "ghcr.io/canonical/ceph@sha256:" + "a" * 64):
            self.assertEqual(validate(image), image)
        for image in ("ceph:latest", "ghcr.io/canonical/ceph",
                      "https://ghcr.io/canonical/ceph:latest",
                      "user:password@registry.example/ceph:latest",
                      "ghcr.io/canonical/ceph:latest; echo injected",
                      "ghcr.io/canonical/ceph@sha256:short",
                      "ghcr.io/canonical/ceph:"):
            with self.subTest(image=image), \
                    self.assertRaises(argparse.ArgumentTypeError):
                validate(image)

    def test_tag_resolution_preserves_registry_port_and_explicit_digest(self):
        pin = getattr(smoke, "pinned_reference", None)
        self.assertIsNotNone(pin)
        digest = "sha256:" + "a" * 64
        self.assertEqual(pin("registry.example:5000/team/ceph:edge", digest),
                         "registry.example:5000/team/ceph@" + digest)
        explicit = "ghcr.io/canonical/ceph@" + digest
        self.assertEqual(pin(explicit, "sha256:" + "b" * 64), explicit)

    def test_registry_source_is_resolved_once_before_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                cluster = smoke.Cluster(None, Path(tmp),
                                        image="ghcr.io/canonical/ceph:edge")
            except TypeError:
                self.fail("Registry image input is not supported")
            data = {"Architecture": "amd64", "Os": "linux",
                    "Digest": "sha256:" + "a" * 64,
                    "Labels": {"ceph": "True"}}
            cluster.cmd.run = mock.Mock(return_value=json.dumps(data))
            source = cluster.resolve_source()
            self.assertEqual(source, "docker://ghcr.io/canonical/ceph@"
                             "sha256:" + "a" * 64)
            self.assertEqual(cluster.cmd.run.call_count, 1)
            self.assertEqual(cluster.source_metadata["requested_image"],
                             "ghcr.io/canonical/ceph:edge")
            self.assertEqual(cluster.source_metadata["source_image"],
                             source.removeprefix("docker://"))
            data["Architecture"] = "arm64"
            cluster.cmd.run.return_value = json.dumps(data)
            with self.assertRaisesRegex(RuntimeError, "linux/amd64"):
                cluster.resolve_source()
            data["Architecture"] = "amd64"
            data["Labels"] = None
            cluster.cmd.run.return_value = json.dumps(data)
            with self.assertRaisesRegex(RuntimeError, "ceph=True"):
                cluster.resolve_source()

    def test_registry_mirror_must_report_the_source_digest(self):
        digest = "sha256:" + "a" * 64
        source = f"docker://ghcr.io/canonical/ceph@{digest}"
        mirror = "registry.example:5000/canonical/ceph:candidate"
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            for reported in ("sha256:" + "b" * 64, None, digest):
                with self.subTest(reported=reported):
                    info = {"Labels": {"ceph": "True"}, "Digest": reported}
                    cluster.cmd.run = mock.Mock(
                        side_effect=["", json.dumps(info)])
                    if reported != digest:
                        with self.assertRaisesRegex(RuntimeError,
                                                    "mirror digest"):
                            cluster.mirror_candidate(source, mirror)
                    else:
                        actual = cluster.mirror_candidate(source, mirror)
                        repo = mirror.removesuffix(":candidate")
                        self.assertEqual(actual, f"{repo}@{digest}")
                    copy = cluster.cmd.run.call_args_list[0].args[0]
                    self.assertIn("--preserve-digests", copy)
                    self.assertEqual(copy[-2:], [source, f"docker://{mirror}"])

    def test_registry_mirror_rejects_a_source_without_at_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.cmd.run = mock.Mock()
            for source in ("docker://ghcr.io/canonical/ceph:edge",
                           "docker://sha256:" + "a" * 64):
                with self.subTest(source=source):
                    with self.assertRaisesRegex(RuntimeError,
                                                "must include its digest"):
                        cluster.mirror_candidate(source, "localhost/ceph:edge")
            cluster.cmd.run.assert_not_called()

    def test_archive_mirror_preserves_the_inspected_manifest(self):
        digest = "sha256:" + "a" * 64
        source = "oci-archive:candidate.rock"
        mirror = "registry.example:5000/canonical/ceph:candidate"
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(Path("candidate.rock"), Path(tmp))
            cluster.source_metadata = {"archive_digest": digest}
            info = {"Labels": {"ceph": "True"}, "Digest": digest}
            cluster.cmd.run = mock.Mock(side_effect=["", json.dumps(info)])
            self.assertEqual(cluster.mirror_candidate(source, mirror),
                             f"registry.example:5000/canonical/ceph@{digest}")
            self.assertIn("--preserve-digests",
                          cluster.cmd.run.call_args_list[0].args[0])
            info["Digest"] = "sha256:" + "b" * 64
            cluster.cmd.run = mock.Mock(side_effect=["", json.dumps(info)])
            with self.assertRaisesRegex(RuntimeError, "mirror digest"):
                cluster.mirror_candidate(source, mirror)

    def test_local_archive_selects_guest_and_records_file_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rock = root / "candidate.rock"
            rock.write_bytes(b"local archive fixture")
            for version, series, guest in (
                    ("17.2.9", "quincy", "ubuntu:22.04"),
                    ("19.2.3", "squid", "ubuntu:24.04"),
                    ("20.2.4", "tentacle", "ubuntu:26.04")):
                with self.subTest(version=version):
                    cluster = smoke.Cluster(rock, root)
                    info = {"Architecture": "amd64", "Os": "linux",
                            "Digest": "sha256:" + "a" * 64,
                            "Labels": {"ceph": "True",
                                       "org.opencontainers.image.version":
                                       version}}
                    cluster.cmd.run = mock.Mock(return_value=json.dumps(info))
                    source = f"oci-archive:{rock}"
                    self.assertEqual(cluster.resolve_source(), source)
                    self.assertEqual(cluster.cmd.run.call_args.args[0][-1],
                                     source)
                    self.assertEqual(cluster.series, series)
                    self.assertEqual(cluster.guest_image, guest)
                    checksum = hashlib.sha256(rock.read_bytes()).hexdigest()
                    self.assertEqual(cluster.source_metadata["sha256"],
                                     checksum)
                    self.assertEqual(cluster.source_metadata["archive_digest"],
                                     info["Digest"])

    def test_published_artifact_selects_guest_from_version_not_tag(self):
        digest = "sha256:" + "a" * 64
        with tempfile.TemporaryDirectory() as tmp:
            for version, label, series, guest in (
                    ("17.2.9", {"ceph": "True"}, "quincy", "ubuntu:22.04"),
                    ("19.2.3", {"ceph": "True"}, "squid", "ubuntu:24.04"),
                    ("20.2.4", {"ceph": "True"}, "tentacle", "ubuntu:26.04")):
                with self.subTest(series=series):
                    image = "ghcr.io/canonical/ceph@" + digest
                    cluster = smoke.Cluster(None, Path(tmp), image=image)
                    label["org.opencontainers.image.version"] = version
                    label["org.opencontainers.image.title"] = "ceph"
                    info = {"Architecture": "amd64", "Os": "linux",
                            "Digest": digest, "Labels": label}
                    cluster.cmd.run = mock.Mock(return_value=json.dumps(info))
                    try:
                        self.assertEqual(cluster.resolve_source(),
                                         "docker://" + image)
                        self.assertEqual(getattr(cluster, "series", None),
                                         series)
                        self.assertEqual(getattr(cluster, "guest_image", None),
                                         guest)
                    except RuntimeError as error:
                        self.fail(f"Published {series} rejected: {error}")

    def test_unlabelled_quincy_is_rejected_at_resolution_and_mirror(self):
        digest = "sha256:" + "a" * 64
        image = "ghcr.io/canonical/ceph@" + digest
        mirror = "registry.example:5000/canonical/ceph:candidate"
        info = {"Architecture": "amd64", "Os": "linux", "Digest": digest,
                "Labels": {"org.opencontainers.image.title": "ceph",
                           "org.opencontainers.image.version": "17.2.9"}}
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp), image=image)
            cluster.cmd.run = mock.Mock(return_value=json.dumps(info))
            with self.subTest(stage="resolve"):
                with self.assertRaisesRegex(RuntimeError, "ceph=True"):
                    cluster.resolve_source()
            cluster.cmd.run = mock.Mock(side_effect=["", json.dumps(info)])
            with self.subTest(stage="mirror"):
                with self.assertRaisesRegex(RuntimeError, "ceph=True"):
                    cluster.mirror_candidate(f"docker://{image}", mirror)

    def test_rgw_curl_uses_one_pinned_client_and_keeps_creds_off_argv(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.node = mock.Mock(return_value="\n200")
            for series in ("quincy", "squid", "tentacle"):
                with self.subTest(series=series):
                    cluster.series = series
                    client = getattr(cluster, "rgw_curl", None)
                    self.assertIsNotNone(client, "pinned RGW client missing")
                    self.assertEqual(client("-X", "GET", "https://rgw:8443/",
                                            credentials="access:secret"),
                                     "\n200")
                    args, kwargs = cluster.node.call_args
                    self.assertEqual(args[:3], (cluster.nodes[0], "docker",
                                                "run"))
                    self.assertEqual(args.count(smoke.RGW_CURL_IMAGE), 1)
                    self.assertRegex(smoke.RGW_CURL_IMAGE,
                                     r"@sha256:[0-9a-f]{64}$")
                    self.assertIn(f"{smoke.WORK}:{smoke.WORK}", args)
                    self.assertNotIn("access:secret", args)
                    self.assertEqual(kwargs, {
                        "input": 'user = "access:secret"\n',
                        "sensitive": True})

    def test_rgw_tls_uses_supplied_pem_only_on_legacy_releases(self):
        spec = getattr(smoke, "rgw_tls_spec", None)
        self.assertIsNotNone(spec, "release-specific RGW TLS is missing")
        self.assertEqual(spec("tentacle", 8443), {
            "ssl": True, "rgw_frontend_type": "beast",
            "rgw_frontend_port": 8443, "generate_cert": True})
        for series in ("quincy", "squid"):
            with self.subTest(series=series):
                self.assertEqual(spec(series, 8443, "test-pem"), {
                    "ssl": True, "rgw_frontend_type": "beast",
                    "rgw_frontend_port": 8443,
                    "rgw_frontend_ssl_certificate": "test-pem"})
                with self.assertRaisesRegex(ValueError, "PEM"):
                    spec(series, 8443)

    def test_osd_readiness_counts_up_and_in_not_only_total(self):
        status = {"osdmap": {"num_osds": 3, "num_up_osds": 2,
                             "num_in_osds": 3}}
        self.assertFalse(smoke.osds_ready(status, 3))
        status["osdmap"]["num_up_osds"] = 3
        self.assertTrue(smoke.osds_ready(status, 3))

    def test_wait_is_bounded(self):
        with self.assertRaisesRegex(TimeoutError, "never ready"):
            smoke.wait_for("never ready", lambda: False, timeout=0)

    def test_core_placement_waits_for_observed_daemons_on_each_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.image = "registry.example/ceph@sha256:" + "a" * 64
            cluster.ceph = mock.Mock()
            rows = [{"hostname": host, "status_desc": "running",
                     "container_image_digests": [cluster.image]}
                    for host in cluster.nodes]
            pending = dict(rows[2], status_desc="starting")
            for series in ("quincy", "squid", "tentacle"):
                with self.subTest(series=series):
                    cluster.series = series
                    cluster.ceph.reset_mock()
                    responses = iter((rows[:2], rows[:2] + [rows[1]],
                                      rows[:2] + [pending], rows))

                    def daemons(*args):
                        cluster.ceph.assert_not_called()
                        self.assertEqual(args, ("orch", "ps", "--daemon_type",
                                                "crash", "--refresh"))
                        return next(responses)

                    cluster.ceph_json = mock.Mock(side_effect=daemons)
                    place = getattr(cluster, "place_core_daemons", None)
                    self.assertIsNotNone(place, "placement gate is missing")
                    with mock.patch.object(smoke.time, "sleep"):
                        place()
                    self.assertEqual(cluster.ceph_json.call_count, 4)
                    self.assertEqual(cluster.ceph.call_args_list, [
                        mock.call("orch", "apply", "mon", "--placement",
                                  "3 " + " ".join(cluster.nodes)),
                        mock.call("orch", "apply", "mgr", "--placement",
                                  "2 " + " ".join(cluster.nodes[:2])),
                    ])

    def test_missing_daemon_times_out_without_placing_core_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.ceph = mock.Mock()
            cluster.ceph_json = mock.Mock(return_value=[])
            with mock.patch.object(smoke.time, "monotonic",
                                   side_effect=[0, 361]):
                with self.assertRaisesRegex(TimeoutError, cluster.nodes[2]):
                    cluster.place_core_daemons()
            cluster.ceph.assert_not_called()

    def test_only_reboot_quincy_gateway_if_the_module_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.node = mock.Mock(return_value="ready")
            cluster.script = mock.Mock()
            cluster.lxc = mock.Mock()
            gateway = cluster.nodes[1]
            cluster.prepare_iscsi_guest(gateway)
            cluster.series = "quincy"
            cluster.prepare_iscsi_guest(cluster.nodes[0])
            cluster.node.assert_not_called()
            cluster.prepare_iscsi_guest(gateway)
            cluster.lxc.assert_not_called()
            cluster.script.assert_not_called()
            cluster.node.side_effect = ["missing", "", "", ""]
            cluster.prepare_iscsi_guest(gateway)
            cluster.lxc.assert_called_once_with("restart", gateway,
                                                timeout=300)
            cluster.node.assert_called_with(gateway, "modprobe",
                                            "target_core_user")

    def test_candidate_uses_supported_ceph_image_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(Path("candidate.rock"), Path(tmp))
            cluster.image = "registry/ceph@sha256:candidate"
            calls = []
            cluster.ceph = lambda *args: calls.append(args)
            self.assertTrue(hasattr(cluster, "pin_image"))
            cluster.pin_image()
            self.assertEqual(calls, [("config", "set", "global",
                                      "container_image", cluster.image)])

    def test_stray_scan_command_is_specific_to_tentacle_guests(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(Path("candidate.rock"), Path(tmp))
            calls = []
            cluster.ceph = lambda *args: calls.append(args)
            for series in ("quincy", "squid"):
                cluster.series = series
                cluster.configure_stray_checks()
            self.assertEqual(calls, [])
            cluster.series = "tentacle"
            cluster.configure_stray_checks()
            self.assertEqual(calls, [(
                "config", "set", "mgr",
                "mgr/cephadm/stray_daemon_check_interval", "30")])

    def test_failure_report_does_not_include_sensitive_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            commands = smoke.Commands(Path(tmp))
            with self.assertRaises(RuntimeError) as raised:
                commands.run(["sh", "-c", "echo secret-value; exit 1"],
                             sensitive=True)
            self.assertNotIn("secret-value", str(raised.exception))
            self.assertNotIn("secret-value",
                             (Path(tmp) / "commands.log").read_text())

    def test_registered_secrets_redacted_from_logs_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            commands = smoke.Commands(Path(tmp))
            self.assertTrue(hasattr(commands, "secrets"))
            commands.secrets.add("secret-value")
            with self.assertRaises(RuntimeError) as raised:
                commands.run(["sh", "-c", "echo secret-value >&2; exit 1"])
            self.assertNotIn("secret-value", str(raised.exception))
            self.assertNotIn("secret-value",
                             (Path(tmp) / "commands.log").read_text())

    def test_only_failed_debug_runs_with_resources_are_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            should_retain = getattr(cluster, "should_retain", None)
            self.assertIsNotNone(should_retain, "fixture retention missing")
            self.assertFalse(should_retain("FAIL", retain_on_failure=True))
            # Provisioning can stop after creating only the bridge.
            cluster.network_created = True
            self.assertTrue(should_retain("FAIL", retain_on_failure=True))
            self.assertFalse(should_retain("FAIL", retain_on_failure=False))
            self.assertFalse(should_retain("PASS", retain_on_failure=True))

    def test_crash_summary_excludes_raw_trace_and_secrets(self):
        report = {
            "mgr_module": "nfs",
            "mgr_module_caller": "ActivePyModule::dispatch_remote probe",
            "mgr_python_exception": "ValueError",
            "process_name": "value=secret",
            "backtrace": [
                '  File "/root/secret/module.py", line 12, in probe\n'
                '    send("secret")',
                "ValueError: secret",
            ],
            "log": "secret",
        }
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            with mock.patch.object(cluster, "ceph",
                                   return_value=json.dumps([report])) as ceph:
                summary, = cluster.crash_reports()
            ceph.assert_called_once_with("crash", "ls", "--format=json",
                                         timeout=30, sensitive=True)
            self.assertEqual(summary["frames"], [("module.py", "12", "probe")])
            for key in ("mgr_module", "mgr_module_caller",
                        "mgr_python_exception"):
                self.assertEqual(summary[key], report[key])
            self.assertNotIn("secret", json.dumps(summary))
            with mock.patch.object(cluster, "ceph", return_value="{}"):
                with self.assertRaises(ValueError):
                    cluster.crash_reports()

    def test_manager_journal_distinguishes_clean_and_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.node = mock.Mock(return_value="manager started\n")
            self.assertEqual(cluster.manager_diagnostics(),
                             {"frames": [], "exceptions": [], "calls": []})
            self.assertNotIn("--grep", cluster.node.call_args.args)
            self.assertTrue(cluster.node.call_args.kwargs["sensitive"])
            cluster.node.return_value = ""
            with self.assertRaises(RuntimeError):
                cluster.manager_diagnostics()
            cluster.node.return_value = (
                '  File "/private/module.py", line 7, in start\n'
                'AttributeError: private data\n'
                'Exception calling notify on balancer\n')
            self.assertEqual(cluster.manager_diagnostics(), {
                "frames": [("module.py", "7", "start")],
                "exceptions": ["AttributeError"],
                "calls": [("notify", "balancer")],
            })

    def test_health_sample_combines_cluster_and_each_guest_spool(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            health = {"status": "HEALTH_WARN",
                      "checks": {"RECENT_CRASH": {"detail": "private"}}}
            cluster.ceph = mock.Mock(side_effect=[
                json.dumps(health), '[{"crash_id": "abc", "archived": true}]'])
            cluster.node = mock.Mock(side_effect=["", "path/to/meta", ""])
            sample = cluster.health_sample()
            self.assertEqual(sample["crash_hosts"], [cluster.nodes[1]])
            self.assertEqual(sample["crashes"], 1)
            self.assertEqual(sample["checks"], ["RECENT_CRASH"])
            path = Path(tmp) / "ceph-health-samples.jsonl"
            self.assertEqual(json.loads(path.read_text()), sample)
            self.assertNotIn("private", path.read_text())

    def test_fixture_time_source_only_serves_the_other_guests(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(None, Path(tmp))
            cluster.ips = dict(zip(cluster.nodes, ["10.0.0.1", "10.0.0.2",
                                                   "10.0.0.3"]))
            cluster.put = mock.Mock()
            cluster.node = mock.Mock()
            cluster.sync_clocks()
            seed, *peers = cluster.put.call_args_list
            self.assertEqual(seed.args[2].splitlines(), [
                "local stratum 10", "bindaddress 10.0.0.1",
                "allow 10.0.0.2", "allow 10.0.0.3"])
            for peer in peers:
                self.assertIn("server 10.0.0.1 iburst", peer.args[2])
            self.assertEqual(
                [c.args[0] for c in cluster.node.call_args_list
                 if c.args[1] == "chronyc"], cluster.nodes[1:])

    def test_diagnostics_dont_export_service_specs_or_other_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            cluster = smoke.Cluster(Path("candidate.rock"), Path(tmp))
            cluster.image = "candidate"
            calls = []
            cluster.cmd.run = lambda args, **kw: calls.append(args) or "{}"
            cluster.diagnostics()
            self.assertFalse(any("orch ls" in " ".join(args)
                                 for args in calls))
            listing = next(args for args in calls
                           if args[:2] == ["lxc", "list"])
            self.assertIn(cluster.prefix, listing)
            self.assertNotIn("--format=json", listing)


if __name__ == "__main__":
    unittest.main()
