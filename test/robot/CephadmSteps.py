"""Step implementations for the native Robot multi-node Cephadm suite."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from xml.etree import ElementTree

from robot.api import logger
from robot.api.deco import keyword, library

from cephadm_fixture import (Cluster, beta_health_ready, daemons_ready,
                             image_reference, osds_ready, wait_for, WORK)


@library(scope="SUITE", auto_keywords=False)
class CephadmSteps:
    def __init__(self):
        self.cluster = None
        self.resources = None
        self.retain_on_failure = False
        self.provisioned = False

    @keyword("Provision Cluster")
    def provision(self, image, rock, output, retain_on_failure, beta_line=""):
        if retain_on_failure not in {"0", "1"}:
            raise ValueError("CEPH_SMOKE_RETAIN must be 0 or 1")
        self.retain_on_failure = retain_on_failure == "1"
        if bool(image) == bool(rock):
            raise ValueError("Pass exactly one of IMAGE or ROCK to Robot")
        archive = Path(rock).resolve() if rock else None
        if archive and not archive.is_file():
            raise ValueError("ROCK must name a local OCI archive")
        if image:
            image_reference(image)
        if os.geteuid() != 0:
            raise RuntimeError(
                "The live fixture needs sudo on a disposable LXD host")
        self.cluster = Cluster(archive, Path(output), image=image or None,
                               progress=logger.console, beta_line=beta_line)
        self.cluster.provision()
        self.provisioned = True
        logger.console("[fixture] Cluster ready; starting qualification")

    @keyword("Finalize Cluster")
    def finish(self, status):
        if self.cluster is None:
            return
        retain = (self.retain_on_failure and self.provisioned
                  and status == "FAIL")
        try:
            with self.cluster.cmd.activity("Collecting diagnostics"):
                self.cluster.diagnostics()
        finally:
            if retain:
                path = self.cluster.write_cleanup_instructions()
                logger.console(f"[fixture] Retained after failure: {path}")
            else:
                with self.cluster.cmd.activity("Removing fixture resources"):
                    errors = self.cluster.cleanup()
                if errors:
                    raise RuntimeError("Fixture cleanup failed:\n"
                                       + "\n".join(errors))

    @keyword("Start Scenario")
    def start_scenario(self):
        self.resources = ExitStack()

    @keyword("Finalize Scenario")
    def finish_scenario(self, status):
        if self.resources is None:
            return
        try:
            if not (self.retain_on_failure and status == "FAIL"):
                self.resources.close()
        finally:
            self.resources = None

    @keyword("the three Cephadm hosts are enrolled")
    def enrolled_hosts(self):
        c = self.cluster
        hosts = c.ceph_json("orch", "host", "ls")
        if {host["hostname"] for host in hosts} != set(c.nodes):
            raise RuntimeError("Not all three hosts are enrolled")

    @keyword("all core daemons have started on the candidate image")
    def core_daemons(self):
        c = self.cluster
        c.service_ready("mon", 3)
        c.service_ready("mgr", 2)
        wait_for("candidate OSDs", lambda: daemons_ready(c.ceph_json(
            "orch", "ps", "--daemon_type", "osd", "--refresh"), 3, c.image))

    @keyword("all three monitors are in quorum")
    def monitor_quorum(self):
        c = self.cluster
        wait_for("three monitors in quorum", lambda: len(c.ceph_json(
            "quorum_status")["quorum_names"]) == 3)

    @keyword("an active manager and the Cephadm backend are available")
    def manager_available(self):
        c = self.cluster
        wait_for("active manager", lambda: c.ceph_json("mgr", "dump").get(
            "available"))
        wait_for("Cephadm backend", lambda: c.ceph_json("orch", "status").get(
            "available"))

    @keyword("all three OSDs are up and in")
    def osds_up_in(self):
        wait_for("3 OSDs up/in", lambda: osds_ready(
            self.cluster.ceph_json("status"), 3), timeout=600)

    @keyword("Read the running Cephadm storage digest")
    def beta_digest(self):
        return wait_for("pinned core daemons on three hosts and full quorum",
                        self.cluster.beta_cluster_digest, timeout=600)

    @keyword("Cephadm finishes healthy without crashes")
    def beta_health(self):
        def ready():
            try:
                sample = self.cluster.health_sample()
            except RuntimeError as error:
                raise ValueError("Cephadm health probe failed") from error
            return beta_health_ready(sample)

        with self.cluster.cmd.activity("Waiting for clean Cephadm health"):
            wait_for("HEALTH_OK without Cephadm crashes", ready,
                     timeout=180, interval=10)

    @keyword("the RBD pool has three replicas")
    def rbd_replicas(self):
        pool = self.cluster.ceph_json("osd", "pool", "get", "smoke-rbd",
                                      "size")
        if pool.get("size") != 3:
            raise RuntimeError(f"Expected three RBD pool replicas: {pool}")

    @keyword("a replicated RBD pool")
    def rbd_pool(self):
        c = self.cluster
        c.pool("smoke-rbd")
        c.container("rbd", "pool", "init", "smoke-rbd")

    @keyword("a known payload is imported into an RBD image")
    def import_rbd(self):
        c = self.cluster
        c.container("rbd", "import", "/work/payload", "smoke-rbd/image")
        self.resources.callback(c.container, "rbd", "rm", "smoke-rbd/image")

    @keyword("exporting the RBD image returns the original payload")
    def verify_rbd(self):
        c = self.cluster
        c.container("rbd", "export", "smoke-rbd/image", "/work/rbd-out")
        # RBD rounds image sizes up; compare the original data prefix.
        c.script(c.nodes[0], '''
size=$(stat -c %s /root/ceph-feature-smoke/payload)
cmp -n "$size" /root/ceph-feature-smoke/payload \
  /root/ceph-feature-smoke/rbd-out
''')

    @keyword("an active CephFS filesystem")
    def filesystem(self):
        self.cluster.filesystem()

    @keyword("a client writes and reads a file through the candidate "
             "FUSE mount")
    def write_read_cephfs(self):
        c = self.cluster
        c.node(c.nodes[0], "modprobe", "fuse")
        c.node(c.nodes[0], "docker", "run", "--rm", "--privileged",
               "--network=host", "-v", "/etc/ceph:/etc/ceph:ro",
               "-v", f"{WORK}:/work", "--entrypoint", "bash", c.image,
               "-ec", '''
mkdir -p /mnt/smoke
ceph-fuse --client_fs smoke-fs /mnt/smoke
trap 'umount /mnt/smoke' EXIT
cp /work/payload /mnt/smoke/probe
cp /mnt/smoke/probe /work/cephfs-out
rm /mnt/smoke/probe
''')

    @keyword("the bytes read from CephFS match the payload")
    def verify_cephfs(self):
        c = self.cluster
        c.node(c.nodes[0], "cmp", f"{WORK}/payload", f"{WORK}/cephfs-out")

    def _s3_request(self, method, url, *args):
        c = self.cluster
        return c.node(c.nodes[0], *self.s3_curl, "-X", method, *args, url,
                      sensitive=True)

    def _s3(self, method, url, *args):
        c = self.cluster
        response = self._s3_request(method, url, *args)
        body, _, status = response.rpartition("\n")
        if re.fullmatch(r"2[0-9]{2}", status):
            return
        if not re.fullmatch(r"[1-5][0-9]{2}", status):
            raise RuntimeError(f"S3 {method} did not return an HTTP status")
        code = request_id = None
        if body:
            try:
                error = ElementTree.fromstring(body)
                code = error.findtext("Code")
                request_id = error.findtext("RequestId")
            except ElementTree.ParseError:
                pass
        # Log allowlisted fields and stages, never the signed request or body.
        detail = f" ({c.cmd.redact(code)})" if code and re.fullmatch(
            r"[A-Za-z][A-Za-z0-9]{0,49}", code) else ""
        if request_id and re.fullmatch(r"tx[-A-Za-z0-9]{8,160}", request_id):
            detail += f"; request={request_id}"
            try:
                stage = self._rgw_request_stage(request_id)
            except (RuntimeError, KeyError, ValueError):
                stage = None
            if stage:
                detail += f"; last RGW stage: {stage}"
        raise RuntimeError(f"S3 {method} failed: HTTP {status}{detail}")

    def _rgw_request_stage(self, request_id):
        c = self.cluster
        output = c.node(c.nodes[2], "journalctl", "--no-pager", "-o", "cat",
                        "-u", self.rgw_unit, "-n", "400", timeout=15,
                        sensitive=True)
        marker = re.search(r"starting new request req=([0-9a-fx]+) "
                           rf"request_id={re.escape(request_id)}\b", output)
        if not marker:
            return None
        start = marker.end()
        end = output.find(f"req done req={marker[1]} ", start)
        if end < 0:
            return None
        stages = re.findall(
            r"\b(?:getting op [A-Z]+|verifying requester|"
            r"normalizing buckets and tenants|init permissions|"
            r"reading permissions|init op|verifying op mask|"
            r"verifying op permissions|verifying op params|pre-executing|"
            r"check rate limiting|executing)\s*$", output[start:end], re.M)
        return stages[-1].strip() if stages else "before request dispatch"

    def _deploy_rgw(self):
        c = self.cluster
        spec = {"service_type": "rgw", "service_id": "smoke",
                "placement": {"hosts": [c.nodes[2]]},
                "config": {"debug_rgw": "2"},
                "spec": {"ssl": True, "generate_cert": True,
                         "rgw_frontend_type": "beast",
                         "rgw_frontend_port": 8443}}
        c.put(c.nodes[0], f"{WORK}/rgw.json", json.dumps(spec))
        c.ceph("orch", "apply", "-i", "/work/rgw.json", sensitive=True)
        c.service_ready("rgw.smoke")
        return c.ceph("orch", "certmgr", "cert", "get", "cephadm_root_ca_cert")

    @keyword("an authenticated S3 client creates a bucket over verified "
             "HTTPS")
    def s3_bucket(self):
        c = self.cluster
        self.resources.callback(c.remove_service, "rgw.smoke")
        ca = self._deploy_rgw()
        daemon, = c.ceph_json("orch", "ps", "--service_name", "rgw.smoke")
        fsid = c.ceph_json("status")["fsid"]
        self.rgw_unit = f"ceph-{fsid}@{daemon['daemon_name']}.service"
        c.put(c.nodes[0], f"{WORK}/rgw-ca.pem", ca)
        user = json.loads(c.container(
            "radosgw-admin", "user", "create", "--uid", "smoke",
            "--display-name", "Smoke test", sensitive=True))
        self.resources.callback(c.container, "radosgw-admin", "user", "rm",
                                "--uid", "smoke")
        key = user["keys"][0]
        c.cmd.secrets.update((key["access_key"], key["secret_key"]))
        self.s3_url = f"https://{c.ips[c.nodes[2]]}:8443/smoke-bucket"
        self.s3_curl = ["curl", "-sS", "--proto", "=https", "--cacert",
                        f"{WORK}/rgw-ca.pem", "--connect-timeout", "10",
                        "--max-time", "30", "--write-out", r"\n%{http_code}",
                        "--aws-sigv4", "aws:amz:us-east-1:s3", "--user",
                        f"{key['access_key']}:{key['secret_key']}"]

        def create_bucket():
            self._s3("PUT", self.s3_url)
            return True

        wait_for("S3 bucket", create_bucket)
        self.resources.callback(self._s3, "DELETE", self.s3_url)

    @keyword("the S3 client uploads a known payload")
    def upload_s3(self):
        url = f"{self.s3_url}/probe"
        # curl otherwise adds a default form Content-Type after signing;
        # Tentacle rejects requests with an unsigned Content-Type header.
        self._s3("PUT", url, "-H", "Content-Type: application/octet-stream",
                 "--data-binary", f"@{WORK}/payload")
        self.resources.callback(self._s3, "DELETE", url)

    @keyword("downloading the S3 object returns the original payload")
    def verify_s3(self):
        self._s3("GET", f"{self.s3_url}/probe", "-o", f"{WORK}/s3-out")
        c = self.cluster
        c.node(c.nodes[0], "cmp", f"{WORK}/payload", f"{WORK}/s3-out")

    @keyword("an NFS gateway exports CephFS")
    def nfs_export(self):
        c = self.cluster
        c.ceph("mgr", "module", "enable", "nfs")
        c.filesystem()

        def remove_nfs():
            c.ceph("nfs", "cluster", "rm", "smoke")

        self.resources.callback(c.remove_service, "nfs.smoke",
                                remove=remove_nfs)
        c.ceph("nfs", "cluster", "create", "smoke", "--placement",
               f"1 {c.nodes[1]}")
        c.service_ready("nfs.smoke")
        c.ceph("nfs", "export", "create", "cephfs", "smoke", "/smoke",
               "smoke-fs")
        self.resources.callback(c.ceph, "nfs", "export", "rm", "smoke",
                                "/smoke")

    @keyword("a client on another host mounts the export and writes a file")
    def write_nfs(self):
        c = self.cluster
        client = c.nodes[2]
        c.node(client, "mkdir", "-p", "/mnt/nfs-smoke")
        wait_for("NFS export mount", lambda: c.node(
            client, "mount", "-t", "nfs", "-o", "vers=4.1,proto=tcp,retry=0",
            f"{c.ips[c.nodes[1]]}:/smoke", "/mnt/nfs-smoke", timeout=30) == "")
        self.resources.callback(c.node, client, "umount", "/mnt/nfs-smoke")
        c.put(client, f"{WORK}/nfs-expected", "nfs-smoke\n")
        probe = "/mnt/nfs-smoke/nfs-probe"
        c.node(client, "cp", f"{WORK}/nfs-expected", probe)
        self.resources.callback(c.node, client, "rm", probe)

    @keyword("the bytes read through NFS match the payload")
    def verify_nfs(self):
        self.cluster.node(self.cluster.nodes[2], "cmp", f"{WORK}/nfs-expected",
                          "/mnt/nfs-smoke/nfs-probe")

    def _fixture_certificate(self, component, *, days=8):
        c = self.cluster
        names = ",".join(f"IP:{ip}" for ip in c.ips.values())
        with TemporaryDirectory(prefix="ceph-fixture-tls-") as tmp:
            cert, key = Path(tmp) / "certificate.pem", Path(tmp) / "key.pem"
            c.cmd.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                       "-nodes", "-sha256", "-days", str(days), "-subj",
                       f"/CN=Ceph {component} smoke", "-addext",
                       f"subjectAltName={names}", "-keyout", str(key),
                       "-out", str(cert)], sensitive=True)
            key_pem = key.read_text()
            c.cmd.secrets.update(key_pem.splitlines())
            return cert.read_text(), key_pem

    @keyword("the dashboard has HTTPS enabled and a test user")
    def dashboard_user(self):
        c = self.cluster
        c.ceph("config", "set", "mgr", "mgr/dashboard/ssl", "true")
        c.ceph("mgr", "module", "enable", "dashboard")
        # The certificate covers any fixture manager that becomes active.
        cert, key = self._fixture_certificate("Dashboard")
        c.put(c.nodes[0], f"{WORK}/dashboard.pem", cert)
        c.put(c.nodes[0], f"{WORK}/dashboard.key", key)
        c.ceph("dashboard", "set-ssl-certificate", "-i", "/work/dashboard.pem")
        c.ceph("dashboard", "set-ssl-certificate-key", "-i",
               "/work/dashboard.key", sensitive=True)
        c.node(c.nodes[0], "rm", f"{WORK}/dashboard.key")
        c.ceph("mgr", "module", "disable", "dashboard")
        c.ceph("mgr", "module", "enable", "dashboard")
        self.dashboard_password = secrets.token_urlsafe(24) + "aA1!"
        c.cmd.secrets.add(self.dashboard_password)
        c.put(c.nodes[0], f"{WORK}/dashboard-password",
              self.dashboard_password)
        c.ceph("dashboard", "ac-user-create", "smoke-admin", "administrator",
               "-i", "/work/dashboard-password", sensitive=True)
        self.resources.callback(c.ceph, "dashboard", "ac-user-delete",
                                "smoke-admin")

    @keyword("the test user authenticates with the dashboard over verified "
             "HTTPS")
    def dashboard_login(self):
        c = self.cluster
        self.dashboard_url = c.manager_url("dashboard").rstrip("/")
        if urlsplit(self.dashboard_url).scheme != "https":
            raise RuntimeError("Dashboard did not advertise HTTPS")
        self.dashboard_curl = ["curl", "-fsS", "--proto", "=https", "--cacert",
                               f"{WORK}/dashboard.pem", "--connect-timeout",
                               "10", "--max-time", "30", "-H",
                               "Accept: application/vnd.ceph.api.v1.0+json"]
        credentials = json.dumps({"username": "smoke-admin",
                                  "password": self.dashboard_password})
        login = wait_for("dashboard login", lambda: json.loads(c.node(
            c.nodes[0], *self.dashboard_curl, "-H",
            "Content-Type: application/json", "--data-binary", "@-",
            f"{self.dashboard_url}/api/auth",
            input=credentials, sensitive=True)))
        self.dashboard_token = login["token"]
        c.cmd.secrets.add(self.dashboard_token)

    @keyword("the authenticated dashboard health API responds successfully")
    def verify_dashboard(self):
        response = self.cluster.node(
            self.cluster.nodes[0], *self.dashboard_curl,
            "-H", f"Authorization: Bearer {self.dashboard_token}",
            "--write-out", r"\n%{http_code}",
            f"{self.dashboard_url}/api/health/minimal", sensitive=True)
        body, _, status = response.rpartition("\n")
        if status != "200":
            code = status if re.fullmatch(r"[0-9]{3}", status) else "unknown"
            raise RuntimeError(f"Dashboard health API returned HTTP {code}, "
                               "expected 200")
        try:
            result = json.loads(body)
        except ValueError:
            raise RuntimeError("Dashboard health API did not return JSON") \
                from None
        health = result.get("health") if isinstance(result, dict) else None
        health_status = None
        if isinstance(health, dict):
            health_status = health.get("status")
        if not isinstance(health_status, str) or not health_status.strip():
            raise RuntimeError("Dashboard health response lacks health.status")

    @keyword("the Prometheus manager module is enabled")
    def enable_prometheus(self):
        self.cluster.ceph("mgr", "module", "enable", "prometheus")

    @keyword("the Prometheus endpoint is scraped")
    def scrape_prometheus(self):
        c = self.cluster
        self.metrics_url = c.manager_url("prometheus").rstrip("/") + "/metrics"

        def scrape():
            return c.node(c.nodes[0], "curl", "-fsS", "--max-time", "30",
                          self.metrics_url)

        self.metrics = wait_for("Ceph metrics", scrape)

    @keyword("the response contains the Ceph health metric")
    def verify_metrics(self):
        c = self.cluster

        def health_metric():
            if "ceph_health_status" in self.metrics:
                return True
            self.metrics = c.node(c.nodes[0], "curl", "-fsS", "--max-time",
                                  "30", self.metrics_url)
            return "ceph_health_status" in self.metrics

        wait_for("Ceph health metric", health_metric)

    @keyword("a replicated RBD pool with image mirroring enabled")
    def rbd_mirror_pool(self):
        c = self.cluster
        c.pool("smoke-mirror")
        c.container("rbd", "pool", "init", "smoke-mirror")
        c.container("rbd", "mirror", "pool", "enable", "smoke-mirror", "image")

    @keyword("an RBD mirror daemon is deployed")
    def deploy_rbd_mirror(self):
        self._deploy_mirror("rbd-mirror")

    @keyword("the RBD mirror daemon is running the candidate image")
    def verify_rbd_mirror(self):
        self.cluster.service_ready("rbd-mirror")

    @keyword("an active CephFS filesystem with snapshot mirroring enabled")
    def cephfs_snapshot_mirroring(self):
        c = self.cluster
        c.filesystem()
        c.ceph("mgr", "module", "enable", "mirroring")
        c.ceph("fs", "snapshot", "mirror", "enable", "smoke-fs")
        self.resources.callback(c.ceph, "fs", "snapshot", "mirror", "disable",
                                "smoke-fs")

    @keyword("a CephFS mirror daemon is deployed")
    def deploy_cephfs_mirror(self):
        self._deploy_mirror("cephfs-mirror")

    @keyword("the CephFS mirror daemon is running the candidate image")
    def verify_cephfs_mirror(self):
        self.cluster.service_ready("cephfs-mirror")

    def _deploy_mirror(self, name):
        c = self.cluster
        self.resources.callback(c.remove_service, name)
        c.ceph("orch", "apply", name, "--placement", f"1 {c.nodes[2]}")

    @keyword("a replicated RBD pool for iSCSI and a test API user")
    def iscsi_pool(self):
        c = self.cluster
        c.node(c.nodes[1], "modprobe", "target_core_user")
        c.pool("smoke-iscsi")
        c.container("rbd", "pool", "init", "smoke-iscsi")
        self.iscsi_password = secrets.token_urlsafe(24)
        c.cmd.secrets.add(self.iscsi_password)

    @keyword("the iSCSI gateway is deployed on the candidate image")
    def deploy_iscsi(self):
        c = self.cluster
        spec = {"service_type": "iscsi", "service_id": "smoke-iscsi",
                "placement": {"hosts": [c.nodes[1]]},
                "spec": {"pool": "smoke-iscsi", "api_user": "smoke-admin",
                         "api_password": self.iscsi_password,
                         "api_secure": False,
                         "trusted_ip_list": ",".join(c.ips.values())}}
        c.put(c.nodes[0], f"{WORK}/iscsi.json", json.dumps(spec))
        self.resources.callback(c.remove_service, "iscsi.smoke-iscsi")
        c.ceph("orch", "apply", "-i", "/work/iscsi.json", sensitive=True)
        c.service_ready("iscsi.smoke-iscsi")

    @keyword("the authenticated iSCSI configuration API returns a JSON object")
    def verify_iscsi(self):
        c = self.cluster
        url = f"http://{c.ips[c.nodes[1]]}:5000/api/config"
        wait_for("iSCSI API", lambda: isinstance(json.loads(c.node(
            c.nodes[0], "curl", "-fsS", "--max-time", "30", "--user",
            f"smoke-admin:{self.iscsi_password}", url, sensitive=True)), dict))
