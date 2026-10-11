"""Credential-free loopback ingress for the otherwise internal-only fixture stack."""
from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
               "te", "trailer", "transfer-encoding", "upgrade"}


class Gateway(BaseHTTPRequestHandler):
    timeout = 30  # A stalled or trickling client cannot hold a thread forever.

    def log_message(self, *_):
        pass

    def proxy(self):
        if not self.path.startswith("/") or self.path.startswith("//"):
            self.send_error(400)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if length < 0 or length > 2_000_000 or "Transfer-Encoding" in self.headers:
            self.send_error(413)
            return
        body = self.rfile.read(length)
        headers = {key: value for key, value in self.headers.items() if key.lower() not in HOP_HEADERS}
        headers["Connection"] = "close"
        upstream = http.client.HTTPConnection("api", 8000, timeout=30)
        try:
            upstream.request(self.command, self.path, body, headers)
            response = upstream.getresponse()
            data = response.read(4_000_001)
            if len(data) > 4_000_000:
                raise ValueError("Upstream response limit")
            self.send_response(response.status)
            for key, value in response.getheaders():
                if key.lower() not in HOP_HEADERS | {"content-length"}:
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (OSError, http.client.HTTPException, ValueError):
            self.send_error(502)
        finally:
            upstream.close()

    do_GET = proxy
    do_POST = proxy


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Gateway).serve_forever()
