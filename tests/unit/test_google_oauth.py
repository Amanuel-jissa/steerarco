"""Google protocol test transports only; these are not live Google evidence."""
from copy import deepcopy
from http.cookies import SimpleCookie
import io
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from steerarco.api import Application
from steerarco.contracts import ContractError
from steerarco.database import Database
from steerarco.google_oauth import GoogleConfig, GoogleOAuth, GOOGLE_ISSUER, GOOGLE_JWKS, GOOGLE_TOKEN, scopes_for

CONFIG = GoogleConfig('fixture.apps.googleusercontent.com', 'NONLIVE-CLIENT-SECRET', 'http://localhost:18020')
LIMITS = {'actions': ['gmail.drafts.create'], 'resources': {'accounts': ['designated@example.invalid'],
                                                        'recipients': ['designated@example.invalid']}}


class Auth:
    issuer, audience, jwks_url = GOOGLE_ISSUER, CONFIG.client_id, GOOGLE_JWKS

    def verify(self, token, *, nonce=None):
        if token != 'NONLIVE-ID-TOKEN' or nonce != self.expected_nonce:
            raise ContractError('UNAUTHENTICATED')
        return {'issuer': self.issuer, 'subject': 'designated-operator', 'expires': 4102444800}

    def authenticate(self, token):
        if token != 'NONLIVE-ID-TOKEN':
            raise ContractError('UNAUTHENTICATED')
        return {'tenant_id': 'designated-tenant', 'principal_id': 'designated-human', 'kind': 'HUMAN',
                'name': 'Test operator', '_issuer': self.issuer, '_subject': 'designated-operator', 'expires': 4102444800}

    def current(self, identity):
        return identity


class Connections:
    def __init__(self):
        self.commands = []

    def _live(self, identity):
        if identity['kind'] != 'HUMAN':
            raise ContractError('POLICY_DENIED')
        return {'role': 'owner'}

    def mutate(self, identity, path, key, payload):
        self.commands.append((identity, path, key, payload))


@pytest.fixture
def setup(monkeypatch):
    auth = Auth()
    app = Application(Database('unused'), None, None, 'fixture-challenge', mode='live-tenant', authentication=auth)
    # These are OAuth protocol tests with an injected authority boundary;
    # the deployed role is proved against PostgreSQL in test_authority_boundary.
    monkeypatch.setattr(app.db, 'require_authority', lambda identity: None)
    app._services = Connections()
    requests = []
    def exchange(url, data):
        requests.append((url, deepcopy(data)))
        return {'id_token': 'NONLIVE-ID-TOKEN', 'access_token': 'NONLIVE-ACCESS-TOKEN',
                'refresh_token': 'NONLIVE-REFRESH-TOKEN', 'token_type': 'Bearer', 'expires_in': 3600}
    oauth = GoogleOAuth(app, CONFIG, transport=exchange, clock=lambda: 1000)
    app._google = oauth
    _, session = app.oidc_login({'token': 'NONLIVE-ID-TOKEN'})
    identity = app.authenticate({'Cookie': 'steerarco_session=' + session})
    return app, oauth, identity, requests


def callback_inputs(start):
    body, cookie = start
    params = parse_qs(urlsplit(body['authorization_url']).query)
    return params, 'state=' + params['state'][0] + '&code=NONLIVE-CODE', cookie.split(';', 1)[0]


def test_browser_login_uses_existing_authentication_not_email_roles(setup):
    app, oauth, _, calls = setup
    params, query, cookie = callback_inputs(oauth.login_start({}, CONFIG.public_url))
    app.authentication.expected_nonce = params['nonce'][0]
    redirect, session = oauth.callback(query, cookie)
    assert redirect == '/?google=login'
    assert app.authenticate({'Cookie': 'steerarco_session=' + session})['principal_id'] == 'designated-human'
    assert len(calls) == 1 and calls[0][0] == GOOGLE_TOKEN
    assert calls[0][1]['redirect_uri'] == CONFIG.redirect_uri
    assert params['scope'] == ['openid email'] and params['code_challenge_method'] == ['S256']
    assert 'NONLIVE-CLIENT-SECRET' not in str(params)


def test_connection_uses_server_tokens_and_exact_restrictions(setup):
    app, oauth, identity, calls = setup
    payload = {'service': 'gmail', 'restrictions': deepcopy(LIMITS), 'designated_test': True}
    params, query, cookie = callback_inputs(oauth.connection_start(identity, 'fixture-command', payload, CONFIG.public_url))
    payload['restrictions']['actions'].append('gmail.messages.send')
    redirect, session = oauth.callback(query, cookie)
    assert redirect == '/?google=connected' and session is None
    assert len(calls) == len(app.services.commands) == 1
    actor, path, key, command = app.services.commands[0]
    assert actor['principal_id'] == identity['principal_id'] and path == '/connections' and key == 'fixture-command'
    assert command['restrictions'] == LIMITS
    assert command['credential']['refresh_token'] == 'NONLIVE-REFRESH-TOKEN'
    assert 'NONLIVE-ACCESS-TOKEN' not in redirect and 'NONLIVE-CLIENT-SECRET' not in str(params)
    assert params['include_granted_scopes'] == ['false'] and params['access_type'] == ['offline']


@pytest.mark.parametrize('origin', ['', 'null', 'https://attacker.invalid', 'http://localhost:18021'])
def test_cross_origin_login_blocked_before_state_or_exchange(setup, origin):
    _, oauth, _, calls = setup
    with pytest.raises(ContractError, match='CSRF_REQUIRED'):
        oauth.login_start({}, origin)
    assert not oauth.flows and not calls


@pytest.mark.parametrize('url', ['http://example.invalid', 'https://operator.invalid/path',
                              'https://user:pass@operator.invalid', 'https://operator.invalid/?x=1'])
def test_public_origin_is_fixed_and_https_except_loopback(url):
    with pytest.raises(ValueError, match='GOOGLE_PUBLIC_ORIGIN'):
        GoogleConfig(CONFIG.client_id, CONFIG.client_secret, url)


def test_fixture_never_has_google_login_even_with_config(setup):
    _, oauth, _, calls = setup
    oauth.app.mode = 'local-fixture'
    assert oauth.options()['google'] is False
    with pytest.raises(ContractError, match='GOOGLE_NOT_CONFIGURED'):
        oauth.login_start({}, CONFIG.public_url)
    assert not calls


def test_non_google_operator_provider_keeps_google_service_consent_independent(setup):
    app, oauth, _, calls = setup
    app.authentication.issuer = 'https://another-operator-provider.invalid'
    assert oauth.options()['google'] is False and oauth.enabled() is True
    with pytest.raises(ContractError, match='GOOGLE_OPERATOR_CONFIGURATION_MISMATCH'):
        oauth.login_start({}, CONFIG.public_url)
    assert not calls and not oauth.flows


def test_connection_requires_independent_designation_and_existing_session(setup):
    _, oauth, identity, calls = setup
    with pytest.raises(ContractError, match='DESIGNATED_TEST_REQUIRED'):
        oauth.connection_start(identity, 'key', {'service': 'gmail', 'restrictions': LIMITS, 'designated_test': False}, CONFIG.public_url)
    with pytest.raises(ContractError, match='OPERATOR_SESSION_REQUIRED'):
        oauth.connection_start({**identity, 'csrf': 'forged'}, 'key', {'service': 'gmail', 'restrictions': LIMITS, 'designated_test': True}, CONFIG.public_url)
    assert not calls and not oauth.flows


def test_consent_denial_is_single_use_and_has_no_exchange(setup):
    _, oauth, _, calls = setup
    params, query, cookie = callback_inputs(oauth.login_start({}, CONFIG.public_url))
    with pytest.raises(ContractError, match='GOOGLE_CONSENT_DENIED'):
        oauth.callback('state=' + params['state'][0] + '&error=access_denied', cookie)
    with pytest.raises(ContractError, match='GOOGLE_FLOW_INVALID'):
        oauth.callback(query, cookie)
    assert not calls


def test_exchange_parses_real_numeric_json_response_without_secret_exposure(monkeypatch):
    captured = []
    class Response(io.BytesIO):
        status = 200
    class Opener:
        def open(self, request, timeout):
            captured.append((request.full_url, parse_qs(request.data.decode()), timeout))
            return Response(json.dumps({'access_token': 'NONLIVE', 'expires_in': 3600, 'token_type': 'Bearer'}).encode())
    monkeypatch.setattr('steerarco.google_oauth.build_opener', lambda _: Opener())
    result = CONFIG.exchange('NONLIVE-CODE', 'NONLIVE-VERIFIER')
    assert result['expires_in'] == 3600 and captured[0][0] == GOOGLE_TOKEN and captured[0][2] == 10
    assert captured[0][1]['code_verifier'] == ['NONLIVE-VERIFIER']
    assert CONFIG.client_secret not in repr(CONFIG)


def test_only_supported_action_scopes_requested():
    assert scopes_for('gmail', LIMITS) == ['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.compose']
    assert scopes_for('google_calendar', {'actions': ['google_calendar.events.list'], 'resources': {'calendars': ['designated']}}) == ['openid', 'email', 'https://www.googleapis.com/auth/calendar.events.readonly']
    with pytest.raises(ContractError, match='UNSUPPORTED_SERVICE'):
        scopes_for('github', {'actions': ['github.issues.create'], 'resources': {'repositories': ['designated/repo']}})
