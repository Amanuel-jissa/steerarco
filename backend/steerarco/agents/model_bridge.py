"""Credential-bearing fixed model endpoint, with durable admission per dispatch.

This process must be network-isolated using the documented Compose boundary.
Python classes alone cannot constrain an externally hosted agent's network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .client import GovernedClient, GovernanceError, NoRedirect, endpoint_url, json_object, resource_id
from .llm import GOVERNED_TOOLS


class ModelBridge:
    def __init__(self, *, api_url, model_url, model, api_key, max_tokens=1024,
                 output_max_bytes=65_536, timeout=60, allow_private_http=False,
                 allow_local_model=False, client_factory=GovernedClient, allowed_root=None):
        self.api_url = endpoint_url(api_url, allow_private_http=allow_private_http)
        self.model_url = endpoint_url(model_url)
        if urlsplit(self.model_url).scheme != "https" and not allow_local_model:
            raise ValueError("MODEL_TLS_REQUIRED")
        if not model or not api_key or "\r" in api_key or "\n" in api_key:
            raise ValueError("MODEL_CONFIGURATION_REQUIRED")
        if not 1 <= max_tokens <= 16_384 or not 1024 <= output_max_bytes <= 1_048_576 or not 0 < timeout <= 120:
            raise ValueError("INVALID_MODEL_LIMIT")
        self.model, self.api_key = model, api_key
        self.max_tokens, self.output_max_bytes, self.timeout = max_tokens, output_max_bytes, timeout
        self.allow_private_http, self.client_factory = allow_private_http, client_factory
        self.allowed_root = resource_id(allowed_root) if allowed_root is not None else None
        self.opener = build_opener(NoRedirect())

    def complete(self, token, payload):
        if not isinstance(payload, dict) or set(payload) != {"request_id", "root_id", "messages", "tools"}:
            raise GovernanceError("INVALID_MODEL_REQUEST")
        root = resource_id(payload["root_id"])
        if self.allowed_root is not None and root != self.allowed_root:
            raise GovernanceError("MODEL_ROOT_MISMATCH")
        request_id = resource_id(payload["request_id"])
        # Tools are a fixed bridge configuration, never document/model authority.
        if payload["tools"] != GOVERNED_TOOLS:
            raise GovernanceError("UNREGISTERED_AGENT_TOOL")
        messages = payload["messages"]
        if not isinstance(messages, list) or not 1 <= len(messages) <= 160:
            raise GovernanceError("MODEL_INPUT_LIMIT")
        for message in messages:
            if not isinstance(message, dict) or set(message) - {"role", "content", "tool_calls", "tool_call_id"} or message.get("role") not in {"system", "user", "assistant", "tool"}:
                raise GovernanceError("INVALID_MODEL_MESSAGE")
            if message.get("content") is not None and not isinstance(message["content"], str):
                raise GovernanceError("INVALID_MODEL_MESSAGE")
        body = json.dumps({"model": self.model, "messages": messages,
                           "tools": GOVERNED_TOOLS, "tool_choice": "auto",
                           "max_tokens": self.max_tokens, "stream": False},
                          ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if len(body) > 524_288:
            raise GovernanceError("MODEL_INPUT_LIMIT")
        client = self.client_factory(self.api_url, token, allow_private_http=self.allow_private_http)
        admission = client.admit_model_request(root, {
            "schema_version": "steerarco.model_request/1", "model": self.model,
            "endpoint": self.model_url,
            "request_digest": hashlib.sha256(body).hexdigest(), "request_bytes": str(len(body)),
            "output_max_bytes": str(self.output_max_bytes)}, key="model-" + request_id)
        if admission.get("status") != "ADMITTED":
            raise GovernanceError("MODEL_ADMISSION_DENIED")
        request = Request(self.model_url, data=body, headers={"Authorization": "Bearer " + self.api_key,
                          "Content-Type": "application/json", "Accept": "application/json"}, method="POST")
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(self.output_max_bytes)
                if len(raw) >= self.output_max_bytes:
                    raise GovernanceError("MODEL_OUTPUT_LIMIT")
                result = json_object(raw)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            # Charge remains spent. A new invocation needs a new admission.
            raise GovernanceError("MODEL_TRANSPORT_UNCERTAIN") from exc
        result["steerarco_model_usage"] = {"request_bytes": str(len(body)),
                                          "response_bytes": str(len(raw)),
                                          "charged_output_max_bytes": str(self.output_max_bytes)}
        return result


def handler(bridge):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # No credential, prompt or document logs.

        def do_POST(self):
            try:
                if self.path != "/v1/completions" or self.headers.get("Transfer-Encoding"):
                    raise GovernanceError("INVALID_MODEL_REQUEST")
                authorization = self.headers.get("Authorization", "")
                if not authorization.startswith("Bearer "):
                    raise GovernanceError("UNAUTHENTICATED")
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1_048_576:
                    raise GovernanceError("MODEL_INPUT_LIMIT")
                self.connection.settimeout(15)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise GovernanceError("INVALID_MODEL_REQUEST")
                result = bridge.complete(authorization[7:], json_object(raw))
                status = 200
            except (GovernanceError, ValueError, TypeError, TimeoutError) as exc:
                result, status = {"code": getattr(exc, "code", "INVALID_MODEL_REQUEST")}, 400
            data = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args()
    bridge = ModelBridge(api_url=os.environ["STEERARCO_API_URL"], model_url=os.environ["STEERARCO_MODEL_URL"],
                         model=os.environ["STEERARCO_MODEL_NAME"], api_key=os.environ["STEERARCO_MODEL_API_KEY"],
                         max_tokens=int(os.environ.get("STEERARCO_MODEL_MAX_TOKENS", "1024")),
                         output_max_bytes=int(os.environ.get("STEERARCO_MODEL_OUTPUT_BYTES", "65536")),
                         allowed_root=os.environ["STEERARCO_AGENT_ROOT"],
                         allow_private_http=os.environ.get("STEERARCO_INTERNAL_HTTP") == "1")
    ThreadingHTTPServer((args.host, args.port), handler(bridge)).serve_forever()


if __name__ == "__main__":
    main()
