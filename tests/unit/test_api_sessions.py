"""Operator session lifetime, logout and HTTP error/abuse resilience on a real local server."""
from http.server import ThreadingHTTPServer
import json
import socket
from threading import Thread
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from steerarco.api import Application, Handler
from steerarco.database import Database

KEY = 'fixture-operator-bootstrap-key'


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv('STEERARCO_MODE', 'local-fixture')
    app = Application(Database('unused'), None, KEY, 'fixture-challenge', mode='local-fixture')
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.app = app
    thread = Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, 'http://127.0.0.1:' + str(httpd.server_port), httpd.server_port
    finally:
        httpd.shutdown()
        thread.join(timeout=5)
        httpd.server_close()


def post(base, path, body, headers=None):
    opener = build_opener(ProxyHandler({}))
    request = Request(base + path, json.dumps(body).encode(),
                      {'Content-Type': 'application/json', **(headers or {})}, method='POST')
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, dict(response.headers), json.loads(response.read())
    except HTTPError as exc:
        return exc.code, dict(exc.headers), json.loads(exc.read())


def login(base):
    status, headers, body = post(base, '/v1/local/login', {'operator_key': KEY, 'tenant': 'a'})
    assert status == 200
    return headers['Set-Cookie'].split(';', 1)[0], body['csrf']


def test_logout_requires_the_session_csrf_and_revokes_the_session(server):
    app, base, _ = server
    cookie, csrf = login(base)
    session = cookie.split('=', 1)[1]
    assert app.authenticate({'Cookie': cookie})['kind'] == 'HUMAN'
    status, _, body = post(base, '/v1/auth/logout', {}, {'Cookie': cookie, 'X-CSRF-Token': 'forged'})
    assert status == 401 and body['code'] == 'UNAUTHENTICATED' and session in app.sessions
    status, headers, body = post(base, '/v1/auth/logout', {}, {'Cookie': cookie, 'X-CSRF-Token': csrf})
    assert status == 200 and body == {'status': 'SIGNED_OUT'}
    assert 'Max-Age=0' in headers['Set-Cookie'] and session not in app.sessions
    with pytest.raises(Exception, match='UNAUTHENTICATED'):
        app.authenticate({'Cookie': cookie})


def test_expired_sessions_are_pruned_and_the_map_is_bounded(server, monkeypatch):
    app, base, _ = server
    login(base)
    for record in app.sessions.values():
        record['expires'] = time.time() - 1
    login(base)
    assert len(app.sessions) == 1
    monkeypatch.setattr(Application, 'MAX_SESSIONS', 3)
    for _ in range(5):
        login(base)
    assert len(app.sessions) == 3


def test_errors_with_non_string_codes_still_return_a_response(server):
    app, base, _ = server

    class IntegerCode(Exception):
        code = 404

    def fail(*args, **kwargs):
        raise IntegerCode('boom')
    app.authenticate = fail
    status, _, body = post(base, '/v1/tasks/drafts', {})
    assert status == 409 and body['code'] == 'AUTHORITY_UNAVAILABLE'


def test_stalled_request_bodies_cannot_hold_a_server_thread(server, monkeypatch):
    _, _, port = server
    assert Handler.timeout is not None and 0 < Handler.timeout <= 60
    monkeypatch.setattr(Handler, 'timeout', 0.5)
    started = time.monotonic()
    with socket.create_connection(('127.0.0.1', port), timeout=5) as client:
        client.sendall(b'POST /v1/local/login HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{')
        client.settimeout(5)
        try:
            client.recv(1024)
        except (ConnectionResetError, socket.timeout):
            pass
    assert time.monotonic() - started < 4


def test_operator_ui_cannot_be_framed(server, tmp_path, monkeypatch):
    from steerarco import api
    _, base, _ = server
    (tmp_path / 'client/dist').mkdir(parents=True)
    (tmp_path / 'client/dist/index.html').write_text('<!doctype html><title>fixture</title>')
    monkeypatch.setattr(api.fixtures, 'REPO', tmp_path)
    with build_opener(ProxyHandler({})).open(base + '/', timeout=5) as response:
        assert response.headers['X-Frame-Options'] == 'DENY'
        assert "frame-ancestors 'none'" in response.headers['Content-Security-Policy']


def test_operator_sessions_last_a_working_day_and_end_when_idle(server):
    from steerarco import api
    app, base, _ = server
    assert api.SESSION_SECONDS == 12 * 3600 and api.SESSION_IDLE_SECONDS == 4 * 3600
    status, headers, _ = post(base, '/v1/local/login', {'operator_key': KEY, 'tenant': 'a'})
    assert status == 200 and 'Max-Age=43200' in headers['Set-Cookie']
    cookie = headers['Set-Cookie'].split(';', 1)[0]
    record = app.sessions[cookie.split('=', 1)[1]]
    assert 12 * 3600 - 60 < record['expires'] - time.time() <= 12 * 3600
    # Activity slides the idle deadline, but never past the absolute expiry.
    record['idle_until'] = time.time() + 5
    app.authenticate({'Cookie': cookie})
    assert record['idle_until'] - time.time() > 4 * 3600 - 60
    record['expires'] = time.time() + 30
    app.authenticate({'Cookie': cookie})
    assert record['idle_until'] <= record['expires']
    # An idle session ends and is removed from memory.
    record['idle_until'] = time.time() - 1
    with pytest.raises(Exception, match='UNAUTHENTICATED'):
        app.authenticate({'Cookie': cookie})
    assert cookie.split('=', 1)[1] not in app.sessions


def test_google_session_is_not_limited_to_the_one_hour_id_token(monkeypatch):
    from types import SimpleNamespace
    checked = []
    auth = SimpleNamespace(
        authenticate=lambda token: {'tenant_id': 't', 'principal_id': 'p', 'kind': 'HUMAN', 'name': 'Operator',
                                    'expires': time.time() + 60, '_issuer': 'i', '_subject': 's'},
        current=lambda record: checked.append(record['principal_id']))
    app = Application(Database('unused'), None, None, 'fixture-challenge', mode='live-tenant', authentication=auth)
    _, session = app.oidc_login({'token': 'verified-elsewhere'})
    record = app.sessions[session]
    assert record['expires'] - time.time() > 11 * 3600
    assert app.authenticate({'Cookie': 'steerarco_session=' + session})['principal_id'] == 'p'
    assert checked == ['p']  # Membership is still re-resolved on each request.


@pytest.mark.parametrize('hours,minutes,expected', [('', '', (43200, 14400)), ('2', '30', (7200, 1800)),
                                                    ('999', '1', (86400, 900)), ('x', '-5', (43200, 900))])
def test_session_lifetime_configuration_is_bounded(monkeypatch, hours, minutes, expected):
    from steerarco import api
    monkeypatch.setenv('STEERARCO_SESSION_HOURS', hours)
    monkeypatch.setenv('STEERARCO_SESSION_IDLE_MINUTES', minutes)
    assert (api._session_setting('STEERARCO_SESSION_HOURS', 12, 1, 24) * 3600,
            api._session_setting('STEERARCO_SESSION_IDLE_MINUTES', 240, 15, 1440) * 60) == expected
