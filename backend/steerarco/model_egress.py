"""CONNECT-only egress for one operator-configured public HTTPS model host.

The model bridge is the sole network peer. This proxy has no provider credential,
does not decrypt TLS and cannot choose another destination from request content.
"""
from __future__ import annotations

import ipaddress
import os
import select
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MAX_TUNNEL_BYTES = 2_097_152
MAX_TUNNEL_SECONDS = 60


def configured_host(url: str) -> str:
    endpoint = urlsplit(url)
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username
            or endpoint.password or endpoint.port not in (None, 443)
            or endpoint.fragment or endpoint.query):
        raise ValueError("Model endpoint must be HTTPS on port 443 without credentials, query or fragment")
    host = endpoint.hostname.lower()
    if not all(part and all(c.isascii() and (c.isalnum() or c == "-") for c in part)
               for part in host.split(".")):
        raise ValueError("A public DNS hostname is required")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    raise ValueError("A public DNS hostname is required")


def public_addresses(host: str):
    results = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(item[4][0]) for item in results]
    if not addresses or any(not address.is_global or address.is_multicast or address.is_reserved for address in addresses):
        raise ValueError("Private, loopback, link-local and reserved endpoints are denied")
    return results


class ModelEgress(BaseHTTPRequestHandler):
    allowed_host = ""

    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def do_CONNECT(self):
        if self.path != self.allowed_host + ":443" or self.headers.get("Content-Length") or "Transfer-Encoding" in self.headers:
            self.send_error(403, "Unapproved model destination")
            return
        upstream = None
        try:
            # Connect to the checked address itself: do not re-resolve after checking.
            for family, kind, proto, _, address in public_addresses(self.allowed_host):
                candidate = socket.socket(family, kind, proto)
                candidate.settimeout(10)
                try:
                    candidate.connect(address)
                except OSError:
                    candidate.close()
                    continue
                upstream = candidate
                break
            if upstream is None:
                raise OSError("No model destination available")
        except (OSError, ValueError):
            self.send_error(502, "Model destination unavailable")
            return
        self.send_response(200, "Connection Established")
        self.end_headers()
        total = 0
        expires = time.monotonic() + MAX_TUNNEL_SECONDS
        try:
            while total < MAX_TUNNEL_BYTES and time.monotonic() < expires:
                readable, _, _ = select.select([self.connection, upstream], [], [], min(1, max(0, expires - time.monotonic())))
                for source in readable:
                    data = source.recv(min(65_536, MAX_TUNNEL_BYTES - total))
                    if not data:
                        return
                    total += len(data)
                    destination = upstream if source is self.connection else self.connection
                    destination.sendall(data)
        except OSError:
            pass
        finally:
            upstream.close()
            self.close_connection = True


if __name__ == "__main__":
    ModelEgress.allowed_host = configured_host(os.environ["STEERARCO_MODEL_URL"])
    ThreadingHTTPServer(("0.0.0.0", 8094), ModelEgress).serve_forever()
