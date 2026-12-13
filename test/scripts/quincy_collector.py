"""Loopback-only collector admission for disposable Quincy Minikube."""

from base64 import b64encode
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import ssl
import subprocess
import tempfile

IDS = ("runAsUser", "runAsGroup")
MESSAGE = ("The Beta fixture requires the approved Rook crash collector "
           "to run as 64045:64045")
PATCH = b64encode(
    json.dumps(
        [
            {
                "op": action,
                "path": "/spec/containers/0/securityContext/" + key,
                "value": value,
            }
            for action, value in (("test", 167), ("replace", 64045))
            for key in IDS
        ]
    ).encode()
).decode()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        path = self.path.partition("?")[0]
        if path not in ("/mutate", "/validate") or not 0 < size < 1024 * 1024:
            self.send_error(400)
            return
        review = json.loads(self.rfile.read(size))
        request = review["request"]
        if (
            review["apiVersion"] != "admission.k8s.io/v1"
            or review["kind"] != "AdmissionReview"
            or request["operation"] != "CREATE"
            or request["namespace"] != "rook-ceph"
            or request["resource"].get("group", "")
            or request["resource"]["version"] != "v1"
            or request["resource"]["resource"] != "pods"
            or request["userInfo"]["username"]
            != "system:serviceaccount:kube-system:replicaset-controller"
        ):
            self.send_error(400)
            return
        # The API server checks the owner, app, command and digest in CEL.
        (container,) = request["object"]["spec"]["containers"]
        context = container.get("securityContext", {})
        pair = tuple(context.get(key) for key in IDS)
        response = {"uid": request["uid"], "allowed": True}
        if path == "/mutate" and pair == (167, 167):
            response.update(patchType="JSONPatch", patch=PATCH)
        elif pair != (64045, 64045):
            response.update(allowed=False, status={"message": MESSAGE})
        body = json.dumps(
            {
                "apiVersion": "admission.k8s.io/v1",
                "kind": "AdmissionReview",
                "response": response,
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CollectorServer(HTTPServer):
    def get_request(self):
        # Bound TLS negotiation and body reads below the API's 2s timeout.
        sock, addr = super().get_request()
        sock.settimeout(1)
        try:
            return context.wrap_socket(sock, server_side=True), addr
        except OSError:
            sock.close()
            raise


context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
with tempfile.TemporaryDirectory() as tmp:
    key, crt = Path(tmp) / "key", Path(tmp) / "cert"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            key,
            "-out",
            crt,
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "extendedKeyUsage=serverAuth",
        ],
        check=True,
    )
    context.load_cert_chain(crt, key)
    public = b64encode(crt.read_bytes()).decode()
server = CollectorServer(("127.0.0.1", 0), Handler)
Path("endpoint.json").write_text(
    json.dumps(
        {
            "url": "https://127.0.0.1:" + str(server.server_port),
            "caBundle": public,
        }
    )
)
server.serve_forever()
