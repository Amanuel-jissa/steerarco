"""Browser consent only: fixed Google endpoints, existing identities/connections.

Pending flows are bounded and process-local, just like operator sessions. Restart
cancels them. A matching browser can consume each flow once before any exchange;
timeouts never retry a possibly consumed authorization code. No provider effects
or task authority are issued here. Existing connection commands own persistence.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
import os
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener

from .authentication import NoRedirect
from .contracts import ContractError, strict_loads, uint63
from .services.connections import restrictions, validate_credential, _uuid

GOOGLE_ISSUER = 'https://accounts.google.com'
GOOGLE_JWKS = 'https://www.googleapis.com/oauth2/v3/certs'
GOOGLE_AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token'
CALLBACK = '/v1/auth/google/callback'
FLOW_COOKIE = 'steerarco_google_flow'
PREFIX = 'https://www.googleapis.com/auth/'


@dataclass(frozen=True)
class GoogleConfig:
    client_id: str
    client_secret: str = field(repr=False)
    public_url: str

    def __post_init__(self):
        parsed = urlsplit(self.public_url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path or parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1')):
            raise ValueError('GOOGLE_PUBLIC_ORIGIN_REQUIRED')
        if (not re.fullmatch(r'[A-Za-z0-9._-]{1,512}', self.client_id or '')
                or not isinstance(self.client_secret, str) or not 1 <= len(self.client_secret) <= 8192
                or any(c in self.client_secret for c in '\r\n\x00')):
            raise ValueError('GOOGLE_CLIENT_CONFIGURATION_REQUIRED')

    @classmethod
    def from_environment(cls):
        values = [os.environ.get(key, '') for key in
                  ('STEERARCO_GOOGLE_CLIENT_ID', 'STEERARCO_GOOGLE_CLIENT_SECRET', 'STEERARCO_PUBLIC_URL')]
        if not any(values[:2]):
            return None
        return cls(*values)

    @property
    def secure_cookies(self):
        # GoogleConfig accepts HTTP only for explicit loopback origins.
        # Some Safari versions reject Secure cookies over the local HTTP URL.
        return urlsplit(self.public_url).scheme == "https"

    @property
    def redirect_uri(self):
        return self.public_url + CALLBACK

    def authorization(self, state, verifier, nonce, scopes, *, offline=False):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode().rstrip('=')
        params = {'client_id': self.client_id, 'redirect_uri': self.redirect_uri,
                  'response_type': 'code', 'state': state, 'scope': ' '.join(scopes),
                  'code_challenge': challenge, 'code_challenge_method': 'S256',
                  'include_granted_scopes': 'false', 'prompt': 'consent' if offline else 'select_account'}
        if nonce:
            params['nonce'] = nonce
        if offline:
            params['access_type'] = 'offline'
        return GOOGLE_AUTH + '?' + urlencode(params)

    def exchange(self, code, verifier, *, transport=None):
        data = {'code': code, 'client_id': self.client_id, 'client_secret': self.client_secret,
                'redirect_uri': self.redirect_uri, 'grant_type': 'authorization_code', 'code_verifier': verifier}
        try:
            if transport:
                value = transport(GOOGLE_TOKEN, data)
            else:
                request = Request(GOOGLE_TOKEN, data=urlencode(data).encode(),
                                  headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
                with build_opener(NoRedirect()).open(request, timeout=10) as response:
                    if response.status != 200:
                        raise ContractError('GOOGLE_EXCHANGE_FAILED')
                    raw = response.read(65537)
                if len(raw) > 65536:
                    raise ContractError('GOOGLE_EXCHANGE_FAILED')
                value = strict_loads(raw, allow_numbers=True)
            if not isinstance(value, dict) or 'error' in value:
                raise ContractError('GOOGLE_EXCHANGE_FAILED')
            return value
        except Exception:
            # Provider bodies/errors may contain credentials. No raw exception is
            # returned or logged, and the consumed flow is never put back.
            raise ContractError('GOOGLE_EXCHANGE_FAILED') from None


def scopes_for(service, limits):
    limits = restrictions(service, limits)
    actions = limits['actions']
    if service == 'gmail':
        result = [PREFIX + 'gmail.readonly']  # Trusted outcome readback also needs reads.
        if 'gmail.drafts.create' in actions:
            result.append(PREFIX + 'gmail.compose')
        elif 'gmail.messages.send' in actions:
            result.append(PREFIX + 'gmail.send')
        return result
    if service == 'google_calendar':
        write = any(action.endswith(('.create', '.update')) for action in actions)
        return ['openid', 'email', PREFIX + ('calendar.events' if write else 'calendar.events.readonly')]
    raise ContractError('UNSUPPORTED_SERVICE')


class GoogleOAuth:
    def __init__(self, app, config, *, transport=None, clock=time.time):
        self.app, self.config, self.transport, self.clock = app, config, transport, clock
        self.flows = {}
        self.lock = threading.Lock()

    def options(self):
        auth = self.app.authentication
        login = self.enabled() and (getattr(auth, 'issuer', None), getattr(auth, 'audience', None),
                                   getattr(auth, 'jwks_url', None)) == (GOOGLE_ISSUER, self.config.client_id, GOOGLE_JWKS)
        return {'google': bool(login), 'mode': self.app.mode}

    def enabled(self):
        return bool(self.config and self.app.mode == 'live-tenant')

    def _configured(self):
        if self.app.mode != 'live-tenant' or self.config is None:
            raise ContractError('GOOGLE_NOT_CONFIGURED')

    def _origin(self, origin):
        self._configured()
        if origin != self.config.public_url:
            raise ContractError('CSRF_REQUIRED')

    def _save(self, flow, scopes, *, offline=False):
        state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        flow = {**deepcopy(flow), 'browser': hashlib.sha256(browser.encode()).hexdigest(),
                'verifier': verifier, 'nonce': nonce, 'expires': self.clock() + 600}
        with self.lock:
            now = self.clock()
            self.flows = {key: value for key, value in self.flows.items() if value['expires'] > now}
            if len(self.flows) >= 1024:
                raise ContractError('GOOGLE_FLOW_LIMIT')
            self.flows[hashlib.sha256(state.encode()).hexdigest()] = flow
        url = self.config.authorization(state, verifier, nonce if flow['purpose'] == 'login' else None, scopes, offline=offline)
        secure = '; Secure' if self.config.secure_cookies else ''
        cookie = f'{FLOW_COOKIE}={browser}; HttpOnly; SameSite=Lax; Path={CALLBACK}; Max-Age=600{secure}'
        return {'authorization_url': url}, cookie

    def login_start(self, payload, origin):
        self._origin(origin)
        if payload != {}:
            raise ContractError('INVALID_SCHEMA')
        auth = self.app.authentication
        if auth.issuer != GOOGLE_ISSUER or auth.audience != self.config.client_id or auth.jwks_url != GOOGLE_JWKS:
            raise ContractError('GOOGLE_OPERATOR_CONFIGURATION_MISMATCH')
        return self._save({'purpose': 'login'}, ['openid', 'email'])

    def connection_start(self, identity, key, payload, origin):
        self._origin(origin)
        self.app.db.require_authority(identity)
        self.app.authentication.current(identity)
        manager = self.app.services._live(identity)
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,128}', key):
            raise ContractError('INVALID_COMMAND_KEY')
        required = {'service', 'restrictions', 'designated_test'}
        optional = {'connection_id', 'expected_revision'}
        if not isinstance(payload, dict) or required - set(payload) or set(payload) - required - optional:
            raise ContractError('INVALID_SCHEMA')
        if payload['designated_test'] is not True:
            raise ContractError('DESIGNATED_TEST_REQUIRED')
        scopes = scopes_for(payload['service'], payload['restrictions'])
        if ('connection_id' in payload) != ('expected_revision' in payload):
            raise ContractError('INVALID_SCHEMA')
        if 'connection_id' in payload:
            current = self.app.services._read(identity, 'get', _uuid(payload['connection_id']))
            uint63(payload['expected_revision'])
            if current['service'] != payload['service']:
                raise ContractError('UNSUPPORTED_SERVICE')
            if current['revision'] != payload['expected_revision']:
                raise ContractError('VERSION_CHANGED')
            if current['owner_id'] != identity['principal_id'] and manager['role'] != 'admin':
                raise ContractError('POLICY_DENIED')
        if 'csrf' not in identity:
            raise ContractError('OPERATOR_SESSION_REQUIRED')
        with self.app.session_lock:
            session = next((key for key, record in self.app.sessions.items()
                            if all(record.get(field) == identity.get(field) for field in
                                   ('tenant_id', 'principal_id', 'csrf', '_issuer', '_subject', 'expires'))), None)
        if session is None:
            raise ContractError('OPERATOR_SESSION_REQUIRED')
        return self._save({'purpose': 'connection', 'session': session, 'identity': identity,
                           'key': key, 'payload': payload}, scopes, offline=True)

    def _connection_identity(self, flow, cookie_header):
        cookies = SimpleCookie()
        try:
            if sum(part.strip().split('=', 1)[0] == 'steerarco_session' for part in cookie_header.split(';')) > 1:
                raise CookieError()
            cookies.load(cookie_header)
            current = cookies.get('steerarco_session')
            if current and not hmac.compare_digest(current.value, flow['session']):
                raise CookieError()
        except CookieError:
            raise ContractError('UNAUTHENTICATED') from None
        identity = self.app.authenticate({'Cookie': 'steerarco_session=' + flow['session']})
        if any(identity.get(key) != flow['identity'].get(key) for key in
               ('tenant_id', 'principal_id', 'kind', 'csrf', '_issuer', '_subject', 'expires')):
            raise ContractError('UNAUTHENTICATED')
        self.app.services._live(identity)
        return identity

    def _consume(self, query, cookie_header):
        self._configured()
        if len(query) > 16384 or not isinstance(cookie_header, str) or len(cookie_header) > 8192:
            raise ContractError('GOOGLE_FLOW_INVALID')
        try:
            params = parse_qs(query, keep_blank_values=True, max_num_fields=20)
            if any(len(values) != 1 for values in params.values()):
                raise ValueError()
            state = params.get('state', [''])[0]
            code = params.get('code', [''])[0]
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}', state):
                raise ValueError()
            # Reject ambiguous duplicate cookies before SimpleCookie normalizes.
            if sum(part.strip().split('=', 1)[0] == FLOW_COOKIE for part in cookie_header.split(';')) != 1:
                raise ValueError()
            cookies = SimpleCookie(); cookies.load(cookie_header)
            browser = cookies[FLOW_COOKIE].value
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}', browser):
                raise ValueError()
        except (ValueError, KeyError, CookieError):
            raise ContractError('GOOGLE_FLOW_INVALID') from None
        key = hashlib.sha256(state.encode()).hexdigest()
        with self.lock:
            flow = self.flows.get(key)
            if (not flow or flow['expires'] <= self.clock() or not hmac.compare_digest(
                    flow['browser'], hashlib.sha256(browser.encode()).hexdigest())):
                raise ContractError('GOOGLE_FLOW_INVALID')
            del self.flows[key]  # Atomic single use BEFORE any provider I/O.
        if 'error' in params:
            raise ContractError('GOOGLE_CONSENT_DENIED')
        if not isinstance(code, str) or not 1 <= len(code) <= 8192 or any(c in code for c in '\r\n\x00'):
            raise ContractError('GOOGLE_FLOW_INVALID')
        if 'iss' in params and params['iss'][0] != GOOGLE_ISSUER:
            raise ContractError('GOOGLE_FLOW_INVALID')
        return flow, code

    def callback(self, query, cookie_header):
        flow, code = self._consume(query, cookie_header)
        if flow['purpose'] == 'connection':
            identity = self._connection_identity(flow, cookie_header)
        token = self.config.exchange(code, flow['verifier'], transport=self.transport)
        if flow['purpose'] == 'login':
            self.app.authentication.verify(token.get('id_token'), nonce=flow['nonce'])
            _, session = self.app.oidc_login({'token': token.get('id_token')})
            return '/?google=login', session
        if token.get('token_type', '').lower() != 'bearer':
            raise ContractError('GOOGLE_EXCHANGE_FAILED')
        credential = {'access_token': token.get('access_token'), 'client_id': self.config.client_id,
                      'client_secret': self.config.client_secret}
        if token.get('refresh_token'):
            credential['refresh_token'] = token['refresh_token']
        validate_credential(credential)
        payload = flow['payload']
        path = '/connections'
        request = {key: payload[key] for key in ('service', 'restrictions', 'designated_test')}
        if 'connection_id' in payload:
            path += '/' + payload['connection_id'] + '/reconnect'
            request = {'expected_revision': payload['expected_revision'], 'restrictions': payload['restrictions'],
                       'designated_test': True}
        identity = self._connection_identity(flow, cookie_header)
        self.app.services.mutate(identity, path, flow['key'], {**request, 'credential': credential})
        return '/?google=connected', None
