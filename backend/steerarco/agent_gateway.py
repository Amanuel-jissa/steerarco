"""Narrow, credential-free ingress from an untrusted hosted agent network."""
from __future__ import annotations

import http.client
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID

MAX_REQUEST_BYTES = 524_288
MAX_RESPONSE_BYTES = 1_048_576


class AgentGateway(BaseHTTPRequestHandler):
    upstream_host = "api"
    upstream_port = 8000
    allowed_root = None

    def log_message(self, *_):
        # Observations, task text, credentials and model output are not log data.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def proxy(self):
        # Root isolation is necessary even when an identity may read multiple
        # roots: observations from another root must not enter this model session.
        # Exact matching also excludes escaped paths, queries and traversal.
        root_path = "/v1/agent/tasks/" + self.allowed_root if self.allowed_root else None
        if not root_path:
            allowed_paths = set()
        elif self.command == "GET":
            allowed_paths = {root_path, root_path + "/observations"}
        else:
            allowed_paths = {root_path + suffix for suffix in ("/segments", "/plans", "/model-requests")}
        if self.path not in allowed_paths:
            self.send_error(403, "Hosted agent root route required")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) > 1:
            self.send_error(400)
            return
        try:
            length = int(lengths[0]) if lengths else 0
        except ValueError:
            self.send_error(400)
            return
        if not 0 <= length <= MAX_REQUEST_BYTES:
            self.send_error(413)
            return
        body = self.rfile.read(length)
        if len(body) != length:
            self.send_error(400)
            return
        # No operator cookies, CSRF credentials, proxy instructions or host override.
        headers = {key: self.headers[key] for key in (
            "Authorization", "Content-Type", "Idempotency-Key") if key in self.headers}
        headers["Connection"] = "close"
        upstream = http.client.HTTPConnection(self.upstream_host, self.upstream_port, timeout=30)
        try:
            upstream.request(self.command, self.path, body, headers)
            response = upstream.getresponse()
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise ValueError("Response limit")
            self.send_response(response.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        except (OSError, http.client.HTTPException, ValueError):
            self.send_error(502, "Governance service unavailable")
        finally:
            upstream.close()

    do_GET = proxy
    do_POST = proxy


if __name__ == "__main__":
    AgentGateway.allowed_root = str(UUID(os.environ["STEERARCO_AGENT_ROOT"]))
    ThreadingHTTPServer(("0.0.0.0", 8080), AgentGateway).serve_forever()
