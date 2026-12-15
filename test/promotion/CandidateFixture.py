"""Exercise the Candidate reader against the real Beta writer's records."""
from hashlib import sha256
from io import BytesIO
import json
import os
import sys
from unittest.mock import Mock, patch
from zipfile import ZipFile

from robot.api.deco import keyword

from BetaRun import BetaRun, NEXT, PIN, ROOT, beta_evidence

sys.path.insert(0, str(ROOT / "test/robot"))
import candidate  # noqa: E402
import CandidateSoak as soak  # noqa: E402
from rook_smoke import RookBeta  # noqa: E402
import run_candidate  # noqa: E402


class CandidateFixture:
    ROBOT_AUTO_KEYWORDS = False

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

    @keyword
    def change_candidate_input(self, field, value):
        if field == "stable":
            self.beta.tags[f"{self.beta.line}-stable"] = NEXT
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
    def resolve_candidate(self):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("publication.json", json.dumps(self.pub))
        self.raw = data.getvalue()
        with (patch.object(candidate, "github", self.api),
              patch.object(beta_evidence, "github", self.api),
              patch.object(beta_evidence, "command",
                           side_effect=[self.raw, self.beta.zip])):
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
    def check_rook_clocks(self, server, replies, offset):
        probe = soak.CandidateSoak()
        probe.rook = Mock(out=self.output)
        probe.source_ip = "192.168.39.1"
        probe.peers = ["m02", "m03"]
        first = b"Server: 192.168.39.1 (seed)\nOffset: +2us\nPacket count: 3\n"
        last = (f"Server: {server} (seed)\nOffset: {offset}\n"
                f"Packet count: {replies}\n").encode()
        probe._ssh = Mock(side_effect=[first, last])
        probe.rook_clocks_are_synchronized()

    @keyword
    def inspect_skewed_rook(self):
        r = self._rook(self.output)
        health = {"status": "HEALTH_WARN", "checks": {"MON_CLOCK_SKEW": {}}}
        r.cluster._ceph.side_effect = [
            {"health": health}, {"time_skew_status": {"c": {"skew": 0.08}}}]
        r.inspect("sample-300")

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

    def _simulate_samples(self, folder):
        probe = soak.CandidateSoak()
        probe.client = ("cephadm" if folder.name in ("cephadm", "upgrade")
                        else "rook")
        probe.io = self._rook(folder) if probe.client == "rook" else Mock()
        probe.fsid = folder.name
        probe.io.inspect = Mock(return_value=(probe.fsid, PIN))
        probe.io.write = lambda name: self.objects.setdefault(name, name)
        probe.io.read = self.objects.get
        probe.source = PIN
        probe.samples = folder / "samples.jsonl"
        probe.baseline = probe.previous = probe._write_and_read()
        clock = Mock(now=0)
        clock.monotonic.side_effect = lambda: clock.now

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

        clock.sleep.side_effect = advance
        with patch.object(soak, "time", clock):
            offset = 8000 * (1 + len(self.calls))
            clock.time.side_effect = lambda: offset + clock.now
            if folder.name == "upgrade":
                probe.source, probe.start = NEXT, 0
                if self.fault == "lost-data":
                    self.objects.pop(probe.baseline[0])
                return probe.verify_cluster_and_data("ceph@" + PIN, "upgraded")
            duration = 300 if self.fault == "short" else 7200
            return probe.observe_the_cluster("ceph@" + PIN, duration, 300)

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
        (folder / "inputs.json").write_text(json.dumps(inputs))

        def invoke(argv, check):
            phase = argv[argv.index("--include") + 1]
            self.calls.append(phase)
            if self.fault == phase:
                raise RuntimeError("fixture or teardown failed")
            result = "SKIP" if phase == "upgrade" and not stable else "PASS"
            (folder / phase / "output.xml").write_text(
                f'<robot><suite><test><status status="{result}"/>'
                '</test></suite></robot>')
            if result == "PASS" and self.fault != f"missing-{phase}":
                self._simulate_samples(folder / phase)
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
