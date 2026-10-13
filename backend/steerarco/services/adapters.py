"""Narrow provider adapters. Only the kernel may call these with stored credentials.

The provider transport is a trusted observer; provider content is still untrusted
input. HTTP acceptance is not email delivery. Writes are never automatically
retried. A failed response or failed readback after a possible write is UNKNOWN.
GitHub issue PATCH has no documented atomic compare-and-swap: its updated_at
precondition is a stale-content check, not a concurrency/rollback guarantee.
"""
from __future__ import annotations

import base64
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses
import hashlib
import json
import re
import socket
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request


MAX_RESPONSE_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 15
OFFICIAL_HOSTS = frozenset({'gmail.googleapis.com', 'www.googleapis.com',
                           'oauth2.googleapis.com', 'api.github.com'})
GOOGLE_SCOPE = 'https://www.googleapis.com/auth/'
REFERENCE_SCHEMAS = {
    'gmail': {'version': 'v1', 'revision': '20260727',
        'url': 'https://raw.githubusercontent.com/googleapis/google-api-python-client/3974f97bbdfe42c27f0f3f246be2184e41e64291/googleapiclient/discovery_cache/documents/gmail.v1.json',
        'sha256': '1dce9f6dcfd7df99b25b35a368c15eb50bf9df2a605191e0d86817be9a477ed5'},
    'google_calendar': {'version': 'v3', 'revision': '20260708',
        'url': 'https://raw.githubusercontent.com/googleapis/google-api-python-client/3974f97bbdfe42c27f0f3f246be2184e41e64291/googleapiclient/discovery_cache/documents/calendar.v3.json',
        'sha256': '8c3010e96ba9963bd7b44d1cf663ee87f270a977575dc25ec0023067943cac1a'},
    'github': {'version': '2022-11-28', 'revision': '1.1.4',
        'url': 'https://raw.githubusercontent.com/github/rest-api-description/836ce198db13a6fb194547e53eea99c6ddae495b/descriptions/api.github.com/api.github.com.json',
        'sha256': 'f3efa055b46b43f5f133ecf792a36a7f50cf8a4378cbd177390bc2bf8c6097cd'},
}
_PRIMARY_REQUEST = ContextVar('steerarco_primary_provider_request', default=None)


class ProviderError(ValueError):
    """Safe diagnostic: never include URLs, response bodies or credentials."""
    def __init__(self, code: str, status: int | None = None):
        self.code, self.status = code, status
        super().__init__(code)


class UncertainTransport(ProviderError):
    def __init__(self):
        super().__init__('PROVIDER_RESPONSE_UNAVAILABLE')


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class Outcome:
    state: str
    provider_id: str | None = None
    evidence: dict = field(default_factory=dict)
    receipt: str | None = None


@dataclass(frozen=True)
class PreparedRequest:
    """Immutable exact nonsecret request and conservative logical HTTP bounds."""
    method: str
    url: str
    headers: tuple[tuple[str, str], ...]
    body_base64: str
    body_sha256: str
    request_bytes_ceiling: str
    request_count: str
    read_count: str
    app_egress_bytes_ceiling: str

    def to_dict(self):
        return {'schema_version': 'steerarco.provider_request/1', 'method': self.method,
                'url': self.url, 'headers': dict(self.headers),
                'body_base64': self.body_base64, 'body_sha256': self.body_sha256,
                'request_bytes_ceiling': self.request_bytes_ceiling,
                'request_count': self.request_count, 'read_count': self.read_count,
                'app_egress_bytes_ceiling': self.app_egress_bytes_ceiling}


def _serialize_body(payload):
    return (None if payload is None else
            json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_transport(method: str, url: str, headers: dict, body: bytes | None,
                   timeout: int = TIMEOUT_SECONDS,
                   max_bytes: int = MAX_RESPONSE_BYTES) -> HttpResponse:
    """TLS verified, proxy/CA respecting, bounded and deliberately retry-free."""
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in OFFICIAL_HOSTS
            or parsed.port not in (None, 443) or parsed.username or parsed.password):
        raise ProviderError('UNSUPPORTED_PROVIDER_ENDPOINT')
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        response = urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        # Error bodies may echo credentials or submitted data. Do not read/log them.
        result = HttpResponse(exc.code, {k.lower(): v for k, v in exc.headers.items()}, b'{}')
        exc.close()
        return result
    except (urllib.error.URLError, OSError, socket.timeout):
        raise UncertainTransport() from None
    try:
        with response:
            payload = response.read(max_bytes + 1)
            if len(payload) > max_bytes:
                raise ProviderError('PROVIDER_RESPONSE_TOO_LARGE')
            return HttpResponse(response.status,
                                {k.lower(): v for k, v in response.headers.items()}, payload)
    except ProviderError:
        raise
    except (OSError, socket.timeout):
        raise UncertainTransport() from None


def _text(value, name, limit=1024, *, empty=False, multiline=False):
    if (not isinstance(value, str) or len(value.encode('utf-8')) > limit
            or (not empty and not value) or '\x00' in value
            or (not multiline and ('\r' in value or '\n' in value))):
        raise ProviderError('INVALID_' + name.upper())
    return value


def _token(credentials):
    if not isinstance(credentials, dict):
        raise ProviderError('INVALID_CREDENTIALS')
    return _text(credentials.get('access_token'), 'credentials', 8192)


def _keys(args, allowed, required=()):
    if not isinstance(args, dict) or set(args) - set(allowed) or set(required) - set(args):
        raise ProviderError('INVALID_ARGUMENTS')


def _id(value, name):
    value = _text(value, name, 128)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ProviderError('INVALID_' + name.upper())
    return value


def _limit(args):
    value = args.get('limit', '20')
    if isinstance(value, str) and re.fullmatch(r'[1-9][0-9]?', value):
        value = int(value)
    if type(value) is not int or not 1 <= value <= 50:
        raise ProviderError('INVALID_LIMIT')
    return str(value)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False).encode()).hexdigest()


def _json(response):
    if not 200 <= response.status < 300:
        raise ProviderError('PROVIDER_HTTP_' + str(response.status), response.status)
    if len(response.body) > MAX_RESPONSE_BYTES:
        raise ProviderError('PROVIDER_RESPONSE_TOO_LARGE')
    try:
        value = json.loads(response.body or b'{}')
    except (UnicodeError, ValueError):
        raise ProviderError('INVALID_PROVIDER_RESPONSE') from None
    if not isinstance(value, (dict, list)):
        raise ProviderError('INVALID_PROVIDER_RESPONSE')
    return value


class ServiceAdapter:
    service = ''
    actions: tuple[str, ...] = ()
    action_scopes: dict[str, tuple[str, ...]] = {}
    docs: tuple[str, ...] = ()
    version = '1'

    def __init__(self, transport: Callable | None = None):
        self.transport = transport or http_transport

    def describe(self):
        return {'service': self.service, 'adapter_version': self.version,
                'actions': list(self.actions),
                'required_scopes': {k: list(v) for k, v in self.action_scopes.items()},
                'provider_reference': dict(REFERENCE_SCHEMAS[self.service]),
                'documentation': list(self.docs), 'qualification': 'LIVE_TEST_REQUIRED'}

    def _request(self, credentials, method, url, payload=None, headers=None, *, form=False):
        if any(name.lower() == 'authorization' for name in headers or {}):
            raise ProviderError('INVALID_PROVIDER_HEADER')
        request_headers = {'Authorization': 'Bearer ' + _token(credentials),
                           'Accept': 'application/json'}
        request_headers.update(headers or {})
        body = None
        if payload is not None:
            body = urllib.parse.urlencode(payload).encode() if form else _serialize_body(payload)
            request_headers['Content-Type'] = ('application/x-www-form-urlencoded' if form
                                               else 'application/json')
        binding = _PRIMARY_REQUEST.get()
        if binding and binding['adapter'] is self:
            prepared = binding['request']
            primary = not binding['write'] or method != 'GET'
            if primary:
                nonsecret = {name: value for name, value in request_headers.items() if name != 'Authorization'}
                actual_body = body or b''
                if (binding['sent'] or method != prepared.method or url != prepared.url
                        or nonsecret != dict(prepared.headers)
                        or base64.b64encode(actual_body).decode() != prepared.body_base64
                        or hashlib.sha256(actual_body).hexdigest() != prepared.body_sha256):
                    code = ('PROVIDER_REQUEST_BINDING_MISMATCH_AFTER_DISPATCH' if binding['sent']
                            else 'PROVIDER_REQUEST_BINDING_MISMATCH')
                    raise ProviderError(code)
            measured = (len(method.encode()) + len(url.encode('utf-8')) + len(body or b'') + 1024
                        + sum(len(name.encode()) + len(value.encode('utf-8')) + 4
                              for name, value in request_headers.items()))
            if (binding['calls'] >= int(prepared.request_count)
                    or (method == 'GET' and binding['reads'] >= int(prepared.read_count))
                    or (primary and measured > int(prepared.request_bytes_ceiling))
                    or binding['egress'] + measured > int(prepared.app_egress_bytes_ceiling)):
                raise ProviderError('PROVIDER_REQUEST_BOUND_EXCEEDED_AFTER_DISPATCH' if binding['sent']
                                    else 'PROVIDER_REQUEST_BINDING_MISMATCH')
            if primary and binding['before_primary'] is not None:
                # Trusted server callback only. For updates this occurs after
                # the provider preflight GET, at the last mutation boundary.
                try:
                    binding['before_primary']()
                except Exception:
                    raise ProviderError('CURRENT_DISPATCH_AUTHORITY_DENIED') from None
            binding['calls'] += 1
            binding['reads'] += int(method == 'GET')
            binding['egress'] += measured
            if primary:
                binding['sent'] = True
        try:
            response = self.transport(method, url, request_headers, body,
                                      TIMEOUT_SECONDS, MAX_RESPONSE_BYTES)
        except ProviderError:
            raise
        except Exception:
            # A transport exception can contain token-bearing URLs; discard it.
            raise UncertainTransport() from None
        if not isinstance(response, HttpResponse):
            raise ProviderError('INVALID_PROVIDER_RESPONSE')
        return response

    def _get(self, credentials, url, *, headers=None):
        return _json(self._request(credentials, 'GET', url, headers=headers))

    def prepare_request(self, action, args, operation_id):
        """Pure exact request compilation: no tokens, persistence or provider IO.

        Counts include preflight and independent verification requests. Logical
        HTTP egress ceilings include an 8192-byte token and 2048 bytes of framing
        per request; response bodies are bounded ingress, not application egress.
        """
        _text(operation_id, 'operation_id', 128)
        if action not in self.actions:
            raise ProviderError('UNSUPPORTED_SERVICE_ACTION')
        args = self.validate(action, args)
        method, url, payload, extra_headers = self._primary_request(action, args, operation_id)
        headers = {'Accept': 'application/json', **extra_headers}
        body = _serialize_body(payload) or b''
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        primary_size = (len(method.encode()) + len(url.encode('utf-8')) + len(body)
                        + sum(len(name.encode()) + len(value.encode()) + 4 for name, value in headers.items())
                        + 8192 + 2048)
        requests = 1 if action in self.read_actions else (3 if action.endswith('.update') else 2)
        reads = 1 if requests <= 2 else 2
        # Provider identifiers and verification query strings are bounded by the
        # validators. This extra allowance dominates those secondary GET paths.
        secondary_size = 8192 + 2048 + len(url.encode('utf-8')) + 2048
        return PreparedRequest(method, url, tuple(sorted(headers.items())),
                               base64.b64encode(body).decode(), hashlib.sha256(body).hexdigest(),
                               str(primary_size), str(requests), str(reads),
                               str(primary_size + (requests - 1) * secondary_size))

    def _evidence(self, action, args, operation_id, **details):
        return {'schema_version': 'steerarco.provider_observation/1',
                'observer': 'server_http', 'service': self.service,
                'adapter_version': self.version, 'action': action,
                'provider_api_version': REFERENCE_SCHEMAS[self.service]['version'],
                'operation_id': operation_id, 'arguments_digest': _digest(args), **details}

    def execute(self, action, args, credential, operation_id, *, before_primary=None):
        """Execute after admission; before_primary is a trusted server hook only.

        HTTP/SDK/MCP arguments cannot carry this callback. It rechecks current
        authority after any update preflight and before the primary transport.
        Exceptions are sanitized, block the primary and cannot refund already
        charged reads or grant broader authority.
        """
        if before_primary is not None and not callable(before_primary):
            raise ProviderError('INVALID_TRUSTED_CALLBACK')
        _text(operation_id, 'operation_id', 128)
        if action not in self.actions:
            raise ProviderError('UNSUPPORTED_SERVICE_ACTION')
        _token(credential)
        # Validation must complete before any provider request.
        normalized = self.validate(action, args)
        write = action not in self.read_actions
        prepared = self.prepare_request(action, normalized, operation_id)
        binding = {'adapter': self, 'request': prepared, 'write': write,
                   'sent': False, 'calls': 0, 'reads': 0, 'egress': 0,
                   'before_primary': before_primary}
        token = _PRIMARY_REQUEST.set(binding)

        def failed(reason, *, definitive=False):
            # Only the primary (mutating) request can create a provider effect.
            # If it never left this process -- for example an update's preflight
            # GET failed with a 5xx or timed out, or the existing resource was
            # rejected -- the outcome is known: no effect. Calling that UNKNOWN
            # kept the operation's holds forever, because reconciliation can
            # never observe a write that was not sent.
            sent = binding['sent']
            state = 'UNKNOWN' if write and sent and not definitive else 'NO_EFFECT'
            return Outcome(state, evidence=self._evidence(action, normalized, operation_id,
                           reason=reason, retry_permitted=False, primary_request_sent=sent))
        try:
            return self._execute(action, normalized, credential, operation_id)
        except ProviderError as exc:
            definitive = (exc.status in {400, 401, 403, 404, 405, 409, 412, 422, 429}
                          or exc.code in ('PROVIDER_REQUEST_BINDING_MISMATCH', 'CURRENT_DISPATCH_AUTHORITY_DENIED'))
            return failed(exc.code, definitive=definitive)
        except (ValueError, TypeError, AttributeError, KeyError, UnicodeError):
            return failed('INVALID_PROVIDER_RESPONSE')
        except Exception:
            # e.g. RecursionError while decoding a hostile, deeply nested body.
            # Never let it escape: after a possible write it must stay UNKNOWN.
            return failed('UNEXPECTED_PROVIDER_FAILURE')
        finally:
            _PRIMARY_REQUEST.reset(token)

    def refresh(self, credentials):
        raise ProviderError('RECONNECTION_REQUIRED')

    def revoke(self, credentials):
        return {'provider_revoked': False, 'reason': 'PROVIDER_ACCOUNT_UI_REQUIRED'}

    def reconcile(self, action, args, credential, operation_id, provider_id=None):
        """Read-only observer for a durable started operation, never a retry.

        The broker must authorize the original tenant/operation and charge its
        read budget before calling. provider_id must come from a durable trusted
        receipt, never agent input. Unknown creates without attributable IDs stay
        uncertain; absence, version changes and HTTP errors do not prove no effect.
        """
        _text(operation_id, 'operation_id', 128)
        if action not in self.actions or action in self.read_actions:
            raise ProviderError('UNSUPPORTED_RECONCILIATION')
        _token(credential)
        args = self.validate(action, args)
        if provider_id is not None:
            _id(provider_id, 'provider_id')
        try:
            return self._reconcile(action, args, credential, operation_id, provider_id)
        except (ProviderError, ValueError, TypeError, AttributeError, KeyError, UnicodeError):
            return Outcome('UNKNOWN', provider_id, self._evidence(action, args, operation_id,
                           reconciliation=True, reason='READBACK_UNAVAILABLE_OR_CHANGED', retry_permitted=False))


class GoogleAdapter(ServiceAdapter):
    def _google_grant(self, credentials):
        token = _token(credentials)
        # Google's documented access-token introspection uses this query. This
        # URL stays inside the server transport and is never evidence/log output.
        data = self._get(credentials, 'https://oauth2.googleapis.com/tokeninfo?' +
                         urllib.parse.urlencode({'access_token': token}))
        if not isinstance(data, dict):
            raise ProviderError('INVALID_PROVIDER_RESPONSE')
        scope = data.get('scope')
        if not isinstance(scope, str):
            raise ProviderError('PROVIDER_SCOPES_UNAVAILABLE')
        _text(scope, 'provider_scopes', 32768, empty=True)
        if credentials.get('client_id') and data.get('aud') != credentials['client_id']:
            raise ProviderError('TOKEN_AUDIENCE_MISMATCH')
        return data, sorted(set(scope.split()))

    def refresh(self, credentials):
        values = {name: _text(credentials.get(name), name, 8192)
                  for name in ('client_id', 'client_secret', 'refresh_token')}
        data = _json(self._request(credentials, 'POST', 'https://oauth2.googleapis.com/token',
                                  {**values, 'grant_type': 'refresh_token'}, form=True))
        result = {**credentials, 'access_token': _text(data.get('access_token'), 'credentials', 8192)}
        if 'refresh_token' in data:
            result['refresh_token'] = _text(data['refresh_token'], 'refresh_token', 8192)
        return result

    def revoke(self, credentials):
        response = self._request(credentials, 'POST', 'https://oauth2.googleapis.com/revoke',
                                 {'token': _token(credentials)}, form=True)
        _json(response)
        return {'provider_revoked': True}

    def renew_access(self, credentials):
        """Return (credentials with a fresh access token, lifetime in seconds).

        Google access tokens expire after about an hour. The stored refresh
        token of this exact grant obtains a new one for the server process only:
        nothing is persisted, and the connection's revision, scopes and
        restrictions are unchanged. This is connection maintenance at Google's
        token endpoint, not a task effect; no task data is sent. Failures are
        reported as one fixed code without provider bodies or credentials.
        """
        try:
            values = {name: _text(credentials.get(name), name, 8192)
                      for name in ('client_id', 'client_secret', 'refresh_token')}
            body = urllib.parse.urlencode({**values, 'grant_type': 'refresh_token'}).encode()
            response = self.transport('POST', 'https://oauth2.googleapis.com/token',
                                      {'Accept': 'application/json',
                                       'Content-Type': 'application/x-www-form-urlencoded'},
                                      body, TIMEOUT_SECONDS, MAX_RESPONSE_BYTES)
            if not isinstance(response, HttpResponse):
                raise ProviderError('INVALID_PROVIDER_RESPONSE')
            data = _json(response)
            if not isinstance(data, dict) or str(data.get('token_type', 'Bearer')).lower() != 'bearer':
                raise ProviderError('INVALID_PROVIDER_RESPONSE')
            token = _text(data.get('access_token'), 'credentials', 8192)
            lifetime = data.get('expires_in', 3600)
            if type(lifetime) is not int:
                lifetime = 3600
        except Exception:
            raise ProviderError('PROVIDER_TOKEN_RENEWAL_FAILED') from None
        return {**credentials, 'access_token': token}, min(max(lifetime, 60), 86400)


class GmailAdapter(GoogleAdapter):
    service = 'gmail'
    actions = ('gmail.messages.list', 'gmail.messages.get', 'gmail.drafts.create', 'gmail.messages.send')
    read_actions = actions[:2]
    action_scopes = {
        'gmail.messages.list': (GOOGLE_SCOPE + 'gmail.readonly',),
        'gmail.messages.get': (GOOGLE_SCOPE + 'gmail.readonly',),
        'gmail.drafts.create': (GOOGLE_SCOPE + 'gmail.compose', GOOGLE_SCOPE + 'gmail.readonly'),
        'gmail.messages.send': (GOOGLE_SCOPE + 'gmail.send', GOOGLE_SCOPE + 'gmail.readonly'),
    }
    docs = ('https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send',
            'https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/create',
            'https://developers.google.com/workspace/gmail/api/auth/scopes')
    base = 'https://gmail.googleapis.com/gmail/v1/users/me'

    def connect(self, credentials):
        _, scopes = self._google_grant(credentials)
        profile = self._get(credentials, self.base + '/profile')
        if not isinstance(profile, dict):
            raise ProviderError('INVALID_PROVIDER_RESPONSE')
        email = _text(profile.get('emailAddress'), 'provider_identity', 254)
        return {'account': {'id': email, 'display_name': email}, 'scopes': scopes,
                'health': 'HEALTHY', 'grant_source': 'provider_tokeninfo'}

    def validate(self, action, args):
        if action == 'gmail.messages.list':
            _keys(args, ('limit', 'query'))
            result = {'limit': _limit(args)}
            if 'query' in args:
                result['query'] = _text(args['query'], 'query', 512)
            return result
        if action == 'gmail.messages.get':
            _keys(args, ('message_id',), ('message_id',))
            return {'message_id': _id(args['message_id'], 'message_id')}
        _keys(args, ('recipients', 'subject', 'body'), ('recipients', 'subject', 'body'))
        recipients = args['recipients']
        if (not isinstance(recipients, list) or not 1 <= len(recipients) <= 5
                or any(not isinstance(item, str) for item in recipients)
                or len(set(recipients)) != len(recipients)):
            raise ProviderError('INVALID_RECIPIENTS')
        for recipient in recipients:
            _text(recipient, 'recipient', 254)
            if not re.fullmatch(r'[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?', recipient):
                raise ProviderError('INVALID_RECIPIENT')
        return {'recipients': recipients[:], 'subject': _text(args['subject'], 'subject', 512),
                'body': _text(args['body'], 'body', 65536, empty=True, multiline=True)}

    def _mail(self, args, operation_id):
        message = EmailMessage(policy=policy.SMTP)
        message['To'] = ', '.join(args['recipients'])
        message['Subject'] = args['subject']
        message['Message-ID'] = '<' + hashlib.sha256(operation_id.encode()).hexdigest() + '@steerarco.invalid>'
        message.set_content(args['body'])
        return base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip('=')

    def _verify_mail(self, raw, args, operation_id, *, draft=False):
        """Readback must show exactly the approved message.

        Gmail replaces the client Message-ID when it stores a draft (observed on
        a live Gmail draft, 2026-10-12: every other check matched). A draft is
        already bound to this operation by the draft and message identifiers
        returned for our own authenticated create request (or retained in the
        durable receipt), so the Message-ID is required only for sent mail.
        """
        if not isinstance(raw, str) or len(raw) > 200000:
            raise ProviderError('OUTCOME_NOT_VERIFIED')
        try:
            message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
            recipients = [address for _, address in getaddresses(message.get_all('To', []))]
            expected_id = '<' + hashlib.sha256(operation_id.encode()).hexdigest() + '@steerarco.invalid>'
            body = message.get_content()
            normalized = lambda value: value.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n')
            valid = (sorted(recipients) == sorted(args['recipients']) and message['Subject'] == args['subject']
                     and (draft or message['Message-ID'] == expected_id)
                     and not message.get('Cc') and not message.get('Bcc')
                     and not message.is_multipart() and normalized(body) == normalized(args['body']))
        except Exception:
            valid = False
        if not valid:
            raise ProviderError('OUTCOME_NOT_VERIFIED')

    def _primary_request(self, action, args, operation_id):
        if action == 'gmail.messages.list':
            params = {'maxResults': args['limit']}
            if 'query' in args:
                params['q'] = args['query']
            return 'GET', self.base + '/messages?' + urllib.parse.urlencode(params), None, {}
        if action == 'gmail.messages.get':
            return 'GET', self.base + '/messages/' + args['message_id'] + '?format=metadata', None, {}
        draft = action == 'gmail.drafts.create'
        raw = self._mail(args, operation_id)
        return ('POST', self.base + ('/drafts' if draft else '/messages/send'),
                {'message': {'raw': raw}} if draft else {'raw': raw}, {})

    def _execute(self, action, args, credentials, operation_id):
        if action == 'gmail.messages.list':
            params = {'maxResults': args['limit']}
            if 'query' in args:
                params['q'] = args['query']
            data = self._get(credentials, self.base + '/messages?' + urllib.parse.urlencode(params))
            messages = data.get('messages', [])
            if not isinstance(messages, list) or len(messages) > int(args['limit']):
                raise ProviderError('INVALID_PROVIDER_RESPONSE')
            values = [{'id': _id(v.get('id'), 'provider_id')} for v in messages]
            return Outcome('VERIFIED', evidence=self._evidence(action, args, operation_id,
                           data={'messages': values}, content_trust='untrusted'))
        if action == 'gmail.messages.get':
            identifier = args['message_id']
            data = self._get(credentials, self.base + '/messages/' + identifier + '?format=metadata')
            if data.get('id') != identifier:
                raise ProviderError('OUTCOME_NOT_VERIFIED')
            headers = data.get('payload', {}).get('headers', [])
            projected = [{'name': _text(h.get('name'), 'provider_header', 128),
                          'value': _text(h.get('value'), 'provider_header', 2048, empty=True)}
                         for h in headers[:50] if h.get('name', '').lower() in {'from', 'to', 'subject', 'date'}]
            return Outcome('VERIFIED', identifier, self._evidence(action, args, operation_id,
                           data={'id': identifier, 'headers': projected}, content_trust='untrusted'))
        draft = action == 'gmail.drafts.create'
        raw = self._mail(args, operation_id)
        endpoint = '/drafts' if draft else '/messages/send'
        result = _json(self._request(credentials, 'POST', self.base + endpoint,
                                    {'message': {'raw': raw}} if draft else {'raw': raw}))
        identifier = _id(result.get('id'), 'provider_id')
        primary_message_id = result.get('message', {}).get('id') if draft else identifier
        # Any verification failure following acceptance preserves uncertainty,
        # including a 404 during eventually consistent readback.
        try:
            observed = self._get(credentials, self.base + ('/drafts/' if draft else '/messages/') + identifier + '?format=raw')
            message = observed.get('message', {}) if draft else observed
            if observed.get('id') != identifier or (primary_message_id is not None and message.get('id') != primary_message_id):
                raise ProviderError('OUTCOME_NOT_VERIFIED')
            self._verify_mail(message.get('raw'), args, operation_id, draft=draft)
        except ProviderError:
            return Outcome('UNKNOWN', identifier, self._evidence(action, args, operation_id,
                           reason='READBACK_UNAVAILABLE_OR_CHANGED', retry_permitted=False,
                           provider_accepted=True, delivery_verified=False), 'accepted')
        return Outcome('VERIFIED', identifier, self._evidence(action, args, operation_id,
                       content_verified=True, provider_accepted=True, delivery_verified=False,
                       irreversible=not draft), 'draft_saved' if draft else 'accepted')

    def _reconcile(self, action, args, credentials, operation_id, provider_id):
        if provider_id is None:
            return Outcome('UNKNOWN', evidence=self._evidence(action, args, operation_id,
                           reconciliation=True, reason='TRUSTED_PROVIDER_ID_REQUIRED', retry_permitted=False))
        draft = action == 'gmail.drafts.create'
        observed = self._get(credentials, self.base + ('/drafts/' if draft else '/messages/') + provider_id + '?format=raw')
        if observed.get('id') != provider_id:
            raise ProviderError('OUTCOME_NOT_VERIFIED')
        message = observed.get('message', {}) if draft else observed
        self._verify_mail(message.get('raw'), args, operation_id, draft=draft)
        return Outcome('VERIFIED', provider_id, self._evidence(action, args, operation_id,
                       reconciliation=True, content_verified=True, provider_accepted=True,
                       delivery_verified=False, retry_permitted=False), 'draft_saved' if draft else 'accepted')


class CalendarAdapter(GoogleAdapter):
    service = 'google_calendar'
    actions = ('google_calendar.events.list', 'google_calendar.events.get',
               'google_calendar.events.create', 'google_calendar.events.update')
    read_actions = actions[:2]
    action_scopes = {action: (GOOGLE_SCOPE + ('calendar.events.readonly' if action.endswith(('.list', '.get')) else 'calendar.events'),
                             'openid', 'email') for action in actions}
    docs = ('https://developers.google.com/calendar/api/v3/reference/events/insert',
            'https://developers.google.com/calendar/api/v3/reference/events/update',
            'https://developers.google.com/calendar/api/guides/version-resources')
    base = 'https://www.googleapis.com/calendar/v3/calendars/'

    def connect(self, credentials):
        grant, scopes = self._google_grant(credentials)
        data = self._get(credentials, 'https://www.googleapis.com/oauth2/v3/userinfo')
        if not isinstance(data, dict):
            raise ProviderError('INVALID_PROVIDER_RESPONSE')
        identifier = _text(data.get('sub'), 'provider_identity', 128)
        if grant.get('sub') and grant['sub'] != identifier:
            raise ProviderError('PROVIDER_IDENTITY_MISMATCH')
        return {'account': {'id': identifier, 'display_name': _text(data.get('email'), 'provider_identity', 254)},
                'scopes': scopes, 'health': 'HEALTHY', 'grant_source': 'provider_tokeninfo'}

    def validate(self, action, args):
        common = ('calendar_id', 'event_id')
        if action == 'google_calendar.events.list':
            _keys(args, ('calendar_id', 'limit', 'time_min', 'time_max'), ('calendar_id', 'time_min', 'time_max'))
        elif action == 'google_calendar.events.get':
            _keys(args, common, common)
        else:
            write = ('calendar_id', 'title', 'description', 'start', 'end')
            extra = ('event_id', 'expected_etag') if action.endswith('update') else ()
            _keys(args, write + extra, write + extra)
        result = dict(args)
        calendar = _text(args['calendar_id'], 'calendar_id', 254)
        if any(c in calendar for c in ('/', '?', '#')) or calendar in ('.', '..'):
            raise ProviderError('INVALID_CALENDAR_ID')
        if 'event_id' in args:
            _id(args['event_id'], 'event_id')
        if action.endswith('list'):
            result['limit'] = _limit(args)
            self._window(args['time_min'], args['time_max'])
        if action not in self.read_actions:
            _text(args['title'], 'title', 512)
            _text(args['description'], 'description', 16384, empty=True, multiline=True)
            self._window(args['start'], args['end'])
        if 'expected_etag' in args:
            _text(args['expected_etag'], 'expected_etag', 256)
        return result

    def _window(self, start, end):
        try:
            begin = datetime.fromisoformat(_text(start, 'start', 64).replace('Z', '+00:00'))
            finish = datetime.fromisoformat(_text(end, 'end', 64).replace('Z', '+00:00'))
            if not begin.tzinfo or not finish.tzinfo or not 0 < (finish - begin).total_seconds() <= 366 * 86400:
                raise ValueError()
        except ValueError:
            raise ProviderError('INVALID_TIME_WINDOW') from None

    def _event(self, args):
        return {'summary': args['title'], 'description': args['description'],
                'start': {'dateTime': args['start']}, 'end': {'dateTime': args['end']}}

    def _matches(self, data, args):
        expected = self._event(args)
        if data.get('attendees') or data.get('conferenceData') or data.get('recurrence'):
            return False
        if any(data.get(key) != expected[key] for key in ('summary', 'description')):
            return False
        try:
            for key in ('start', 'end'):
                received = data.get(key, {})
                if 'date' in received:
                    return False
                actual = datetime.fromisoformat(received['dateTime'].replace('Z', '+00:00'))
                planned = datetime.fromisoformat(expected[key]['dateTime'].replace('Z', '+00:00'))
                if not actual.tzinfo or actual != planned:
                    return False
        except (ValueError, TypeError, KeyError, AttributeError):
            return False
        return True

    def _projection(self, data):
        return {key: data[key] for key in ('id', 'etag', 'summary', 'description', 'start', 'end', 'updated') if key in data}

    def _primary_request(self, action, args, operation_id):
        base = self.base + urllib.parse.quote(args['calendar_id'], safe='') + '/events'
        if action.endswith('list'):
            params = {'maxResults': args['limit'], 'timeMin': args['time_min'], 'timeMax': args['time_max'],
                      'singleEvents': 'true', 'orderBy': 'startTime'}
            return 'GET', base + '?' + urllib.parse.urlencode(params), None, {}
        if action.endswith('get'):
            return 'GET', base + '/' + args['event_id'], None, {}
        payload = self._event(args)
        if action.endswith('update'):
            return 'PATCH', base + '/' + args['event_id'] + '?sendUpdates=none', payload, {'If-Match': args['expected_etag']}
        payload['id'] = hashlib.sha256(('calendar:' + operation_id).encode()).hexdigest()
        return 'POST', base + '?sendUpdates=none', payload, {}

    def _execute(self, action, args, credentials, operation_id):
        base = self.base + urllib.parse.quote(args['calendar_id'], safe='') + '/events'
        if action.endswith('list'):
            params = {'maxResults': args['limit'], 'timeMin': args['time_min'], 'timeMax': args['time_max'],
                      'singleEvents': 'true', 'orderBy': 'startTime'}
            data = self._get(credentials, base + '?' + urllib.parse.urlencode(params))
            items = data.get('items', [])
            if not isinstance(items, list) or len(items) > int(args['limit']):
                raise ProviderError('INVALID_PROVIDER_RESPONSE')
            return Outcome('VERIFIED', evidence=self._evidence(action, args, operation_id,
                           data={'events': [self._projection(item) for item in items]}, content_trust='untrusted'))
        if action.endswith('get'):
            data = self._get(credentials, base + '/' + args['event_id'])
            if data.get('id') != args['event_id']:
                raise ProviderError('OUTCOME_NOT_VERIFIED')
            return Outcome('VERIFIED', args['event_id'], self._evidence(action, args, operation_id,
                           data=self._projection(data), content_trust='untrusted'))
        payload = self._event(args)
        identifier = args.get('event_id', hashlib.sha256(('calendar:' + operation_id).encode()).hexdigest())
        if action.endswith('update'):
            existing = self._get(credentials, base + '/' + identifier)
            if existing.get('id') != identifier or existing.get('etag') != args['expected_etag']:
                return Outcome('NO_EFFECT', identifier, self._evidence(action, args, operation_id, reason='STALE_RESOURCE'))
            # Avoid silently replacing invitational or recurrent resources.
            if existing.get('attendees') or existing.get('conferenceData') or existing.get('recurrence'):
                return Outcome('NO_EFFECT', identifier, self._evidence(action, args, operation_id, reason='UNSUPPORTED_EXISTING_EVENT'))
            method, endpoint, headers = 'PATCH', base + '/' + identifier, {'If-Match': args['expected_etag']}
        else:
            payload['id'] = identifier
            method, endpoint, headers = 'POST', base, {}
        # Explicitly suppress provider notifications. Attendee fields are rejected.
        result = _json(self._request(credentials, method, endpoint + '?sendUpdates=none', payload, headers))
        if result.get('id') != identifier:
            return Outcome('UNKNOWN', evidence=self._evidence(action, args, operation_id,
                           reason='OUTCOME_NOT_VERIFIED', retry_permitted=False))
        try:
            observed = self._get(credentials, base + '/' + identifier)
            verified = observed.get('id') == identifier and self._matches(observed, args)
        except ProviderError:
            verified = False
        return Outcome('VERIFIED' if verified else 'UNKNOWN', identifier,
                       self._evidence(action, args, operation_id, content_verified=verified,
                                      invitations_sent=False, retry_permitted=False), 'event_saved')

    def _reconcile(self, action, args, credentials, operation_id, provider_id):
        expected_id = args.get('event_id', hashlib.sha256(('calendar:' + operation_id).encode()).hexdigest())
        if provider_id is not None and provider_id != expected_id:
            raise ProviderError('OUTCOME_NOT_VERIFIED')
        endpoint = self.base + urllib.parse.quote(args['calendar_id'], safe='') + '/events/' + expected_id
        observed = self._get(credentials, endpoint)
        if observed.get('id') != expected_id or not self._matches(observed, args):
            raise ProviderError('OUTCOME_NOT_VERIFIED')
        return Outcome('VERIFIED', expected_id, self._evidence(action, args, operation_id,
                       reconciliation=True, content_verified=True, invitations_sent=False,
                       retry_permitted=False), 'event_saved')


class GitHubAdapter(ServiceAdapter):
    service = 'github'
    actions = ('github.repositories.get', 'github.issues.list', 'github.issues.get',
               'github.issues.create', 'github.issues.update')
    read_actions = actions[:3]
    action_scopes = {action: ('repo_or_public_repo; fine-grained Issues read/write',) for action in actions}
    docs = ('https://docs.github.com/en/rest/issues/issues?apiVersion=2022-11-28',
            'https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api',
            'https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens')
    base = 'https://api.github.com'

    def _request(self, *args, headers=None, **kwargs):
        # Base also accepts headers positionally; normalize to avoid ambiguity.
        args = list(args)
        if len(args) >= 5:
            headers = args.pop(4)
        return super()._request(*args, headers={'X-GitHub-Api-Version': '2022-11-28',
                                'User-Agent': 'SteerArco-service-adapter/1', **(headers or {})}, **kwargs)

    def connect(self, credentials):
        response = self._request(credentials, 'GET', self.base + '/user')
        data = _json(response)
        if not isinstance(data, dict):
            raise ProviderError('INVALID_PROVIDER_RESPONSE')
        identifier = data.get('id')
        if type(identifier) is not int or identifier <= 0:
            raise ProviderError('INVALID_PROVIDER_IDENTITY')
        scopes = {key.lower(): value for key, value in response.headers.items()}.get('x-oauth-scopes')
        if scopes is not None:
            _text(scopes, 'provider_scopes', 32768, empty=True)
        return {'account': {'id': str(identifier), 'display_name': _text(data.get('login'), 'provider_identity', 128)},
                'scopes': sorted(s.strip() for s in scopes.split(',') if s.strip()) if scopes is not None else [],
                'health': 'HEALTHY', 'grant_source': 'provider_headers' if scopes is not None else 'unavailable',
                'permission_qualification': 'DESIGNATED_REPOSITORY_TEST_REQUIRED'}

    def validate(self, action, args):
        if action == 'github.repositories.get':
            _keys(args, ('repository',), ('repository',))
        elif action == 'github.issues.list':
            _keys(args, ('repository', 'limit'), ('repository',))
        elif action == 'github.issues.get':
            _keys(args, ('repository', 'issue_number'), ('repository', 'issue_number'))
        else:
            required = ('repository', 'title', 'body') + (('issue_number', 'expected_updated_at') if action.endswith('update') else ())
            _keys(args, required, required)
        repository = _text(args['repository'], 'repository', 201)
        parts = repository.split('/')
        if len(parts) != 2 or any(not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', part) or part in ('.', '..') for part in parts):
            raise ProviderError('INVALID_REPOSITORY')
        result = dict(args)
        if 'issue_number' in args:
            number = args['issue_number']
            if not isinstance(number, str) or not re.fullmatch(r'[1-9][0-9]{0,8}', number):
                raise ProviderError('INVALID_ISSUE_NUMBER')
        if action.endswith('list'):
            result['limit'] = _limit(args)
        if action not in self.read_actions:
            _text(args['title'], 'title', 256)
            _text(args['body'], 'body', 32768, empty=True, multiline=True)
        if 'expected_updated_at' in args:
            value = _text(args['expected_updated_at'], 'expected_updated_at', 32)
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', value):
                raise ProviderError('INVALID_EXPECTED_UPDATED_AT')
        return result

    def _projection(self, data):
        if not isinstance(data, dict) or 'pull_request' in data:
            raise ProviderError('UNSUPPORTED_PROVIDER_RESOURCE')
        return {key: data[key] for key in ('number', 'title', 'body', 'state', 'updated_at') if key in data}

    def _primary_request(self, action, args, operation_id):
        headers = {'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'SteerArco-service-adapter/1'}
        base = self.base + '/repos/' + args['repository']
        if action == 'github.repositories.get':
            return 'GET', base, None, headers
        base += '/issues'
        if action.endswith('list'):
            return 'GET', base + '?' + urllib.parse.urlencode({'per_page': args['limit'], 'state': 'all'}), None, headers
        if action.endswith('get'):
            return 'GET', base + '/' + args['issue_number'], None, headers
        payload = {'title': args['title'], 'body': args['body']}
        if action.endswith('update'):
            return 'PATCH', base + '/' + args['issue_number'], payload, headers
        return 'POST', base, payload, headers

    def _execute(self, action, args, credentials, operation_id):
        base = self.base + '/repos/' + args['repository']
        if action == 'github.repositories.get':
            data = self._get(credentials, base)
            if data.get('full_name', '').lower() != args['repository'].lower():
                raise ProviderError('OUTCOME_NOT_VERIFIED')
            projection = {key: data[key] for key in ('id', 'full_name', 'private', 'archived') if key in data}
            return Outcome('VERIFIED', str(data.get('id')), self._evidence(action, args, operation_id,
                           data=projection, content_trust='untrusted'))
        base += '/issues'
        if action.endswith('list'):
            data = self._get(credentials, base + '?' + urllib.parse.urlencode({'per_page': args['limit'], 'state': 'all'}))
            if not isinstance(data, list) or len(data) > int(args['limit']):
                raise ProviderError('INVALID_PROVIDER_RESPONSE')
            items = [self._projection(item) for item in data if 'pull_request' not in item]
            return Outcome('VERIFIED', evidence=self._evidence(action, args, operation_id,
                           data={'issues': items}, content_trust='untrusted'))
        if action.endswith('get'):
            data = self._get(credentials, base + '/' + args['issue_number'])
            if data.get('number') != int(args['issue_number']):
                raise ProviderError('OUTCOME_NOT_VERIFIED')
            return Outcome('VERIFIED', args['issue_number'], self._evidence(action, args, operation_id,
                           data=self._projection(data), content_trust='untrusted'))
        payload = {'title': args['title'], 'body': args['body']}
        if action.endswith('update'):
            endpoint = base + '/' + args['issue_number']
            response = self._request(credentials, 'GET', endpoint)
            existing = _json(response)
            self._projection(existing)
            if existing.get('number') != int(args['issue_number']) or existing.get('updated_at') != args['expected_updated_at']:
                return Outcome('NO_EFFECT', args['issue_number'], self._evidence(action, args, operation_id,
                               reason='STALE_RESOURCE', atomic_condition=False))
            result = _json(self._request(credentials, 'PATCH', endpoint, payload))
        else:
            result = _json(self._request(credentials, 'POST', base, payload))
        number = result.get('number')
        if type(number) is not int or not 1 <= number <= 999999999 or 'pull_request' in result:
            return Outcome('UNKNOWN', evidence=self._evidence(action, args, operation_id,
                           reason='OUTCOME_NOT_VERIFIED', retry_permitted=False))
        if action.endswith('update') and str(number) != args['issue_number']:
            return Outcome('UNKNOWN', evidence=self._evidence(action, args, operation_id,
                           reason='OUTCOME_NOT_VERIFIED', retry_permitted=False))
        try:
            observed = self._get(credentials, base + '/' + str(number))
            self._projection(observed)
            verified = observed.get('number') == number and all(observed.get(k) == v for k, v in payload.items())
        except ProviderError:
            verified = False
        return Outcome('VERIFIED' if verified else 'UNKNOWN', str(number),
                       self._evidence(action, args, operation_id, content_verified=verified,
                                      atomic_condition=False, conditional_restoration_supported=False,
                                      retry_permitted=False), 'issue_saved')

    def _reconcile(self, action, args, credentials, operation_id, provider_id):
        if provider_id is None:
            return Outcome('UNKNOWN', evidence=self._evidence(action, args, operation_id,
                           reconciliation=True, reason='TRUSTED_PROVIDER_ID_REQUIRED', retry_permitted=False))
        if not re.fullmatch(r'[1-9][0-9]{0,8}', provider_id):
            raise ProviderError('INVALID_PROVIDER_ID')
        if action.endswith('update') and provider_id != args['issue_number']:
            raise ProviderError('OUTCOME_NOT_VERIFIED')
        endpoint = self.base + '/repos/' + args['repository'] + '/issues/' + provider_id
        observed = self._get(credentials, endpoint)
        self._projection(observed)
        if (observed.get('number') != int(provider_id)
                or any(observed.get(key) != args[key] for key in ('title', 'body'))):
            raise ProviderError('OUTCOME_NOT_VERIFIED')
        return Outcome('VERIFIED', provider_id, self._evidence(action, args, operation_id,
                       reconciliation=True, content_verified=True, atomic_condition=False,
                       conditional_restoration_supported=False, retry_permitted=False), 'issue_saved')


ADAPTERS = {'gmail': GmailAdapter, 'google_calendar': CalendarAdapter, 'github': GitHubAdapter}


def adapter_for(service: str, transport: Callable | None = None) -> ServiceAdapter:
    try:
        adapter = ADAPTERS[service]
    except (KeyError, TypeError):
        raise ProviderError('UNSUPPORTED_SERVICE') from None
    return adapter(transport)
