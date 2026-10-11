import base64
import json
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from steerarco.authentication import OIDCAuthentication
from steerarco.api import Application
from steerarco.contracts import ContractError
from steerarco.database import Database
from steerarco.database import fixture_ids


def enc(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


@pytest.fixture
def issuer():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_numbers()
    jwk = {'kid': 'test', 'kty': 'RSA', 'alg': 'RS256', 'use': 'sig',
           'n': enc(public.n.to_bytes(256, 'big')), 'e': enc(public.e.to_bytes(3, 'big'))}
    verifier = OIDCAuthentication(None, 'https://issuer.example', 'steerarco',
        'https://issuer.example/keys', fetch=lambda: {'keys': [jwk]}, clock=lambda: 1000)
    def token(changes=None, header=None, signing_key=None):
        claims = {'iss': 'https://issuer.example', 'aud': 'steerarco', 'sub': 'operator', 'exp': 1200, 'iat': 990}
        claims.update(changes or {})
        first = enc(json.dumps(header or {'alg': 'RS256', 'kid': 'test', 'typ': 'at+jwt'}).encode())
        second = enc(json.dumps(claims).encode())
        body = (first+'.'+second).encode()
        return body.decode()+'.'+enc((signing_key or key).sign(body, padding.PKCS1v15(), hashes.SHA256()))
    return verifier, token


def test_claims_never_choose_authority(issuer):
    verifier, token = issuer
    result = verifier.verify(token({'roles': ['admin'], 'tenant_id': 'forged', 'principal_id': 'forged'}))
    assert result == {'issuer': 'https://issuer.example', 'subject': 'operator', 'expires': 1200}


@pytest.mark.parametrize('claims', [{}, {'nonce': 'wrong'}, {'nonce': 'expected', 'azp': 'wrong'},
                                   {'nonce': 'expected', 'aud': ['steerarco', 'other']}])
def test_browser_oidc_requires_nonce_and_authorized_party(issuer, claims):
    verifier, token = issuer
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        verifier.verify(token(claims), nonce='expected')


def test_browser_oidc_verified_nonce_cannot_grant_role(issuer):
    verifier, token = issuer
    claims = verifier.verify(token({'nonce': 'expected', 'azp': 'steerarco', 'roles': ['admin']}), nonce='expected')
    assert set(claims) == {'issuer', 'subject', 'expires'}


@pytest.mark.parametrize('changes', [
    {'iss': 'https://evil.example'}, {'aud': 'another-api'}, {'sub': ''},
    {'exp': 1000}, {'exp': True}, {'exp': '1200'}, {'exp': 100000},
    {'nbf': 1001}, {'iat': 1031}, {'aud': []},
])
def test_invalid_claims(issuer, changes):
    verifier, token = issuer
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        verifier.verify(token(changes))


@pytest.mark.parametrize('header', [
    {'alg': 'none', 'kid': 'test'}, {'alg': 'HS256', 'kid': 'test'},
    {'alg': 'RS256', 'kid': 'missing'}, {'alg': 'RS256', 'kid': 'test', 'crit': ['evil']},
    {'alg': 'RS256', 'kid': 'test', 'typ': 'different'},
])
def test_algorithm_confusion_and_untrusted_keys(issuer, header):
    verifier, token = issuer
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        verifier.verify(token(header=header))


def test_forged_signature(issuer):
    verifier, token = issuer
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        verifier.verify(token(signing_key=other))


def test_live_cannot_login_with_fixture_bootstrap():
    auth = SimpleNamespace(authenticate=lambda token: (_ for _ in ()).throw(ContractError('UNAUTHENTICATED')))
    app = Application(Database('unused'), None, 'fixture-key', 'challenge', mode='live-tenant', authentication=auth)
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        app.login({'operator_key': 'fixture-key', 'tenant': 'a'})
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        app.authenticate({'Authorization': 'Bearer local-agent-a'})


def test_oidc_requires_fixed_https_configuration():
    with pytest.raises(ValueError, match='OIDC_HTTPS'):
        OIDCAuthentication(None, 'http://issuer.example', 'api', 'https://issuer.example/keys')


def test_expired_live_session_cannot_be_reused():
    app = Application(Database('unused'), None, 'key', 'challenge', mode='live-tenant', authentication=SimpleNamespace())
    app.sessions['old'] = {'expires': 0, 'kind': 'HUMAN'}
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        app.authenticate({'Cookie': 'steerarco_session=old'})


def test_authentication_and_session_recheck_reject_known_fixture_tenant_even_if_database_flag_missing(monkeypatch):
    fixture = fixture_ids('a')
    identity = {'tenant_id': fixture['tenant'], 'principal_id': fixture['human'], 'kind': 'HUMAN', 'name': 'Fixture'}
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, *args): return SimpleNamespace(fetchone=lambda: [identity])
    monkeypatch.setattr('steerarco.authentication.psycopg.connect', lambda *_args, **_kw: Connection())
    auth = OIDCAuthentication(Database('unused'), 'https://issuer.example', 'api', 'https://issuer.example/keys', clock=lambda: 1000)
    auth.verify = lambda _: {'issuer': auth.issuer, 'subject': 'fixture', 'expires': 1200}
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        auth.authenticate('fixture-token')
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        auth.current({**identity, '_issuer': auth.issuer, '_subject': 'fixture', 'expires': 1200})


def test_unknown_key_ids_cannot_force_repeated_jwks_downloads():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_numbers()
    jwks = {'keys': [{'kid': 'current', 'kty': 'RSA', 'alg': 'RS256', 'use': 'sig',
                      'n': enc(public.n.to_bytes(256, 'big')), 'e': enc(public.e.to_bytes(3, 'big'))}]}
    now, fetches = [1000], []

    def fetch():
        fetches.append(now[0])
        return jwks
    verifier = OIDCAuthentication(None, 'https://issuer.example', 'steerarco',
                                  'https://issuer.example/keys', fetch=fetch, clock=lambda: now[0])

    def token(kid):
        first = enc(json.dumps({'alg': 'RS256', 'kid': kid}).encode())
        second = enc(json.dumps({'iss': 'https://issuer.example', 'aud': 'steerarco', 'sub': 'operator',
                                 'exp': now[0] + 100}).encode())
        body = (first + '.' + second).encode()
        return body.decode() + '.' + enc(key.sign(body, padding.PKCS1v15(), hashes.SHA256()))
    assert verifier.verify(token('current'))['subject'] == 'operator'
    for attempt in range(50):
        with pytest.raises(ContractError, match='UNAUTHENTICATED'):
            verifier.verify(token('random-%d' % attempt))
    assert fetches == [1000]  # One download for the real key; random kids are throttled.
    now[0] += 31  # A genuinely rotated key can still be discovered after the interval.
    with pytest.raises(ContractError, match='UNAUTHENTICATED'):
        verifier.verify(token('rotated'))
    assert fetches == [1000, 1031]
    now[0] += 300  # Cache expiry always refreshes.
    assert verifier.verify(token('current'))['subject'] == 'operator' and len(fetches) == 3
