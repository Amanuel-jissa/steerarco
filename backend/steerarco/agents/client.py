"""A deliberately small HTTP SDK. Authority remains entirely on the server."""
from __future__ import annotations

import ipaddress
import hashlib
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID


class GovernanceError(Exception):
    def __init__(self, code: str, detail: str = "", status: int | None = None):
        super().__init__(code + (": " + detail if detail else ""))
        self.code, self.detail, self.status = code, detail, status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise GovernanceError("REDIRECT_DENIED")


def endpoint_url(value: str, *, allow_private_http: bool = False) -> str:
    """HTTP is restricted to explicit local service networks; TLS otherwise."""
    parsed = urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
        raise ValueError("INVALID_ENDPOINT")
    local = parsed.hostname == "localhost"
    try:
        address = ipaddress.ip_address(parsed.hostname)
        local = local or address.is_loopback
    except ValueError:
        pass
    if parsed.scheme != "https" and not (parsed.scheme == "http" and (local or allow_private_http)):
        raise ValueError("TLS_REQUIRED")
    return value.rstrip("/")


def json_object(raw: bytes) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise GovernanceError("INVALID_JSON", "duplicate key")
            result[key] = value
        return result
    def invalid_constant(value):
        raise GovernanceError("INVALID_JSON", value)
    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise GovernanceError("INVALID_JSON") from exc
    if not isinstance(value, dict):
        raise GovernanceError("INVALID_JSON", "object required")
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 64:
            raise GovernanceError("JSON_DEPTH_LIMIT")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    return value


class JSONHTTP:
    """Bounded single-attempt transport; never retries an uncertain mutation."""
    def __init__(self, base_url, token, *, timeout=15.0, max_bytes=1_048_576,
                 allow_private_http=False):
        self.base_url = endpoint_url(base_url, allow_private_http=allow_private_http)
        if not isinstance(token, str) or not token or "\n" in token or "\r" in token:
            raise ValueError("INVALID_TOKEN")
        if not 0 < timeout <= 120 or not 1 <= max_bytes <= 4_194_304:
            raise ValueError("INVALID_TRANSPORT_LIMIT")
        self.token, self.timeout, self.max_bytes = token, timeout, max_bytes
        self.opener = build_opener(NoRedirect())

    def request(self, method, path, payload=None, *, key=None):
        if not path.startswith("/") or "?" in path or "#" in path:
            raise ValueError("INVALID_PATH")
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
            if len(body) > self.max_bytes:
                raise GovernanceError("REQUEST_LIMIT")
            headers["Content-Type"] = "application/json"
        if key is not None:
            if not isinstance(key, str) or re.fullmatch(r"[!-~]{1,128}", key) is None:
                raise ValueError("INVALID_IDEMPOTENCY_KEY")
            headers["Idempotency-Key"] = key
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(self.max_bytes)
                if len(raw) >= self.max_bytes:
                    raise GovernanceError("RESPONSE_LIMIT")
                return json_object(raw)
        except HTTPError as exc:
            raw = exc.read(self.max_bytes)
            try:
                problem = json_object(raw)
            except GovernanceError:
                problem = {}
            code = str(problem.get("code", problem.get("reason_code", "HTTP_ERROR")))
            # The server appends a fixed reason list for rule refusals only.
            message = problem.get("message")
            detail = ""
            if isinstance(message, str) and ": " in message:
                candidate = message.split(": ", 1)[1]
                if re.fullmatch(r"[A-Za-z0-9_:,]{1,600}", candidate):
                    detail = candidate
            raise GovernanceError(code, detail, status=exc.code) from exc
        except (URLError, TimeoutError, OSError) as exc:
            # A failed response says nothing about whether the server committed.
            raise GovernanceError("TRANSPORT_UNCERTAIN", "query status or repeat the SAME idempotency key") from exc


def resource_id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("INVALID_RESOURCE_ID") from exc


class GovernedClient:
    """Only proposal/observation interfaces; no approvals or evidence creation."""
    def __init__(self, base_url, token, **options):
        self.http = JSONHTTP(base_url.rstrip("/") + "/v1/agent", token, **options)

    def list_packages(self):
        return self.http.request("GET", "/packages")

    def context(self):
        """What the operator currently allows this agent to do; grants nothing."""
        return self.http.request("GET", "/context")

    def propose_task(self, envelope, *, key):
        if (not isinstance(envelope, dict) or set(envelope) - {"schema_version", "package", "payload", "model_policy"}
                or not {"schema_version", "package", "payload"} <= set(envelope)):
            raise ValueError("INVALID_TASK_ENVELOPE")
        if envelope["schema_version"] != "steerarco.task_envelope/1":
            raise ValueError("INVALID_TASK_ENVELOPE")
        package = envelope["package"]
        if not isinstance(package, dict) or set(package) != {"name", "version", "digest"}:
            raise ValueError("INVALID_PACKAGE_REFERENCE")
        if not isinstance(envelope["payload"], dict) or "schema_version" not in envelope["payload"]:
            raise ValueError("VERSIONED_PAYLOAD_REQUIRED")
        return self.http.request("POST", "/proposals", envelope, key=key)

    def proposal(self, proposal_id):
        return self.http.request("GET", "/proposals/" + resource_id(proposal_id))

    def status(self, root_id):
        return self.http.request("GET", "/tasks/" + resource_id(root_id))

    def observations(self, root_id):
        return self.http.request("GET", "/tasks/" + resource_id(root_id) + "/observations")

    def submit_segment(self, root_id, action, arguments, *, key):
        if not isinstance(action, str) or not isinstance(arguments, dict):
            raise ValueError("INVALID_ACTION_PROPOSAL")
        return self.http.request("POST", "/tasks/" + resource_id(root_id) + "/segments",
                                 {"schema_version": "steerarco.action_proposal/1",
                                  "action": action, "arguments": arguments}, key=key)

    def admit_model_request(self, root_id, payload, *, key):
        """Bridge-only helper; the server checks root permission and charges ledger."""
        return self.http.request("POST", "/tasks/" + resource_id(root_id) + "/model-requests", payload, key=key)

    def wait_for_review(self, root_id, *, timeout=30.0, poll_interval=1.0):
        if not 0 <= timeout <= 60 or not 0.05 <= poll_interval <= 5:
            raise ValueError("INVALID_WAIT_LIMIT")
        until = time.monotonic() + timeout
        while True:
            result = self.status(root_id)
            state = result.get("status", result.get("lifecycle"))
            if state in {"WAITING_REVIEW", "PAUSED_REVIEW", "BLOCKED", "OUTCOME_UNKNOWN", "UNCERTAIN", "RECOVERED", "REVOKED", "EXPIRED", "FAILED", "WAITING_CONFIRMATION", "CANCELLED", "SUCCEEDED", "COMPLETED"}:
                return result
            remaining = until - time.monotonic()
            if remaining <= 0:
                return {"status": "WAIT_TIMEOUT", "last_observed": result}
            time.sleep(min(poll_interval, remaining))


class EvaluationClient:
    """Proposal/status/bounded action client. No author, publish or approve API."""
    def __init__(self, base_url, token, **options):
        parsed=urlsplit(base_url)
        if parsed.path not in ('','/'):
            raise ValueError('EVALUATION_BASE_ORIGIN_REQUIRED')
        self.http=JSONHTTP(base_url,token,**options)

    def context(self):
        from .evaluation_wire import validate
        return validate(self.http.request('GET','/v2/evaluation/context'),'EvaluationContext')

    def propose(self, case_id, workflow_digest, note='', *, key):
        from .evaluation_wire import validate
        payload=validate({'case_id':case_id,'workflow_digest':workflow_digest,'note':note},'Nomination')
        return self._command('/v2/evaluation/proposals',payload,key,'ProposalRecord')

    def _command(self,path,payload,key,definition):
        from .evaluation_wire import validate
        result=validate(self.http.request('POST',path,payload,key=key),definition)
        receipt=validate(result.get('command_receipt'),'CommandReceipt')
        request_digest=hashlib.sha256(b'steerarco:evaluation-wire-request:1\n'+
            json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        if receipt['command']!=path or receipt['request_digest']!=request_digest:
            raise GovernanceError('COMMAND_RECEIPT_MISMATCH')
        return result

    def proposals(self):
        return self.http.request('GET','/v2/evaluation/proposals')

    def jobs(self):
        return self.http.request('GET','/v2/evaluation/jobs')

    def status(self, root_id):
        from .evaluation_wire import validate
        return validate(self.http.request('GET','/v2/evaluation/jobs/'+resource_id(root_id)),'JobRecord')

    def evidence(self, root_id):
        return self.http.request('GET','/v2/evaluation/jobs/'+resource_id(root_id)+'/evidence')

    def request_action(self, root_id, action, *, key, expected_view_revision=None):
        from .evaluation_wire import validate
        if action not in ('prepare','run_workflow','resume_workflow','observe_refund','observe_notice','refresh_payment','reserve_branch'):
            raise GovernanceError('UNREGISTERED_TOOL')
        payload={}
        if action=='reserve_branch':
            payload=validate({'expected_view_revision':expected_view_revision},'JobAction')
        elif expected_view_revision is not None:
            raise GovernanceError('INVALID_TOOL_ARGUMENTS')
        return self._command('/v2/evaluation/jobs/'+resource_id(root_id)+'/actions/'+action,payload,key,'JobRecord')
