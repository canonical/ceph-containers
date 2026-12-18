"""Run the soak suite with a virtual clock and simulated services."""
from contextlib import ExitStack
from datetime import datetime, timezone
from functools import wraps
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import ssl
import subprocess
import sys
from tempfile import mkdtemp
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn

ROOT = Path(__file__).resolve().parents[2]
ROBOT = ROOT / "test/robot"
sys.path.insert(0, str(ROBOT))
sys.path.insert(0, str(ROOT / "scripts"))
import soak_board as board  # noqa: E402
import soak_log  # noqa: E402
import start_stable  # noqa: E402
import provision_stable  # noqa: E402
import StableSoak as stable  # noqa: E402

StableSoak = stable.StableSoak


def simulate(folder, fault, job, line):
    import robot
    source, target_version = {
        "tentacle": ("20.2.4", "20.2.4"),
        "squid": ("19.2.3", "19.2.3"),
        "quincy": ("17.2.8", "17.2.9"),
    }[line]
    clock = Mock()
    clock.time.return_value = clock.monotonic.return_value = 1000
    end = datetime.fromtimestamp(1000 + 7 * 86400, timezone.utc).isoformat()
    upstream = "quay.io/ceph/ceph@sha256:" + "a" * 64
    rock = "ghcr.io/canonical/ceph@sha256:" + "b" * 64
    fsid = str(uuid4())
    nodes = ["a", "b", "c"]
    counts = dict(mon=3, mgr=2, osd=3, crash=3, mds=1, rgw=1, nfs=1,
                  iscsi=1, **{"cephfs-mirror": 1, "rbd-mirror": 1})
    cluster = None
    events = []

    def rows(*args):
        if args == ("mon", "dump"):
            secure = {"name": "aes256k"}
            allowed = [secure]
            if (fault.startswith("cipher-") and cluster.image == rock
                    and ("restored" not in events or fault == "cipher-stale")):
                allowed.append({"name": "aes"})
            return dict(fsid=fsid, auth_service_cipher=secure,
                        auth_preferred_cipher=secure,
                        auth_allowed_ciphers=allowed)
        if args == ("health", "detail"):
            if "restored" in events:
                return dict(status="HEALTH_OK", checks={}, mutes=[])
            names = ["AUTH_INSECURE_KEYS_ALLOWED",
                     "AUTH_INSECURE_KEYS_CREATABLE"]
            if fault == "cipher-legacy":
                names.append("AUTH_INSECURE_CLIENT_KEY_TYPE")
            return dict(status="HEALTH_WARN",
                        mutes=["x"] if fault == "cipher-mute" else [],
                        checks={name: {"muted": False} for name in names})
        if args[0] == "status":
            changed = fault == "fsid" and cluster.image != upstream
            if fault == "replaced" and events.count("io") == 55:
                changed = True
            return dict(fsid=str(uuid4()) if changed else fsid,
                        osdmap=dict(num_osds=3, num_up_osds=3, num_in_osds=3))
        if args[0] == "quorum_status":
            return {"quorum_names": nodes}
        return [dict(daemon_type=t, daemon_id=n, daemon_name=f"{t}.{n}",
                     hostname=n, status_desc="running",
                     container_image_digests=[
                         upstream if fault == "stalled" and t == "rgw"
                         else cluster.image])
                for t, count in counts.items() for n in nodes[:count]]

    def provision(self):
        nonlocal cluster
        events.append("deploy")
        cluster = self.cluster
        cluster.image, cluster.nodes = upstream, nodes
        cluster.ceph_json = rows
        restore = ("mon", "set", "auth_allowed_ciphers", "aes256k")
        cluster.ceph = lambda *args: events.append(
            "restored" if args == restore else "unexpected command")
        cluster.node = Mock()
        self.journal.run.update(fsid=fsid, version=target_version)
        self._check_version("ceph version " + source, upstream=True)

    def upgrade(c, target, check):
        c.node.return_value = "ceph version " + target_version
        if fault == "old-library":
            # Run the actual preflight against the same script on all guests.
            # Only the last guest has the incompatible OSD class.
            binary = Path(folder) / "cephadm"
            binary.write_text("cephadm")
            checksum = hashlib.sha256(binary.read_bytes()).hexdigest()
            c.node.side_effect = [c.node.return_value, checksum]

            def probe(host, script, digest, **kwargs):
                events.append("probe-" + host)
                package = Path(folder) / host / "cephadmlib" / "daemons"
                package.mkdir(parents=True)
                method = "def rotate_osd_lv_keyring(self): pass"
                (package / "ceph.py").write_text(
                    "class OSD:\n    " + ("pass" if host == "c" else method))
                subprocess.run(
                    ["bash", "-euo", "pipefail", "-s", "--", digest],
                    cwd=Path(folder) / host, check=True, text=True,
                    input=script.replace("/usr/sbin/cephadm", str(binary)))

            c.script = probe
        check(target)
        if fault == "mixed-owners":
            for call in c.node.call_args_list:
                if "usermod" in call.args:
                    events.append(" ".join(call.args))
        events.append("migrate")
        if fault == "missing":
            counts["rgw"] = 0
        c.image = upstream if fault == "old-digest" else target
        if fault == "stalled":
            raise TimeoutError("Upgrade did not converge")

    def exercise(self, image):
        events.append("io")
        first = events.count("io") == 1
        with self.samples.open("a") as stream:
            for due in range(0, 10801, 300):
                if fault == "missing-sample" and first and due == 300:
                    continue
                sample = dict(phase=f"sample-{due}", client="cephadm",
                              fsid=fsid, health="HEALTH_OK",
                              source=upstream.split("@")[1],
                              digest=rock.split("@")[1], object=str(uuid4()),
                              time=clock.monotonic() + due + 1, elapsed=due,
                              cycles=due // 30 * 25)
                print(json.dumps(sample), file=stream)
        clock.monotonic.return_value += 10800
        return 10800, 8999 if fault == "short" and first else 9000

    def manager(self):
        if (fault == "late" and self.journal.rounds == 55
                and events.count("io") == 54):
            clock.monotonic.return_value += 10800

    def nfs(self):
        if fault == "lost" and events.count("io") == 55:
            raise AssertionError("Corrupt persistent NFS baseline")
        if fault == "nfs" and self.journal.rounds == 1:
            raise AssertionError("Bad fresh NFS readback")

    def finish(self, status):
        events.append("cleanup")
        if fault == "cleanup":
            raise RuntimeError("Cannot remove cluster")

    def replace(stack, method, fn):
        original = getattr(StableSoak, method)

        @wraps(original)
        def stub(*args, **kwargs):
            return fn(*args, **kwargs)

        stack.enter_context(patch.object(StableSoak, method, stub))

    with ExitStack() as stack:
        stack.enter_context(patch.object(soak_log, "time", clock))
        stack.enter_context(patch.object(stable, "time", clock))
        stack.enter_context(patch.object(stable.CandidateUpgrade,
                                         "roll_to_image", upgrade))
        probe = stack.enter_context(patch.object(stable, "CandidateSoak"))
        probe.return_value.exercise_the_cluster.side_effect = (
            lambda image: exercise(probe.return_value, image))
        for method in """
            enrolled_hosts rbd_pool rbd_replicas
            import_rbd filesystem s3_bucket upload_s3 nfs_export
            write_nfs dashboard_user enable_prometheus rbd_mirror_pool
            deploy_rbd_mirror cephfs_snapshot_mirroring deploy_cephfs_mirror
            _prepare_monitors iscsi_pool deploy_iscsi beta_health _fuse
            check_rbd check_cephfs check_s3 dashboard_login verify_dashboard
            scrape_prometheus verify_metrics verify_rbd_mirror
            verify_cephfs_mirror verify_iscsi
        """.split():
            replace(stack, method, lambda *args: None)
        replace(stack, "provision_upstream", provision)
        replace(stack, "manager_available", manager)
        replace(stack, "check_nfs", nfs)
        replace(stack, "finish", finish)
        if fault == "stop-before-migration":
            replace(stack, "start_phase",
                    lambda *_: signal.raise_signal(signal.SIGINT))
        if fault == "stop-at-fsync":
            fsync = os.fsync

            def stop_at_round_write(fd):
                fsync(fd)
                if events[-1:] == ["io"]:
                    events.append("interrupt")
                    signal.raise_signal(signal.SIGINT)

            stack.enter_context(patch.object(os, "fsync", stop_at_round_write))
        code = robot.run(str(ROBOT / "stable_soak.robot"), outputdir=folder,
                         log=None, report=None, variable=[
                             "LINE:" + line, "UPSTREAM:" + upstream,
                             "ROCK:" + rock,
                             "EXPIRES:" + end, "JOB:" + job])
    (Path(folder) / "events.json").write_text(json.dumps(events))
    return code


@library(auto_keywords=False)
class SoakFixture:
    @keyword
    def a_week_on_testflinger(self, fault=""):
        self.job = str(uuid4())
        self.fault = fault
        self.cards = []
        self.projects = []
        output = BuiltIn().get_variable_value("${OUTPUT DIR}")
        self.folder = Path(mkdtemp(dir=output))

    @keyword
    def a_runner_with_reports(self):
        source = self.folder / "runner"
        source.mkdir()
        (source / "rounds.jsonl").write_text("first\n")
        (source / "round-1.jsonl").write_text("sample\n")
        (source / "credential.key").write_text("private")
        (source / "src").mkdir()
        (source / "src/config.json").write_text("private")
        ssh = self.folder / "ssh"
        ssh.write_text("""#!/usr/bin/env bash
set -eu
while [[ $1 == -o* ]]; do shift; done
if [[ $1 == -l ]]; then
    [[ $2 == ubuntu && $3 == 192.0.2.1 && $4 == "sudo -n rsync" ]]
    [[ ${!#} == "/var/lib/ceph-soak/$JOB/" ]]
    shift 4
    exec rsync "${@:1:$#-1}" "$SOURCE/"
fi
[[ $1 == ubuntu@192.0.2.1 ]]
shift
unit=ceph-soak-$JOB.service
inv=0123456789abcdef0123456789abcdef
case $1 in
    systemctl)
        [[ $3 == "$unit" ]]
        echo "ActiveState=$STATE"
        if [[ $STATE == active ]]; then echo "InvocationID=$inv"; fi
        if [[ $STATE == restarting ]]; then
            echo "InvocationID=${inv//0/1}"
        fi;;
    sudo)
        [[ $3 == journalctl && ${!#} == "_SYSTEMD_INVOCATION_ID=$inv" ]]
        echo "$JOURNAL";;
    *) exit 1;;
esac
""")
        ssh.chmod(0o700)

    @keyword
    def collect_results(self, state, line="", journal="Runner journal"):
        source = self.folder / "runner"
        if line:
            (source / "round-1.jsonl").write_text(line)
        if state != "active":
            (source / "rounds.jsonl").write_text("first\nsecond\n")
            (source / "report.html").write_text("Final report")
        destination = self.folder / "copy"
        job = f"{self.job}-{line}" if line else self.job
        args = ["--line", line] if line else []
        env = dict(os.environ, STATE=state, SOURCE=str(source), JOB=job,
                   JOURNAL=journal,
                   PATH=str(self.folder) + os.pathsep + os.environ["PATH"])
        subprocess.run([ROOT / "scripts/collect-soak", self.job,
                        "ubuntu@192.0.2.1", destination, *args],
                       check=True, env=env, timeout=15)
        return str(destination / job)

    @keyword
    def soak_unit_options(self):
        command = start_stable.START.split("\nsystemd-run ", 1)[1]
        args = shlex.split(command.replace("\\\n", " "))
        return args[:args.index("/var/lib/ceph-soak/host-venv/bin/python")]

    @keyword
    def check_lease(self, state, seconds, job="same"):
        spec = dict(job_id=self.job, job_queue="ceph-qa-1",
                    provision_data={"distro": "noble"})
        expiry = datetime.fromtimestamp(1000 + int(seconds), timezone.utc)
        cancel = self.job if job == "same" else str(uuid4())
        output = (f"You can now connect to ubuntu@192.0.2.1\n"
                  f"Reservation expires at: [{expiry.isoformat()}]\n"
                  f"testflinger-cli cancel {cancel}")
        result = dict(job_state=state, provision_status=0,
                      reserve_output=output)
        with patch("stable_host.time", Mock(time=lambda: 1000)):
            return provision_stable.reservation(self.job, spec, result)

    @keyword
    def three_vms_on_one_lxd_pool(self, fault=""):
        c = self.lab = stable.SoakCluster(None, self.folder)
        c.lxc = Mock()
        c.ceph = Mock()
        c.create_guests()

        def lsblk(host, *args):
            i = c.nodes.index(host)
            disk = dict(path="/dev/sdc", serial=f"lxd_osd{i}", type="disk",
                        size=8 * stable.GIB, ro=False, fstype=None,
                        mountpoint=None)
            other = dict(disk, serial="extra", path="/dev/sdb")
            root = dict(disk, serial="lxd_root", path="/dev/sda")
            if i == 2 and fault:
                if fault == "duplicate":
                    other["serial"] = disk["serial"]
                else:
                    disk.update(json.loads(fault))
            return json.dumps(dict(blockdevices=[root, other, disk]))

        c.node = lsblk

    @keyword
    def select_osd_disks(self):
        self.lab.deploy_osds()

    @keyword
    def osd_commands(self):
        return [call.args for call in self.lab.ceph.call_args_list]

    @keyword
    def volume_commands(self):
        return [call.args for call in self.lab.lxc.call_args_list
                if call.args[:2] == ("storage", "volume")]

    @keyword
    def bootstrap_quincy(self, bridge, third):
        c = stable.SoakCluster(None, self.folder, beta_line="quincy")
        c.ips = dict(zip(c.nodes, ("10.103.82.106", "10.103.82.216", third)))
        c.lxc = Mock(return_value=bridge)
        c.put, c.node = Mock(), Mock()
        c.bootstrap()
        return (c.lxc.call_args.args, c.put.call_args.args,
                c.node.call_args.args)

    @keyword
    def prepare_gateway(self, line, index, driver):
        cluster = stable.SoakCluster(None, self.folder, beta_line=line)
        cluster.lxc = Mock()
        cluster.script = Mock()
        cluster.node = Mock(return_value=driver)
        with patch.object(stable.Cluster, "prepare_guest"):
            cluster.prepare_guest(cluster.nodes[int(index)])
        scripts = [call.args[1] for call in cluster.script.call_args_list]
        drivers = [call.args[-1] for call in cluster.node.call_args_list
                   if call.args[1] == "modprobe"]
        return scripts, cluster.lxc.call_count, drivers

    @keyword
    def exercise_quincy_s3(self):
        requests = []

        class Gateway(BaseHTTPRequestHandler):
            def do_PUT(self):
                size = int(self.headers.get("Content-Length", 0))
                data = self.rfile.read(size)
                auth = self.headers["Authorization"]
                signed = auth.split("SignedHeaders=")[1].split(",")[0]
                requests.append((self.command, signed.split(";"),
                                 self.headers["x-amz-content-sha256"],
                                 hashlib.sha256(data).hexdigest()))
                body = b"original" if self.command == "GET" else b""
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_DELETE = do_PUT

        def transfer(_, action, src, dst):
            if action == "pull":
                shutil.copyfile(root / Path(src).name, dst)
            else:
                shutil.copyfile(src, root / Path(dst).name)

        root = self.folder
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                        "-nodes", "-subj", "/CN=localhost", "-addext",
                        "subjectAltName=IP:127.0.0.1", "-keyout", "key",
                        "-out", "ca"], cwd=root, capture_output=True,
                       check=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(root / "ca", root / "key")
        (root / "key").unlink()
        suite = StableSoak()
        suite.cluster = stable.SoakCluster(None, root, beta_line="quincy")
        suite.cluster.lxc = transfer
        suite.s3_curl = ["curl", "-q", "-sS", "--proto", "=https",
                         "--cacert", stable.WORK + "/ca", "--max-time", "5",
                         "--write-out", r"\n%{http_code}", "--aws-sigv4",
                         "aws:amz:us-east-1:s3", "--user", "dummy:fixture"]
        (root / "payload").write_bytes(b"original")
        with HTTPServer(("127.0.0.1", 0), Gateway) as server:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            Thread(target=server.serve_forever, daemon=True).start()
            url = f"https://127.0.0.1:{server.server_port}/smoke-bucket"
            try:
                suite._s3("PUT", url)
                suite._s3("PUT", url + "/probe", "-H",
                          "Content-Type: application/octet-stream",
                          "--data-binary", "@" + stable.WORK + "/payload")
                suite._s3("GET", url + "/probe", "-o", stable.WORK + "/out")
                suite._s3("DELETE", url + "/probe")
            finally:
                server.shutdown()
        return requests, (root / "out").read_text()

    @keyword
    def run_monitor_hook(self, pinned, backend="rocksdb"):
        suite = StableSoak()
        suite.hooks = []
        fsid = str(uuid4())
        digest = "sha256:" + "b" * 64
        suite.journal = SimpleNamespace(run=dict(fsid=fsid, digest=digest),
                                        active={})
        c = suite.cluster = Mock(nodes=["a", "b", "c"])
        suite.daemons = {"mon." + host: host for host in c.nodes}
        c.node.side_effect = ["167:167", "64045:64045"] + [""] * 6
        suite._prepare_monitors("target")
        script = c.put.call_args_list[0].args[2]
        store = self.folder / "store.db"
        store.mkdir(exist_ok=True)
        (store / "data").touch()
        (self.folder / "kv_backend").write_text(backend + "\n")
        for name in ("min_mon_release", "external_log_to", "keyring",
                     "unit.created"):
            (self.folder / name).touch()
        (self.folder / "unit.run").write_text(
            "ceph@" + (digest if pinned else "sha256:" + "a" * 64))
        # Trace chown and read the marker as the unprivileged test user.
        script = script.replace(f"/var/lib/ceph/{fsid}/mon.a", ".")
        script = script.replace("-exec chown ", "-exec echo ")
        script = 'setpriv() { shift 3; "$@"; }\n' + script
        result = subprocess.check_output(["bash", "-c", script],
                                         cwd=self.folder, text=True)
        return len(suite.hooks), result.split()

    @keyword
    def the_week_runs(self, line="tentacle"):
        args = [sys.executable, "-B", __file__, str(self.folder),
                self.fault, self.job, line]
        result = subprocess.run(args, text=True, capture_output=True,
                                timeout=60)
        self.rows = [json.loads(line) for line in
                     (self.folder / "rounds.jsonl").read_text().splitlines()]
        self.events = json.loads((self.folder / "events.json").read_text())
        return result.returncode, self.events, self.rows

    @keyword
    def a_fresh_cluster_runs_on_the_same_reservation(self):
        self.folder = Path(mkdtemp(dir=self.folder))
        self.fault = ""
        return self.the_week_runs(self.rows[0]["line"])

    def github(self, query, **params):
        self.projects.append(params["id"])
        if query == board.QUERY:
            more = self.fault == "foreign-project" and not params["cursor"]
            nodes = self.cards
            if params["cursor"]:
                nodes = [{"content": {
                    "title": f"squid · round 1 · PASS · digest · {uuid4()}",
                    "body": "[Testflinger reservation](https://example.org)"}}]
            return {"node": {"field": {"id": "status", "options": [
                {"name": "Pass", "id": "P"}, {"name": "Fail", "id": "F"}]},
                "items": {"nodes": nodes, "pageInfo": dict(
                    hasNextPage=more, endCursor="next" if more else None)}}}
        if query == board.ADD:
            item = {"id": str(len(self.cards)), "content": dict(
                title=params["title"], body=params["body"])}
            self.cards.append(item)
            return {"addProjectV2DraftIssue": {"projectItem": item}}
        if self.offline:
            raise RuntimeError("Status write interrupted")
        item = self.cards[int(params["item"])]
        item["fieldValueByName"] = {"optionId": params["option"]}
        return {"updateProjectV2ItemFieldValue": {"projectV2Item": item}}

    @keyword
    def sync_the_board(self, mode="online", line="tentacle"):
        self.offline = mode == "offline"
        cards = board.release_cards(self.rows, line, self.job)
        with patch.object(board, "graphql", self.github):
            board.sync("project", line, cards,
                       {"PASS": "Pass", "FAIL": "Fail"})
        return self.cards

    @keyword
    def board_cards(self):
        return self.cards

    @keyword
    def project_requests(self):
        return self.projects

    @keyword
    def fetch_board_results(self, line):
        ledger = self.folder / "board.jsonl"
        args = ["soak_board.py", "--tentacle-project", "id-tentacle",
                "--squid-project", "id-squid", "--quincy-project", "id-quincy",
                "--job", self.job,
                "--host", "ubuntu@192.0.2.1", "--line", line, str(ledger)]
        data = (self.folder / "rounds.jsonl").read_bytes()
        self.offline = False
        with (patch.object(sys, "argv", args),
              patch.object(subprocess, "check_output", return_value=data)
              as ssh, patch.object(board, "graphql", self.github)):
            board.main()
        return ssh.call_args.args[0][-1], str(ledger)


if __name__ == "__main__":
    sys.exit(simulate(*sys.argv[1:]))
