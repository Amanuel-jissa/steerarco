"""Verified OIDC access tokens mapped to administratively provisioned identities.

JWT role/tenant claims never grant authority. Current membership remains the
database's decision. This module accepts only RS256 from a fixed HTTPS JWKS URL.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

import psycopg
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .contracts import ContractError
from .database import fixture_ids, wire

FIXTURE_TENANTS = frozenset(fixture_ids(name)['tenant'] for name in ('a', 'b'))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ContractError('UNAUTHENTICATED')


def _decode(value):
    if not isinstance(value, str) or not value or len(value) > 65536:
        raise ContractError('UNAUTHENTICATED')
    import re
    if not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ContractError('UNAUTHENTICATED')
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ContractError('UNAUTHENTICATED')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ContractError('UNAUTHENTICATED')))


class OIDCAuthentication:
    def __init__(self, db, issuer, audience, jwks_url, *, fetch=None, clock=time.time):
        for value in (issuer, jwks_url):
            parsed = urlsplit(value)
            if (parsed.scheme != 'https' or not parsed.hostname or parsed.username
                    or parsed.password or parsed.fragment or parsed.query):
                raise ValueError('OIDC_HTTPS_CONFIGURATION_REQUIRED')
        if not audience or len(audience) > 512:
            raise ValueError('OIDC_AUDIENCE_REQUIRED')
        self.db, self.issuer, self.audience, self.jwks_url = db, issuer, audience, jwks_url
        self.fetch, self.clock = fetch or self._fetch, clock
        self.lock = threading.Lock()
        self.keys, self.expires, self.fetched = {}, 0, None

    # An unknown key ID may mean the issuer rotated keys, so it can trigger a
    # refresh -- but at most once per interval. Otherwise any unauthenticated
    # request with a random `kid` forced a synchronous JWKS download while holding
    # the verification lock, serializing all logins behind the issuer.
    UNKNOWN_KID_REFRESH_SECONDS = 30

    @classmethod
    def from_environment(cls, db):
        return cls(db, os.environ['STEERARCO_OIDC_ISSUER'],
                   os.environ['STEERARCO_OIDC_AUDIENCE'], os.environ['STEERARCO_OIDC_JWKS_URL'])

    def _fetch(self):
        with build_opener(NoRedirect()).open(Request(self.jwks_url,
                headers={'Accept': 'application/json'}), timeout=10) as response:
            if response.status != 200:
                raise ContractError('UNAUTHENTICATED')
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ContractError('UNAUTHENTICATED')
        return _json(raw)

    def verify(self, token, *, nonce=None):
        try:
            if not isinstance(token, str) or len(token) > 32768:
                raise ContractError('UNAUTHENTICATED')
            head, body, signature = token.split('.')
            header, claims = _json(_decode(head)), _json(_decode(body))
            if (not isinstance(header, dict) or header.get('alg') != 'RS256'
                    or header.get('typ', 'JWT') not in ('JWT', 'at+jwt')
                    or header.get('crit') or not isinstance(header.get('kid'), str)
                    or not isinstance(claims, dict)):
                raise ContractError('UNAUTHENTICATED')
            now = self.clock()
            with self.lock:
                stale = now >= self.expires
                unknown = header['kid'] not in self.keys
                if unknown and not stale and self.fetched is not None and now - self.fetched < self.UNKNOWN_KID_REFRESH_SECONDS:
                    raise ContractError('UNAUTHENTICATED')
                if stale or unknown:
                    self.fetched = now
                    document = self.fetch()
                    if not isinstance(document, dict) or not isinstance(document.get('keys'), list) or len(document['keys']) > 64:
                        raise ContractError('UNAUTHENTICATED')
                    keys = {}
                    for item in document['keys']:
                        if item.get('kty') == 'RSA' and item.get('use', 'sig') == 'sig' and item.get('alg', 'RS256') == 'RS256':
                            kid = item.get('kid')
                            if not isinstance(kid, str) or kid in keys:
                                raise ContractError('UNAUTHENTICATED')
                            n, e = int.from_bytes(_decode(item['n']), 'big'), int.from_bytes(_decode(item['e']), 'big')
                            if n.bit_length() < 2048 or e < 3:
                                raise ContractError('UNAUTHENTICATED')
                            keys[kid] = rsa.RSAPublicNumbers(e, n).public_key()
                    self.keys, self.expires = keys, now + 300
                key = self.keys[header['kid']]
            key.verify(_decode(signature), (head+'.'+body).encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
            audience = claims.get('aud')
            if (claims.get('iss') != self.issuer or not
                    (audience == self.audience or isinstance(audience, list) and self.audience in audience)
                    or not isinstance(claims.get('sub'), str) or not 1 <= len(claims['sub']) <= 512):
                raise ContractError('UNAUTHENTICATED')
            if nonce is not None:
                import hmac
                actual = claims.get('nonce')
                if (not isinstance(actual, str) or not hmac.compare_digest(actual, nonce)
                        or claims.get('azp', self.audience) != self.audience
                        or isinstance(audience, list) and len(audience) > 1 and 'azp' not in claims):
                    raise ContractError('UNAUTHENTICATED')
            if (type(claims.get('exp')) not in (int, float) or not now < claims['exp'] <= now + 86400
                    or ('nbf' in claims and (type(claims['nbf']) not in (int, float) or claims['nbf'] > now))
                    or ('iat' in claims and (type(claims['iat']) not in (int, float) or claims['iat'] > now + 30))):
                raise ContractError('UNAUTHENTICATED')
            # No role, name, email or tenant fields are copied from the token.
            return {'issuer': self.issuer, 'subject': claims['sub'], 'expires': claims['exp']}
        except ContractError:
            raise
        except Exception as exc:
            raise ContractError('UNAUTHENTICATED') from exc

    def authenticate(self, token):
        claims = self.verify(token)
        try:
            with psycopg.connect(self.db.dsn) as conn:
                row = conn.execute('SELECT steerarco.resolve_oidc_identity(%s,%s)',
                                   (claims['issuer'], claims['subject'])).fetchone()
            identity = wire(row[0])
            if not identity or identity.get('tenant_id') in FIXTURE_TENANTS:
                raise ContractError('UNAUTHENTICATED')
            return {**identity, 'expires': claims['expires'], '_issuer': claims['issuer'], '_subject': claims['subject']}
        except Exception as exc:
            raise ContractError('UNAUTHENTICATED') from exc

    def current(self, identity):
        if identity['expires'] <= self.clock():
            raise ContractError('UNAUTHENTICATED')
        try:
            with psycopg.connect(self.db.dsn) as conn:
                row = conn.execute('SELECT steerarco.resolve_oidc_identity(%s,%s)',
                                   (identity['_issuer'], identity['_subject'])).fetchone()[0]
                if (not row or str(row['tenant_id']) in FIXTURE_TENANTS
                        or identity.get('tenant_id') in FIXTURE_TENANTS
                        or str(row['tenant_id']) != identity['tenant_id']
                        or str(row['principal_id']) != identity['principal_id']):
                    raise ContractError('UNAUTHENTICATED')
        except Exception as exc:
            raise ContractError('UNAUTHENTICATED') from exc
        return identity
