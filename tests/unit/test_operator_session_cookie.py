"""Real local HTTP/cookie-jar regression; Google and identity data are fixtures."""
from http.cookiejar import CookieJar
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
import json
from threading import Thread
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

import pytest

from steerarco import api
from steerarco.api import Handler
from steerarco.google_oauth import GoogleConfig
from tests.unit.test_google_oauth import CONFIG, callback_inputs, setup


class CallbackHandler(Handler):
    def do_GET(self):
        if self.path == '/?google=login':
            self.respond(200, {'fixture': 'callback landing page'})
        else:
            super().do_GET()


@pytest.fixture
def local_http(setup):
    app, oauth, _, calls = setup
    server = ThreadingHTTPServer(('127.0.0.1', 0), CallbackHandler)
    server.app = app
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, oauth, calls, 'http://127.0.0.1:' + str(server.server_port)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_callback_cookie_restores_operator_over_local_http(local_http):
    app, oauth, calls, origin = local_http
    params, query, flow_cookie = callback_inputs(oauth.login_start({}, CONFIG.public_url))
    app.authentication.expected_nonce = params['nonce'][0]
    jar = CookieJar()  # Enforces Secure on HTTPS, like Safari's HTTP localhost behavior.
    browser = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar))
    with browser.open(Request(origin + '/v1/auth/google/callback?' + query,
                              headers={'Cookie': flow_cookie}), timeout=5) as response:
        assert response.geturl() == origin + '/?google=login'
    with browser.open(origin + '/v1/local/session', timeout=5) as response:
        session = json.load(response)
    assert session['identity']['principal_id'] == 'designated-human'
    assert session['identity']['kind'] == 'HUMAN'
    assert session['csrf'] and len(calls) == 1
    assert app.services.commands == []
    cookie = next(item for item in jar if item.name == 'steerarco_session')
    assert not cookie.secure and cookie.has_nonstandard_attr('HttpOnly')
    assert cookie.get_nonstandard_attr('SameSite') == 'Strict'
    assert cookie.path == '/' and not cookie.domain_specified


@pytest.mark.parametrize('origin,secure', [
    ('http://localhost:18020', False), ('http://127.0.0.1:18020', False),
    ('http://[::1]:18020', False), ('https://localhost:18020', True),
    ('https://operator.example.invalid', True), (None, True),
])
def test_cookie_security_depends_on_validated_deployment_not_request_headers(setup, origin, secure):
    app, oauth, _, _ = setup
    oauth.config = GoogleConfig(CONFIG.client_id, CONFIG.client_secret, origin) if origin else None
    cookie = SimpleCookie()
    cookie.load(app.session_cookie('fixture-random-session'))
    session = cookie['steerarco_session']
    assert bool(session['secure']) is secure
    assert session['httponly'] and session['samesite'] == 'Strict'
    assert session['path'] == '/' and session['max-age'] == str(api.SESSION_SECONDS) and not session['domain']


def test_https_token_login_keeps_secure_cookie_despite_forwarded_http_headers(local_http):
    app, oauth, calls, origin = local_http
    oauth.config = GoogleConfig(CONFIG.client_id, CONFIG.client_secret, 'https://operator.example.invalid')
    request = Request(origin + '/v1/auth/login', data=json.dumps({'token': 'NONLIVE-ID-TOKEN'}).encode(),
        headers={'Content-Type': 'application/json', 'Host': 'localhost',
                 'X-Forwarded-Proto': 'http', 'Origin': 'http://localhost:18020'})
    browser = build_opener(ProxyHandler({}))
    with browser.open(request, timeout=5) as response:
        cookie = SimpleCookie()
        cookie.load(response.headers['Set-Cookie'])
        result = json.load(response)
    assert cookie['steerarco_session']['secure']
    assert result['identity']['kind'] == 'HUMAN' and calls == []
    assert app.services.commands == []


def test_local_token_login_uses_same_browser_cookie_policy(local_http):
    _, _, _, origin = local_http
    jar = CookieJar()
    browser = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar))
    request = Request(origin + '/v1/auth/login', data=json.dumps({'token': 'NONLIVE-ID-TOKEN'}).encode(),
                      headers={'Content-Type': 'application/json'})
    with browser.open(request, timeout=5) as response:
        login = json.load(response)
    with browser.open(origin + '/v1/local/session', timeout=5) as response:
        restored = json.load(response)
    assert restored['identity'] == login['identity'] and restored['csrf'] == login['csrf']
