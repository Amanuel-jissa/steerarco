"""Independent adversarial browser-flow checks; no live Google calls or DB writes."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from steerarco.api import Application, Handler
from steerarco.authentication import OIDCAuthentication
from steerarco.contracts import ContractError
from steerarco.database import Database
from steerarco.google_oauth import (
    FLOW_COOKIE, GOOGLE_ISSUER, GOOGLE_JWKS, GOOGLE_TOKEN, GoogleConfig, GoogleOAuth,
)


@pytest.fixture
def browser_flow():
    identity = {'tenant_id': str(uuid4()), 'principal_id': str(uuid4()), 'kind': 'HUMAN',
                'name': 'Protocol operator', 'csrf': 'FAKE-NONLIVE-CSRF',
                'expires': time.time() + 3600, '_issuer': GOOGLE_ISSUER, '_subject': 'test-subject'}

    def current(record):
        if record['expires'] <= time.time():
            raise ContractError('UNAUTHENTICATED')
        return record

    authentication = SimpleNamespace(issuer=GOOGLE_ISSUER, audience='protocol-client',
        jwks_url=GOOGLE_JWKS, current=current)
    app = Application(Database('unused'), None, '', 'protocol-challenge',
                      mode='live-tenant', authentication=authentication)
    # Protocol-only fixture. Real login/role preflight has separate SQL tests.
    app.db.require_authority = lambda identity: None
    app.sessions['original-browser-session'] = identity
    calls, mutations = [], []

    class Connections:
        def _live(self, actor):
            if actor['kind'] != 'HUMAN':
                raise ContractError('POLICY_DENIED')
            return {'role': 'owner'}

        def mutate(self, actor, path, key, payload):
            self._live(actor)
            mutations.append((actor, path, key, payload))
            return {}

    app._services = Connections()
    token = {'access_token': 'FAKE-NONLIVE-ACCESS', 'refresh_token': 'FAKE-NONLIVE-REFRESH',
             'token_type': 'Bearer', 'expires_in': 3600}

    def exchange(url, data):
        calls.append((url, data))
        return dict(token)

    oauth = GoogleOAuth(app, GoogleConfig('protocol-client', 'FAKE-NONLIVE-CLIENT-SECRET',
                                        'https://operator.example.invalid'), transport=exchange)
    app._google = oauth
    payload = {'service': 'gmail', 'restrictions': {'actions': ['gmail.messages.list'],
               'resources': {}}, 'designated_test': True}

    def start():
        result, cookie = oauth.connection_start(identity, 'protocol-command', payload,
                                                oauth.config.public_url)
        state = parse_qs(urlsplit(result['authorization_url']).query)['state'][0]
        return urlencode({'state': state, 'code': 'FAKE-NONLIVE-CODE'}), cookie.split(';', 1)[0]

    return SimpleNamespace(app=app, identity=identity, oauth=oauth, calls=calls,
                           mutations=mutations, payload=payload, token=token, start=start)


def test_real_google_token_json_accepts_numeric_expiry_without_network(monkeypatch):
    """Google sends expires_in as a JSON number, unlike injected dict transports."""
    observed = {}
    value = {'access_token': 'FAKE-NONLIVE-ACCESS', 'token_type': 'Bearer', 'expires_in': 3599}

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, bound):
            observed['response_bound'] = bound
            return json.dumps(value).encode()

    class Opener:
        def open(self, request, timeout):
            observed.update(url=request.full_url, method=request.get_method(), timeout=timeout,
                            form=parse_qs(request.data.decode()))
            return Response()

    monkeypatch.setattr('steerarco.google_oauth.build_opener', lambda *_args: Opener())
    config = GoogleConfig('protocol-client', 'FAKE-NONLIVE-CLIENT-SECRET',
                          'https://operator.example.invalid')
    assert config.exchange('FAKE-NONLIVE-CODE', 'FAKE-NONLIVE-VERIFIER') == value
    assert observed['url'] == GOOGLE_TOKEN and observed['method'] == 'POST'
    assert observed['form']['grant_type'] == ['authorization_code']
    assert observed['form']['redirect_uri'] == [config.redirect_uri]
    assert observed['response_bound'] <= 65537 and observed['timeout'] <= 10


def test_concurrent_callback_exchange_and_mutation_are_single_use(browser_flow):
    flow = browser_flow
    query, cookie = flow.start()
    barrier = threading.Barrier(4)

    def callback():
        barrier.wait(timeout=5)
        try:
            return flow.oauth.callback(query, cookie)[0]
        except ContractError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=4) as executor:
        outcomes = list(executor.map(lambda _: callback(), range(4)))
    assert outcomes.count('/?google=connected') == 1
    assert outcomes.count('GOOGLE_FLOW_INVALID') == 3
    assert len(flow.calls) == len(flow.mutations) == 1


def test_uncertain_exchange_burns_flow_without_retry_or_secret_diagnostic(browser_flow):
    flow = browser_flow
    query, cookie = flow.start()

    def uncertain(url, data):
        flow.calls.append((url, data))
        raise RuntimeError('FAKE-RAW-PROVIDER-RESPONSE-WITH-SECRET')

    flow.oauth.transport = uncertain
    with pytest.raises(ContractError) as error:
        flow.oauth.callback(query, cookie)
    assert str(error.value) == 'GOOGLE_EXCHANGE_FAILED'
    with pytest.raises(ContractError, match='GOOGLE_FLOW_INVALID'):
        flow.oauth.callback(query, cookie)
    assert len(flow.calls) == 1 and flow.mutations == []


@pytest.mark.parametrize('invalidate', ['remove', 'replace', 'expire'])
def test_originating_session_invalidation_blocks_exchange(browser_flow, invalidate):
    flow = browser_flow
    query, cookie = flow.start()
    with flow.app.session_lock:
        if invalidate == 'remove':
            flow.app.sessions.clear()
        elif invalidate == 'replace':
            flow.app.sessions['original-browser-session'] = {
                **flow.identity, 'principal_id': str(uuid4()), 'csrf': 'different-session'}
        else:
            flow.app.sessions['original-browser-session']['expires'] = 0
    with pytest.raises(ContractError, match='UNAUTHENTICATED|OPERATOR_SESSION_REQUIRED'):
        flow.oauth.callback(query, cookie)
    assert flow.calls == [] and flow.mutations == []


def test_originating_session_removed_during_exchange_blocks_persistence(browser_flow):
    flow = browser_flow
    query, cookie = flow.start()

    def exchange_then_logout(url, data):
        flow.calls.append((url, data))
        with flow.app.session_lock:
            flow.app.sessions.clear()
        return dict(flow.token)

    flow.oauth.transport = exchange_then_logout
    with pytest.raises(ContractError, match='UNAUTHENTICATED|OPERATOR_SESSION_REQUIRED'):
        flow.oauth.callback(query, cookie)
    assert len(flow.calls) == 1 and flow.mutations == []


@pytest.mark.parametrize('bad_cookie', ['', 'wrong', 'duplicate'])
def test_bad_browser_binding_cannot_exchange_or_consume_legitimate_flow(browser_flow, bad_cookie):
    flow = browser_flow
    query, cookie = flow.start()
    corrupted = {'': '', 'wrong': FLOW_COOKIE + '=' + 'A' * 43,
                 'duplicate': cookie + '; ' + cookie}[bad_cookie]
    with pytest.raises(ContractError, match='GOOGLE_FLOW_INVALID'):
        flow.oauth.callback(query, corrupted)
    assert flow.calls == [] and flow.mutations == []
    assert flow.oauth.callback(query, cookie) == ('/?google=connected', None)
    assert len(flow.calls) == len(flow.mutations) == 1


@pytest.mark.parametrize('suffix', ['&code=SECOND-CODE', '&state=' + 'A' * 43,
                                    '&iss=https%3A%2F%2Fattacker.invalid'])
def test_ambiguous_or_wrong_issuer_callback_cannot_exchange(browser_flow, suffix):
    flow = browser_flow
    query, cookie = flow.start()
    with pytest.raises(ContractError, match='GOOGLE_FLOW_INVALID'):
        flow.oauth.callback(query + suffix, cookie)
    assert flow.calls == [] and flow.mutations == []


@pytest.mark.parametrize('session_cookie', ['steerarco_session=different-session',
    'steerarco_session=original-browser-session; steerarco_session=original-browser-session'])
def test_account_switch_or_ambiguous_current_session_cannot_exchange(browser_flow, session_cookie):
    flow = browser_flow
    query, cookie = flow.start()
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        flow.oauth.callback(query, cookie + '; ' + session_cookie)
    assert flow.calls == [] and flow.mutations == []


def test_consent_cannot_widen_saved_action_or_resource_restrictions(browser_flow):
    flow = browser_flow
    query, cookie = flow.start()
    flow.payload['restrictions']['actions'].append('gmail.messages.send')
    flow.payload['restrictions']['resources']['recipients'] = ['injected@example.invalid']
    flow.oauth.callback(query, cookie)
    saved = flow.mutations[0][3]['restrictions']
    assert saved == {'actions': ['gmail.messages.list'], 'resources': {}}


@pytest.mark.parametrize('action', ['google_calendar.events.list', 'google_calendar.events.create'])
def test_calendar_consent_includes_identity_scopes_required_by_current_adapter(browser_flow, action):
    flow = browser_flow
    flow.payload.update(service='google_calendar', restrictions={
        'actions': [action], 'resources': {'calendars': ['designated-calendar']}})
    result, _ = flow.oauth.connection_start(flow.identity, 'calendar-command', flow.payload,
                                            flow.oauth.config.public_url)
    scopes = set(parse_qs(urlsplit(result['authorization_url']).query)['scope'][0].split())
    assert {'openid', 'email'} <= scopes
    assert 'https://www.googleapis.com/auth/calendar' not in scopes


@pytest.mark.parametrize('exchange_fails', [False, True])
def test_callback_http_response_never_exposes_code_tokens_or_provider_errors(browser_flow, capsys, exchange_fails):
    flow = browser_flow
    query, cookie = flow.start()
    if exchange_fails:
        def failed_exchange(*_args):
            raise RuntimeError('FAKE-RAW-PROVIDER-ERROR-SECRET')
        flow.oauth.transport = failed_exchange
    handler = object.__new__(Handler)
    handler.server = SimpleNamespace(app=flow.app)
    handler.path = '/v1/auth/google/callback?' + query
    handler.headers = {'Cookie': cookie}
    handler.request_version, handler.command = 'HTTP/1.1', 'GET'
    handler.requestline = 'GET ' + handler.path + ' HTTP/1.1'
    handler.wfile = io.BytesIO()
    handler.do_GET()
    response = handler.wfile.getvalue().decode()
    assert 'Cache-Control: no-store' in response
    assert 'Referrer-Policy: no-referrer' in response
    assert 'FAKE-NONLIVE-CODE' not in response
    assert 'FAKE-NONLIVE-ACCESS' not in response
    assert 'FAKE-NONLIVE-REFRESH' not in response
    assert 'FAKE-NONLIVE-CLIENT-SECRET' not in response
    assert 'FAKE-RAW-PROVIDER-ERROR-SECRET' not in response
    if exchange_fails:
        assert 'GOOGLE_EXCHANGE_FAILED' in response
    else:
        assert ' 303 ' in response and 'Location: /?google=connected' in response
    captured = capsys.readouterr()
    assert captured.out == captured.err == ''


@pytest.fixture
def signed_google_token():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()
    encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip('=')
    jwk = {'kid': 'protocol-key', 'kty': 'RSA', 'alg': 'RS256', 'use': 'sig',
           'n': encode(numbers.n.to_bytes(256, 'big')), 'e': encode(numbers.e.to_bytes(3, 'big'))}
    verifier = OIDCAuthentication(None, GOOGLE_ISSUER, 'protocol-client', GOOGLE_JWKS,
                                 fetch=lambda: {'keys': [jwk]}, clock=lambda: 1000)

    def token(changes):
        claims = {'iss': GOOGLE_ISSUER, 'aud': 'protocol-client', 'sub': 'protocol-subject',
                  'exp': 1200, 'iat': 990, 'nonce': 'protocol-browser-nonce', **changes}
        head = encode(json.dumps({'alg': 'RS256', 'kid': 'protocol-key'}).encode())
        body = encode(json.dumps(claims).encode())
        signed = (head + '.' + body).encode()
        return signed.decode() + '.' + encode(key.sign(signed, padding.PKCS1v15(), hashes.SHA256()))

    return verifier, token


@pytest.mark.parametrize('changes', [
    {'nonce': None}, {'nonce': 'different-browser'}, {'nonce': True},
    {'azp': 'different-client'}, {'aud': ['protocol-client', 'different-client']},
])
def test_signed_id_token_is_bound_to_browser_nonce_and_authorized_client(signed_google_token, changes):
    verifier, token = signed_google_token
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        verifier.verify(token(changes), nonce='protocol-browser-nonce')


def test_multiple_audiences_require_matching_azp(signed_google_token):
    verifier, token = signed_google_token
    result = verifier.verify(token({'aud': ['protocol-client', 'different-client'],
                                    'azp': 'protocol-client'}), nonce='protocol-browser-nonce')
    assert result['subject'] == 'protocol-subject'
