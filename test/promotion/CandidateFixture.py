"""Exercise the Candidate reader against the real Beta writer's records."""
from concurrent.futures import Future
from hashlib import sha256
from io import BytesIO
import json
import os
import subprocess
import sys
from unittest.mock import MagicMock, Mock, patch
from zipfile import ZipFile

from robot.api.deco import keyword

from BetaRun import BetaRun, NEXT, PIN, ROOT

sys.path.insert(0, str(ROOT / "test/robot"))
import candidate  # noqa: E402
import candidate_io  # noqa: E402
import CandidateSoak as soak  # noqa: E402
from cephadm_fixture import Cluster  # noqa: E402
from rook_smoke import RELEASES, RookBeta  # noqa: E402
import run_candidate  # noqa: E402


class ScratchPool:
    """In-memory subset of Ioctx for the same code the two clients run."""
    def __init__(self, fault):
        self.fault = fault
        self.data, self.operations = {}, []
        self.peak = 0

    def stat(self, name):
        if name not in self.data:
            if self.fault == "denied" and self.operations:
                raise PermissionError("stat denied")
            raise FileNotFoundError(name)

    def write_full(self, name, data):
        changed = name in self.data
        self.operations.append("overwrite" if changed else "create")
        if not changed or self.fault != "stale":
            self.data[name] = data
        self.peak = max(self.peak, sum(map(len, self.data.values())))

    def read(self, name, length):
        self.operations.append("read")
        return self.data[name][:length]

    def remove_object(self, name):
        self.operations.append("delete")
        if self.fault != "retained":
            del self.data[name]

    def mon_command(self, command, payload):
        self.checked_at = (self.operations.count("overwrite"), len(self.data))
        return 0, b'{"fsid":"test"}', ""


class CandidateFixture:
    ROBOT_AUTO_KEYWORDS = False

    @keyword
    def a_rate_limited_registry_mirror(self, both=False):
        self.cluster = Cluster(None, ROOT)
        self.cluster.node = Mock(side_effect=[
            RuntimeError("HTTP 429"), RuntimeError("HTTP 429") if both else "",
            "started"])

    @keyword
    def start_fixture_registry(self):
        self.cluster.start_registry()

    @keyword
    def registry_commands(self):
        return [(call.args[2], call.args[-1])
                for call in self.cluster.node.call_args_list]

    @keyword
    def a_published_beta(self, line):
        self.beta = BetaRun()
        self.beta.a_scheduled_beta_run(line)
        self.pub = self.beta.run_the_beta_command()
        self.version = self.beta.subject["revision"].split("-")[0]
        self.beta.tags[PIN] = PIN
        self.beta.tags[NEXT] = NEXT
        self.sha = self.pub["workflow_sha"]
        self.writer = dict(name=f"release ({line}) / publish",
                           run_attempt=3, head_sha=self.sha,
                           conclusion="success")
        self.stable = self.version
        self.error = False
        self.status = "completed"
        self.fail_path = None

    @keyword
    def change_candidate_input(self, field, value):
        if field == "stable":
            self.beta.tags[f"{self.beta.line}-stable"] = (
                PIN if value == "same-digest" else NEXT)
            self.stable = value
        elif field == "status":
            self.status = value
        elif field == "lookup":
            self.error = True
        elif field == "beta":
            self.beta.tags[self.pub["aliases"][0]] = NEXT
        elif field == "expired":
            self.beta.expired = value
        elif field == "writer":
            self.writer["conclusion"] = value
        elif field == "attempt":
            self.pub["qualification"]["attempt"] = value
        else:
            self.pub[field] = value

    def api(self, path):
        if path.endswith("attempts/3"):
            repo = dict(full_name=candidate.GITHUB_REPO)
            return dict(id=123, run_attempt=3, head_sha=self.sha,
                        repository=repo, head_repository=repo,
                        path=".github/workflows/promote_beta.yaml",
                        event="schedule", head_branch="main",
                        status=self.status)
        if "/jobs?" in path:
            return dict(jobs=[self.writer])
        if "/artifacts?" in path:
            return dict(artifacts=[dict(id=44)])
        if path == "actions/artifacts/44":
            meta = self.beta.metadata("actions/artifacts/33")
            digest = "sha256:" + sha256(self.raw).hexdigest()
            return dict(meta, id=44, digest=digest,
                        name=f"{self.beta.line}-beta-publication-123-3")
        return self.beta.metadata(path)

    def manifest(self, ref, optional=False):
        if optional and self.error:
            raise RuntimeError("Stable lookup failed")
        return self.beta.manifest(ref, optional)

    def config(self, ref):
        version = self.version if ref == PIN else self.stable
        return dict(os="linux", architecture="amd64", config={"Labels": {
            "ceph": "True", "org.opencontainers.image.version": version}})

    @keyword
    def a_github_read_fails(self, path, fault, count: int):
        self.fail_path, self.fault, self.failures = path, fault, count
        self.reads = []
        return self.reads

    def _gh(self, args, **options):
        if args[:2] != ("gh", "api") or len(args) != 3:
            raise AssertionError("Expected a GitHub GET")
        path = args[-1].removeprefix(f"repos/{candidate.GITHUB_REPO}/")
        if path == self.fail_path:
            self.reads.append(path)
            if len(self.reads) <= self.failures:
                if self.fault == "timeout":
                    raise subprocess.TimeoutExpired(args, options["timeout"])
                if self.fault == "corrupt":
                    return subprocess.CompletedProcess(args, 0, b"bad zip")
                url = "https://example.test/file?sig=private"
                error = f'Get "{url}": {self.fault}'
                return subprocess.CompletedProcess(args, 1, b"partial",
                                                   error.encode())
        archives = {"actions/artifacts/44/zip": self.raw,
                    "actions/artifacts/33/zip": self.beta.zip}
        data = archives.get(path) or json.dumps(self.api(path)).encode()
        return subprocess.CompletedProcess(args, 0, data)

    @keyword
    def resolve_candidate(self):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("publication.json", json.dumps(self.pub))
        self.raw = data.getvalue()
        with patch.object(subprocess, "run", self._gh), patch("time.sleep"):
            return candidate.resolve(self, self.beta.line, "123", "3")

    @keyword
    def a_disposable_cluster(self, output, fault=""):
        self.output = output
        self.fault = fault
        self.objects = {}
        self.calls = []

    @keyword
    def simulate_soak(self):
        return self._simulate_samples(self.output)

    @keyword
    def remaining_probes(self):
        return len(self.objects)

    @keyword
    def exercise_the_scratch_pool(self):
        pool = ScratchPool(self.fault)
        with patch.object(candidate_io.time, "sleep"):
            candidate_io.exercise(pool, "scratch", FileNotFoundError, pool)
        return pool

    @keyword
    def check_rook_clocks(self, server, replies, offset):
        probe = soak.CandidateSoak()
        probe.rook = Mock(out=self.output)
        probe.source_ip = "192.168.39.1"
        probe.peers = ["m02", "m03"]
        first = b"Server: 192.168.39.1 (seed)\nOffset: +2us\nPacket count: 3\n"
        # Minikube SSH can return ANSI colour and CRLF on a pseudo-terminal.
        last = (f"\x1b[0;94mServer:\x1b[0m {server} (seed)\r\n"
                f"\x1b[0;94mOffset:\x1b[0m {offset}\r\n"
                f"\x1b[0;94mPacket count:\x1b[0m {replies}\r\n").encode()
        probe._ssh = Mock(side_effect=[first, last])
        probe.rook_clocks_are_synchronized()

    @keyword
    def inspect_skewed_rook(self):
        r = self._rook(self.output)
        health = {"status": "HEALTH_WARN", "checks": {"MON_CLOCK_SKEW": {}}}
        r.cluster._ceph.side_effect = [
            {"health": health}, {"time_skew_status": {"c": {"skew": 0.08}}}]
        r.inspect("sample-300")

    @keyword
    def rook_reports_pool_layout(self, pg_num: int, pgp_num: int, mode):
        self.rook_pool = RookBeta()
        self.rook_pool.out = self.output
        self.rook_pool._ceph = Mock(return_value=dict(
            pg_num=pg_num, pgp_num=pgp_num, pg_autoscale_mode=mode))

    @keyword
    def check_candidate_pool_layout(self):
        self.rook_pool.fixed_placement_groups_are_ready(8)

    @keyword
    def simulate_candidate_image_preload(self, line, failures: int = 0):
        rook = RookBeta()
        rook.profile = "beta"
        rook.nodes = {"beta", "beta-m02", "beta-m03"}
        rook.image = "ghcr.io/canonical/ceph@" + PIN
        rook.policy = RELEASES[line]
        rook.out, rook.env = self.output, {}
        self.pulls, self.delays = [], []

        def docker(args, stdout, **options):
            nonlocal failures
            node, command = args[5], args[-1]
            self.pulls.append((node, command))
            if failures and node == "beta" and "rook/ceph:" in command:
                failures -= 1
                stdout.write('Error response from daemon: Head '
                             '"https://registry-1.docker.io/v2/rook/ceph/'
                             f'manifests/{rook.policy.rook}": {self.fault}\r\n'
                             'ssh: Process exited with status 1\n')
                raise subprocess.CalledProcessError(1, args)
            stdout.write("Pull complete\n")

        with (patch.object(subprocess, "run", docker),
              patch("time.sleep", self.delays.append)):
            rook.preload_ceph_and_operator_images()
        return rook.image, sorted(self.pulls)

    @keyword
    def preload_attempts(self):
        return self.pulls, self.delays

    def _rook(self, folder):
        rook = RookBeta()
        rook.out, rook.object = folder, "setup-object"
        rook.hosts = {0: "a", 1: "b", 2: "c"}
        rook.nodes = set(rook.hosts.values())
        rook._get = Mock(return_value={"spec": {
            "failureDomain": "host", "replicated": {"size": 3}}})
        acting = [0, 1, 1] if self.fault == "misplaced" else [2, 0, 1]
        self.maps = rook._ceph = Mock(side_effect=lambda *args: dict(
            objname=rook.object if self.fault == "stale-map" else args[-1],
            acting=acting))
        return soak.Rook(rook)

    @keyword
    def mapped_rook_objects(self):
        return [call.args[-1] for call in self.maps.call_args_list]

    def _simulate_samples(self, folder, stable=""):
        probe = soak.CandidateSoak()
        probe.client = "cephadm" if folder.name == "cephadm" else "rook"
        if probe.client == "rook":
            probe.io = self._rook(folder)
        else:
            self.cephadm = Mock(nodes=["cephadm-0"],
                                image=stable or "ceph@" + PIN)
            probe.io = soak.Cephadm(self.cephadm)
        probe.fsid = folder.name
        probe.io.inspect = Mock(return_value=(probe.fsid, PIN))
        probe.io.daemons = probe.daemons = {"mon.a": "original"}
        probe.io.disk = 4096
        probe._resources = lambda: {}
        count = 24 if self.fault == "short-batch" else 25
        status = dict(fsid=probe.fsid, quorum=[0, 1, 2],
                      health=dict(status="HEALTH_OK", mutes=[], checks={}),
                      mgrmap=dict(available=True),
                      osdmap=dict(num_osds=3, num_up_osds=3, num_in_osds=3),
                      pgmap={"pgs_by_state": [{"state_name": "active+clean"}]})
        if self.fault == "under-load":
            status["health"]["status"] = "HEALTH_WARN"
        if self.fault == "peering":
            status["pgmap"]["pgs_by_state"].append({"state_name": "peering"})
        batch = dict(cycles=count, status=status)
        probe.io.write = lambda name: self.objects.setdefault(name, name)
        probe.io.read = self.objects.get
        probe.io.remove = self.objects.pop
        probe.source = NEXT if stable else PIN
        probe.samples = folder / "samples.jsonl"
        probe.baseline = probe.previous = probe._write_and_read()
        clock = Mock(now=0)
        clock.monotonic.side_effect = lambda: clock.now
        pending = []
        inspection_time = 0
        if probe.client == "cephadm":
            inspection_time = {"slow-checkpoint": 85,
                               "overdue-checkpoint": 301}.get(self.fault, 0)

        def finish_checkpoint():
            if pending and pending[0][0] <= clock.now:
                _, task, action, args = pending.pop(0)
                try:
                    task.set_result(action(*args))
                except Exception as error:
                    task.set_exception(error)

        def submit(action, *args):
            task = Future()
            pending.append((clock.now + inspection_time, task, action, args))
            finish_checkpoint()
            return task

        def advance(delay):
            clock.now += delay
            if not delay:
                return
            if self.fault == "corruption":
                self.objects[probe.baseline[0]] = "changed"
            if self.fault == "delay":
                clock.now += delay
            if self.fault == "drift":
                probe.io.inspect.return_value = (probe.fsid, NEXT)
            if self.fault == "restart":
                probe.io.daemons = {"mon.a": "restarted"}
            if stable and clock.now >= 1200:
                if self.fault == "post-upgrade-restart":
                    probe.io.daemons = {"mon.a": "restarted"}
                if self.fault == "late-data-loss":
                    self.objects.pop(probe.baseline[0], None)
            finish_checkpoint()

        clock.sleep.side_effect = advance
        if probe.client == "cephadm" and self.fault == "slow-client-startup":
            def shell_batch(*args, **kwargs):
                # Launching cephadm shell for every batch took about 33s.
                advance(33)
                return json.dumps(batch)

            def client_command(node, engine, action, *args, **kwargs):
                if action == "run":
                    advance(9)
                if action == "exec":
                    advance(25)
                    return json.dumps(batch)
                return ""

            self.cephadm.container.side_effect = shell_batch
            self.cephadm.node.side_effect = client_command
        else:
            probe.io.workload = lambda *_: batch

        with patch.object(soak, "time", clock):
            offset = 12000 * (1 + len(self.calls))
            clock.time.side_effect = lambda: offset + clock.now
            if stable:
                if self.fault == "upgrade":
                    raise RuntimeError("rolling upgrade failed")
                # Replace daemons during the rollout, keeping FSID and data.
                probe.start, clock.now = 0, 600
                self.cephadm.image = "ceph@" + PIN
                probe.io.daemons = {"mon.a": "upgraded"}
                if self.fault == "lost-data":
                    self.objects.pop(probe.baseline[0])
                probe.verify_cluster_and_data(self.cephadm.image, "upgraded")
                clock.now += 1
                if self.fault == "missing-cephadm":
                    return
            duration = 300 if self.fault == "short" else 10800
            executor = MagicMock()
            executor.__enter__.return_value.submit.side_effect = submit
            with (patch.object(soak, "DURATION", duration),
                  patch.object(soak, "ThreadPoolExecutor",
                               return_value=executor)):
                return probe.exercise_the_cluster("ceph@" + PIN)

    @keyword
    def cephadm_workload_commands(self):
        return [call.args for call in self.cephadm.node.call_args_list]

    def _edit_cephadm_samples(self, edit):
        path = self.output / "cephadm" / "samples.jsonl"
        rook = (self.output / "rook" / path.name).read_text()
        if edit == "copy-rook":
            path.write_text(rook)
            return
        rows = [json.loads(s) for s in path.read_text().splitlines()]
        if edit == "same-cluster":
            for row in rows:
                row["fsid"] = "rook"
        elif edit == "overlap":
            rows[0]["time"] = json.loads(rook.splitlines()[-1])["time"]
        elif edit == "missing-time":
            del rows[0]["time"]
        elif edit == "wrong-client":
            rows[0]["client"] = "rook"
        elif edit == "missing-upgrade":
            rows.pop(0)
        elif edit == "wrong-source":
            rows[0]["source"] = PIN
        elif edit == "new-fsid":
            rows[1]["fsid"] = "another-cluster"
        elif edit == "new-baseline":
            rows[1]["baseline"] = "another-object"
        else:
            field = edit.removeprefix("repeat-")
            rows[1][field] = rows[0][field]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    @keyword
    def simulate_cluster_sequence(self, stable="", edit=""):
        folder = self.output
        inputs = dict(line="tentacle", image="ceph@" + PIN,
                      stable="ceph@" + NEXT if stable else "",
                      skip_reason="" if stable else "no Stable")
        if self.fault == "missing-reason":
            inputs["skip_reason"] = ""
        (folder / "inputs.json").write_text(json.dumps(inputs))

        def invoke(argv, check):
            phase = argv[argv.index("--include") + 1]
            self.calls.append(phase)
            if self.fault == phase:
                raise RuntimeError("fixture or teardown failed")
            (folder / phase / "output.xml").write_text(
                '<robot><suite><test><status status="PASS"/>'
                '</test></suite></robot>')
            if phase == "rook" and self.fault == "missing-rook":
                return
            source = inputs["stable"] if phase == "cephadm" else ""
            self._simulate_samples(folder / phase, source)
            if self.fault == "other-image":
                path = folder / phase / "samples.jsonl"
                path.write_text(path.read_text().replace(PIN, NEXT))
            if phase == "cephadm" and edit:
                self._edit_cephadm_samples(edit)

        options = "--dryrun" if self.fault == "dryrun" else ""
        with (patch.dict(os.environ, ROBOT_OPTIONS=options),
              patch.object(run_candidate.subprocess, "run", invoke)):
            run_candidate.run(folder)

    @keyword
    def observed_phases(self):
        return self.calls
