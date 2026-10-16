"""Local protocol/configuration fixtures; these do not qualify Google accounts."""
import base64
import http.client
import importlib.util
import io
import json
import os
import stat
import ssl
import threading
import warnings
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from steerarco.authentication import OIDCAuthentication

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('steerarco_google_setup', ROOT / 'scripts/google-setup.py')
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)
@pytest.fixture(autouse=True)
def _no_remembered_installation(tmp_path, monkeypatch):
    """A developer's remembered live installation must not leak into these tests."""
    monkeypatch.setattr(setup, 'ROOT', tmp_path / 'checkout-without-remembered-settings')
    for key in ('STEERARCO_LIVE_PROJECT', 'STEERARCO_LIVE_CONFIG_DIR', 'STEERARCO_LIVE_PORT'):
        monkeypatch.delenv(key, raising=False)


CLIENT_ID = '123-designated.apps.googleusercontent.com'
CLIENT_SECRET = 'GOCSPX-fixture_secret_0123456789'
SUBJECT = '11223344556677889900'


@pytest.fixture
def configuration(tmp_path):
    root = tmp_path / 'live-google'
    root.mkdir(mode=0o700)
    operator = (ROOT / 'examples/live/operator-config.json.example').read_bytes()
    # Keep an unrelated comment, setting, password and encryption key unchanged.
    api = (ROOT / 'examples/live/api.env.example').read_bytes() + b'# retained operator note\nCUSTOM_SETTING=keep-exactly\n'
    (root / 'operator-config.json').write_bytes(operator)
    (root / 'operator-config.json').chmod(0o644)
    (root / 'api.env').write_bytes(api)
    (root / 'api.env').chmod(0o600)
    (root / 'broker.env').write_bytes(b'EXISTING_BROKER_CONFIGURATION=unchanged\n')
    (root / 'broker.env').chmod(0o600)
    return root


def save(root, *, enable=False):
    config, _env, operator, api, mode = setup.first_run_configuration(root)
    setup.write_configuration(root, config, operator, api, mode, client_id=CLIENT_ID,
                              client_secret=CLIENT_SECRET, subject=SUBJECT, enable_connectors=enable)


def enc(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


@pytest.fixture
def signed_google():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_numbers()
    jwk = {'kid': 'fixture', 'kty': 'RSA', 'alg': 'RS256',
           'n': enc(public.n.to_bytes(256, 'big')), 'e': enc(public.e.to_bytes(3, 'big'))}
    authentication = OIDCAuthentication(None, setup.ISSUER, CLIENT_ID, setup.JWKS_URL,
                                        fetch=lambda: {'keys': [jwk]}, clock=lambda: 1000)

    def token(changes=None, signing_key=None):
        claims = {'iss': setup.ISSUER, 'aud': CLIENT_ID, 'sub': SUBJECT,
                  'exp': 1200, 'iat': 990, 'nonce': 'expected-nonce'}
        claims.update(changes or {})
        header = enc(json.dumps({'alg': 'RS256', 'kid': 'fixture'}).encode())
        body = header + '.' + enc(json.dumps(claims).encode())
        signature = (signing_key or key).sign(body.encode(), padding.PKCS1v15(), hashes.SHA256())
        return body + '.' + enc(signature)

    return authentication, token


def test_signed_google_subject_uses_own_client_and_nonce(signed_google):
    authentication, token = signed_google
    assert setup.verified_subject(token({'email': 'not-the-subject@example.test', 'roles': ['owner'],
                                         'tenant_id': 'forged'}), CLIENT_ID, 'expected-nonce',
                                  authentication=authentication) == SUBJECT


@pytest.mark.parametrize('claims', [
    {'nonce': 'wrong'}, {'nonce': None}, {'aud': 'another-client'}, {'iss': 'https://evil.test'},
    {'exp': 999}, {'azp': 'another-client'}, {'sub': 'operator@example.test'},
    {'sub': ' subject '}, {'aud': [CLIENT_ID, 'other-client']},
])
def test_invalid_verified_identity_cannot_bind(signed_google, claims):
    authentication, token = signed_google
    with pytest.raises(setup.SetupError, match='GOOGLE_IDENTITY_VERIFICATION_FAILED'):
        setup.verified_subject(token(claims), CLIENT_ID, 'expected-nonce', authentication=authentication)


def test_forged_google_signature_cannot_bind(signed_google):
    authentication, token = signed_google
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(setup.SetupError, match='GOOGLE_IDENTITY_VERIFICATION_FAILED'):
        setup.verified_subject(token(signing_key=other), CLIENT_ID, 'expected-nonce', authentication=authentication)


def test_authorization_is_minimal_pkce_and_fixed_loopback():
    url = setup.authorization_url(CLIENT_ID, 'random-state', 'v' * 64, 'random-nonce')
    parsed, fields = urlsplit(url), parse_qs(urlsplit(url).query)
    assert parsed.scheme == 'https' and parsed.netloc == 'accounts.google.com'
    assert fields['redirect_uri'] == ['http://localhost:18025/callback']
    assert fields['scope'] == ['openid'] and fields['response_type'] == ['code']
    assert fields['state'] == ['random-state'] and fields['nonce'] == ['random-nonce']
    assert fields['code_challenge_method'] == ['S256']
    assert fields['code_challenge'] == [enc(setup.hashlib.sha256(('v' * 64).encode()).digest())]
    assert 'client_secret' not in fields and 'code_verifier' not in fields and 'access_type' not in fields


@pytest.fixture
def callback_http():
    callback = setup.LoopbackCallback('expected-state')
    with setup.CallbackServer(('127.0.0.1', 0), callback.handler()) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def get(path, host='localhost:18025'):
            with closing(http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)) as connection:
                connection.request('GET', path, headers={'Host': host})
                response = connection.getresponse()
                return response.status, dict(response.getheaders()), response.read()

        try:
            yield callback, get
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_callback_checks_state_and_never_logs_code(callback_http, capsys):
    callback, get = callback_http
    status, headers, body = get('/callback?code=PRIVATE-CODE&state=expected-state')
    assert status == 200 and callback.code == 'PRIVATE-CODE'
    assert headers['Cache-Control'] == 'no-store' and headers['Referrer-Policy'] == 'no-referrer'
    assert b'PRIVATE-CODE' not in body and 'PRIVATE-CODE' not in capsys.readouterr().err
    assert get('/callback?code=REPLAY&state=expected-state')[0] == 400
    assert callback.code == 'PRIVATE-CODE'


@pytest.mark.parametrize('path,host', [
    ('/callback?code=code&state=wrong', 'localhost:18025'),
    ('/callback?code=code&state=expected-state&state=expected-state', 'localhost:18025'),
    ('/callback?code=code&state=expected-state', 'evil.test'),
    ('/wrong?code=code&state=expected-state', 'localhost:18025'),
    ('/callback?code=code&state=expected-state&iss=https%3A%2F%2Fevil.test', 'localhost:18025'),
])
def test_wrong_callback_does_not_consume_flow(callback_http, path, host):
    callback, get = callback_http
    assert get(path, host)[0] == 400
    assert callback.code is None and callback.error is False


def test_google_denial_never_produces_authorization_code(callback_http):
    callback, get = callback_http
    assert get('/callback?error=access_denied&state=expected-state')[0] == 400
    assert callback.error and callback.code is None


def test_loopback_missing_browser_and_timeout(monkeypatch):
    class FakeServer:
        def __init__(self, address, handler):
            assert address == ('127.0.0.1', 18025)
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def handle_request(self): pytest.fail('zero timeout should not handle requests')

    monkeypatch.setattr(setup, 'CallbackServer', FakeServer)
    with pytest.raises(setup.SetupError, match='LOCAL_BROWSER_REQUIRED'):
        setup.LoopbackCallback('state').receive('url', browser=lambda *_a, **_k: False, timeout=0)
    with pytest.raises(setup.SetupError, match='GOOGLE_SIGN_IN_TIMED_OUT'):
        setup.LoopbackCallback('state').receive('url', browser=lambda *_a, **_k: True, timeout=0)


def test_exchange_uses_fixed_https_post_and_never_exposes_secret(capsys):
    requests = []

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, limit): return b'{"id_token":"signed-fixture-token","expires_in":3600,"token_type":"Bearer"}'

    def open_(request, timeout):
        requests.append(request)
        assert timeout == 10
        return Response()

    assert setup.exchange('private-code', 'private-verifier', CLIENT_ID, CLIENT_SECRET,
                          opener=SimpleNamespace(open=open_)) == 'signed-fixture-token'
    request = requests[0]
    assert request.full_url == 'https://oauth2.googleapis.com/token' and request.get_method() == 'POST'
    fields = parse_qs(request.data.decode())
    assert fields['client_secret'] == [CLIENT_SECRET] and fields['code_verifier'] == ['private-verifier']
    assert fields['redirect_uri'] == [setup.REDIRECT_URI]
    assert capsys.readouterr().out == ''


def test_exchange_errors_are_redacted():
    def failed(*_args, **_kwargs): raise RuntimeError(CLIENT_SECRET)
    with pytest.raises(setup.SetupError) as caught:
        setup.exchange('private-code', 'verifier', CLIENT_ID, CLIENT_SECRET, opener=SimpleNamespace(open=failed))
    assert str(caught.value) == 'GOOGLE_TOKEN_EXCHANGE_FAILED'


def test_error_response_cannot_hide_behind_an_id_token():
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, limit): return b'{"error":"invalid_grant","id_token":"untrusted"}'
    with pytest.raises(setup.SetupError, match='GOOGLE_TOKEN_INVALID_GRANT'):
        setup.exchange('code', 'verifier', CLIENT_ID, CLIENT_SECRET,
                       opener=SimpleNamespace(open=lambda *_a, **_k: Response()))


def test_google_credentials_hidden_or_protected_environment():
    asked = []
    assert setup.credentials({}, environment={}, prompt=lambda label: CLIENT_ID,
                             hidden=lambda label: asked.append(label) or CLIENT_SECRET) == (CLIENT_ID, CLIENT_SECRET)
    assert asked == ['Google OAuth client secret (hidden): ']
    assert setup.credentials({}, environment={'STEERARCO_GOOGLE_CLIENT_ID': CLIENT_ID,
        'STEERARCO_GOOGLE_CLIENT_SECRET': CLIENT_SECRET}, prompt=lambda _: pytest.fail('unexpected prompt'),
        hidden=lambda _: pytest.fail('unexpected secret prompt')) == (CLIENT_ID, CLIENT_SECRET)
    with pytest.raises(setup.SetupError, match='EXISTING_GOOGLE_CREDENTIALS_RETAINED'):
        setup.credentials({'STEERARCO_GOOGLE_CLIENT_ID': CLIENT_ID},
                          environment={'STEERARCO_GOOGLE_CLIENT_ID': 'other.apps.googleusercontent.com'})
    with pytest.raises(setup.SetupError, match='INVALID_GOOGLE_CLIENT_SECRET'):
        setup.credentials({}, environment={'STEERARCO_GOOGLE_CLIENT_ID': CLIENT_ID,
                                            'STEERARCO_GOOGLE_CLIENT_SECRET': 'secret$interpolation'})


def test_secret_input_refuses_echo_fallback(monkeypatch):
    def fallback(_label):
        warnings.warn('fixture terminal unavailable', setup.getpass.GetPassWarning)
        pytest.fail('warning must abort before echoed input')
    monkeypatch.setattr(setup.getpass, 'getpass', fallback)
    with pytest.raises(setup.SetupError, match='HIDDEN_SECRET_INPUT_REQUIRED'):
        setup.hidden_credential('Secret: ')


@pytest.mark.parametrize('enable', [False, True])
def test_only_verified_binding_and_explicit_connector_choice_change(configuration, enable):
    root = configuration
    before = json.loads((root / 'operator-config.json').read_bytes())
    api_before = setup.read_environment((root / 'api.env').read_bytes())
    broker_before = (root / 'broker.env').read_bytes()
    with setup.configuration_lock(root):
        save(root, enable=enable)
    after = json.loads((root / 'operator-config.json').read_bytes())
    assert after == {**before, 'issuer': setup.ISSUER, 'subject': SUBJECT, 'live_connectors': enable}
    api_after = setup.read_environment((root / 'api.env').read_bytes())
    assert api_after['STEERARCO_GOOGLE_CLIENT_ID'] == CLIENT_ID
    assert api_after['STEERARCO_GOOGLE_CLIENT_SECRET'] == CLIENT_SECRET
    assert api_after['STEERARCO_OIDC_ISSUER'] == setup.ISSUER
    assert api_after['STEERARCO_OIDC_AUDIENCE'] == CLIENT_ID
    assert api_after['STEERARCO_OIDC_JWKS_URL'] == setup.JWKS_URL
    assert api_after['STEERARCO_PUBLIC_URL'] == setup.PUBLIC_URL
    for key, value in api_before.items():
        if not key.startswith('STEERARCO_OIDC_'):
            assert api_after[key] == value
    assert b'# retained operator note\nCUSTOM_SETTING=keep-exactly\n' in (root / 'api.env').read_bytes()
    assert (root / 'broker.env').read_bytes() == broker_before
    assert stat.S_IMODE((root / 'api.env').stat().st_mode) == 0o600
    assert stat.S_IMODE((root / 'operator-config.json').stat().st_mode) == 0o644
    assert not list(root.glob('.google-setup-*'))
    with pytest.raises(setup.SetupError, match='EXISTING_OPERATOR_BINDING_REQUIRES_ADMINISTRATION'):
        setup.first_run_configuration(root)


def test_existing_and_nonplaceholder_configuration_refused_without_mutation(configuration):
    root = configuration
    operator = json.loads((root / 'operator-config.json').read_bytes())
    operator['subject'] = 'already-bound-subject'
    (root / 'operator-config.json').write_text(json.dumps(operator))
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    with pytest.raises(setup.SetupError, match='EXISTING_OPERATOR_BINDING'):
        setup.first_run_configuration(root)
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before


def test_protected_modes_symlinks_and_concurrent_setup_refused(configuration):
    root = configuration
    (root / 'api.env').chmod(0o644)
    with pytest.raises(setup.SetupError, match='PROTECTED_CONFIGURATION_REQUIRED'):
        setup.first_run_configuration(root)
    (root / 'api.env').chmod(0o600)
    actual = root / 'actual.env'
    (root / 'api.env').rename(actual)
    (root / 'api.env').symlink_to(actual)
    with pytest.raises(setup.SetupError, match='PROTECTED_CONFIGURATION_REQUIRED'):
        setup.first_run_configuration(root)
    with setup.configuration_lock(root):
        with pytest.raises(setup.SetupError, match='SETUP_ALREADY_RUNNING'):
            with setup.configuration_lock(root): pytest.fail('second lock acquired')


def test_concurrent_operator_edit_is_preserved(configuration):
    root = configuration
    config, _env, operator, api, mode = setup.first_run_configuration(root)
    changed = json.dumps({**config, 'display_name': 'New operator edit'}).encode()
    (root / 'operator-config.json').write_bytes(changed)
    with pytest.raises(setup.SetupError, match='CONFIGURATION_WRITE_STOPPED'):
        setup.write_configuration(root, config, operator, api, mode,
                                  client_id=CLIENT_ID, client_secret=CLIENT_SECRET, subject=SUBJECT)
    assert (root / 'operator-config.json').read_bytes() == changed
    assert (root / 'api.env').read_bytes() == api


def test_partial_write_failure_rolls_back_without_overwriting_new_edit(configuration, monkeypatch):
    root = configuration
    config, _env, operator, api, mode = setup.first_run_configuration(root)
    replace = os.replace
    concurrent = b'# concurrent protected operator edit\n'

    def fail_operator(source, target):
        if Path(target).name == 'operator-config.json':
            (root / 'api.env').write_bytes(concurrent)
            raise OSError('fixture failure')
        return replace(source, target)

    monkeypatch.setattr(setup.os, 'replace', fail_operator)
    with pytest.raises(setup.SetupError, match='CONFIGURATION_WRITE_STOPPED'):
        setup.write_configuration(root, config, operator, api, mode,
                                  client_id=CLIENT_ID, client_secret=CLIENT_SECRET, subject=SUBJECT)
    assert (root / 'api.env').read_bytes() == concurrent
    assert (root / 'operator-config.json').read_bytes() == operator


def test_partial_write_failure_restores_only_own_write(configuration, monkeypatch):
    root = configuration
    config, _env, operator, api, mode = setup.first_run_configuration(root)
    replace = os.replace

    def fail_operator(source, target):
        if Path(target).name == 'operator-config.json':
            raise OSError('fixture failure')
        return replace(source, target)

    monkeypatch.setattr(setup.os, 'replace', fail_operator)
    with pytest.raises(setup.SetupError, match='CONFIGURATION_WRITE_STOPPED'):
        setup.write_configuration(root, config, operator, api, mode,
                                  client_id=CLIENT_ID, client_secret=CLIENT_SECRET, subject=SUBJECT)
    assert (root / 'api.env').read_bytes() == api
    assert (root / 'operator-config.json').read_bytes() == operator
    assert not list(root.glob('.google-setup-*'))


def test_main_verification_failure_changes_no_configuration(configuration, monkeypatch, capsys):
    root = configuration
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    answers = iter(['FIRST RUN', ''])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    monkeypatch.setenv('STEERARCO_GOOGLE_CLIENT_ID', CLIENT_ID)
    monkeypatch.setenv('STEERARCO_GOOGLE_CLIENT_SECRET', CLIENT_SECRET)
    monkeypatch.setattr(setup.LoopbackCallback, 'receive', lambda *_a, **_k: 'private-code')
    monkeypatch.setattr(setup, 'exchange', lambda *_a: 'private-token')
    monkeypatch.setattr(setup, 'verified_subject', lambda *_a: (_ for _ in ()).throw(setup.SetupError('GOOGLE_IDENTITY_VERIFICATION_FAILED')))
    assert setup.main(['--config-dir', str(root)]) == 1
    assert {path.name: path.read_bytes() for path in root.iterdir() if path.name != '.google-setup.lock'} == before
    output = capsys.readouterr().out
    assert 'GOOGLE_IDENTITY_VERIFICATION_FAILED' in output
    assert CLIENT_SECRET not in output and 'private-token' not in output and 'private-code' not in output


def test_inherited_alternate_runtime_port_is_refused_before_setup(configuration, monkeypatch, capsys):
    root = configuration
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    monkeypatch.setenv('STEERARCO_LIVE_PORT', '18021')
    monkeypatch.setattr('builtins.input', lambda _: pytest.fail('port guard must precede prompts'))
    assert setup.main(['--config-dir', str(root)]) == 1
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before
    assert 'LOCAL_RUNTIME_PORT_18020_REQUIRED' in capsys.readouterr().out


def test_guided_first_run_links_browser_pkce_nonce_and_explicit_test_choice(configuration, signed_google, monkeypatch, capsys):
    root = configuration
    authentication, token = signed_google
    answers = iter(['FIRST RUN', setup.CONNECTOR_CONFIRMATION])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    monkeypatch.setenv('STEERARCO_GOOGLE_CLIENT_ID', CLIENT_ID)
    monkeypatch.setenv('STEERARCO_GOOGLE_CLIENT_SECRET', CLIENT_SECRET)
    authorized = {}

    def receive(callback, url):
        authorized.update(parse_qs(urlsplit(url).query))
        assert authorized['state'] == [callback.state]
        return 'one-use-code'

    def exchange(code, verifier, client_id, client_secret):
        assert code == 'one-use-code' and client_id == CLIENT_ID and client_secret == CLIENT_SECRET
        assert authorized['code_challenge'] == [enc(setup.hashlib.sha256(verifier.encode()).digest())]
        return token({'nonce': authorized['nonce'][0]})

    real_verify = setup.verified_subject
    monkeypatch.setattr(setup.LoopbackCallback, 'receive', receive)
    monkeypatch.setattr(setup, 'exchange', exchange)
    monkeypatch.setattr(setup, 'verified_subject', lambda raw, client_id, nonce:
                        real_verify(raw, client_id, nonce, authentication=authentication))
    assert setup.main(['--config-dir', str(root)]) == 0
    config = json.loads((root / 'operator-config.json').read_bytes())
    assert config['issuer'] == setup.ISSUER and config['subject'] == SUBJECT and config['live_connectors'] is True
    assert CLIENT_SECRET not in capsys.readouterr().out


@pytest.mark.parametrize('status, error, category', [
    (401, 'invalid_client', 'GOOGLE_TOKEN_INVALID_CLIENT'),
    (400, 'invalid_grant', 'GOOGLE_TOKEN_INVALID_GRANT'),
    (400, 'redirect_uri_mismatch', 'GOOGLE_TOKEN_REDIRECT_MISMATCH'),
    (400, 'unauthorized_client', 'GOOGLE_TOKEN_UNAUTHORIZED_CLIENT'),
    (400, 'invalid_request', 'GOOGLE_TOKEN_INVALID_REQUEST'),
    (403, 'access_denied', 'GOOGLE_TOKEN_ACCESS_DENIED'),
    (503, 'temporarily_unavailable', 'GOOGLE_TOKEN_PROVIDER_UNAVAILABLE'),
    (429, 'unknown-private-error', 'GOOGLE_TOKEN_RATE_LIMITED'),
    (502, 'unknown-private-error', 'GOOGLE_TOKEN_PROVIDER_UNAVAILABLE'),
    (400, 'unknown-private-error', 'GOOGLE_TOKEN_EXCHANGE_FAILED'),
    (400, {'private': 'error'}, 'GOOGLE_TOKEN_EXCHANGE_FAILED'),
])
def test_exchange_http_error_categories_never_expose_provider_body(status, error, category, capsys):
    secrets = [CLIENT_SECRET, 'private-code', 'private-verifier', 'private-token', 'private-description']
    raw = json.dumps({'error': error, 'error_description': ' '.join(secrets),
                      'id_token': 'private-token'}).encode()
    body = io.BytesIO(raw)
    calls = []

    def failed(request, timeout):
        calls.append(request)
        raise HTTPError(setup.TOKEN_URL, status, ' '.join(secrets), {}, body)

    with pytest.raises(setup.SetupError) as caught:
        setup.exchange('private-code', 'private-verifier', CLIENT_ID, CLIENT_SECRET,
                       opener=SimpleNamespace(open=failed))
    assert str(caught.value) == category
    assert caught.value.__suppress_context__ is True
    assert body.closed
    assert len(calls) == 1
    assert capsys.readouterr().out == ''
    assert all(secret not in str(caught.value) for secret in secrets)


@pytest.mark.parametrize('reason, category', [
    (ssl.SSLCertVerificationError('private-secret'), 'GOOGLE_TOKEN_TLS_CERTIFICATE_ERROR'),
    (TimeoutError('private-secret'), 'GOOGLE_TOKEN_TIMEOUT'),
    (ConnectionResetError('private-secret'), 'GOOGLE_TOKEN_NETWORK_ERROR'),
])
@pytest.mark.parametrize('wrapped', [False, True])
def test_exchange_transport_failures_are_classified_without_retry(reason, category, wrapped, capsys):
    calls = []

    def failed(request, timeout):
        calls.append(request)
        raise URLError(reason) if wrapped else reason

    with pytest.raises(setup.SetupError) as caught:
        setup.exchange('private-code', 'private-verifier', CLIENT_ID, CLIENT_SECRET,
                       opener=SimpleNamespace(open=failed))
    assert str(caught.value) == category
    assert 'private-secret' not in str(caught.value)
    assert caught.value.__suppress_context__ is True
    assert len(calls) == 1
    assert capsys.readouterr().out == ''


@pytest.mark.parametrize('raw', [b'not-json-private-token', b'{}', b'{"id_token":""}',
                               b'{"id_token":"first","id_token":"private-token"}',
                               b'x' * 65537])
def test_exchange_malformed_or_oversized_success_is_never_an_identity(raw):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, limit):
            assert limit == 65537
            return raw

    with pytest.raises(setup.SetupError, match='^GOOGLE_TOKEN_EXCHANGE_FAILED$'):
        setup.exchange('code', 'verifier', CLIENT_ID, CLIENT_SECRET,
                       opener=SimpleNamespace(open=lambda *_a, **_k: Response()))


@pytest.mark.parametrize('failure, category', [
    ('credentials', 'GOOGLE_TOKEN_INVALID_CLIENT'),
    ('certificate', 'GOOGLE_TOKEN_TLS_CERTIFICATE_ERROR'),
    ('timeout', 'GOOGLE_TOKEN_TIMEOUT'),
])
def test_main_categorized_exchange_failure_preserves_configuration(configuration, monkeypatch, capsys, failure, category):
    root = configuration
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    answers = iter(['FIRST RUN', setup.CONNECTOR_CONFIRMATION])
    calls = []
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    monkeypatch.setenv('STEERARCO_GOOGLE_CLIENT_ID', CLIENT_ID)
    monkeypatch.setenv('STEERARCO_GOOGLE_CLIENT_SECRET', CLIENT_SECRET)
    monkeypatch.setattr(setup.LoopbackCallback, 'receive', lambda *_a, **_k: 'private-code')
    monkeypatch.setattr(setup, 'verified_subject', lambda *_a, **_k: pytest.fail('failed exchange cannot establish identity'))

    def failed(request, timeout):
        calls.append(request)
        if failure == 'credentials':
            raw = json.dumps({'error': 'invalid_client', 'error_description': CLIENT_SECRET,
                              'id_token': 'private-token'}).encode()
            raise HTTPError(setup.TOKEN_URL, 401, 'private-code', {}, io.BytesIO(raw))
        reason = ssl.SSLCertVerificationError(CLIENT_SECRET) if failure == 'certificate' else TimeoutError(CLIENT_SECRET)
        raise URLError(reason)

    monkeypatch.setattr(setup, 'build_opener', lambda *_a: SimpleNamespace(open=failed))
    assert setup.main(['--config-dir', str(root)]) == 1
    assert len(calls) == 1
    assert {path.name: path.read_bytes() for path in root.iterdir() if path.name != '.google-setup.lock'} == before
    output = capsys.readouterr().out
    assert category in output
    assert all(value not in output for value in (CLIENT_SECRET, 'private-code', 'private-token'))
