"""In-memory Google access renewal: no persistence, no revision change, sanitized failures."""
from types import SimpleNamespace
from urllib.parse import parse_qs
import json

import pytest

from steerarco.services.adapters import GmailAdapter, CalendarAdapter, GitHubAdapter, HttpResponse, ProviderError
from steerarco.services.connections import ServiceConnections

GRANT = {'access_token': 'stored-expired-token', 'refresh_token': 'fixture-refresh-grant',
         'client_id': 'fixture-client.apps.googleusercontent.com', 'client_secret': 'fixture-client-secret'}
IDENTITY = {'tenant_id': '00000000-0000-4000-8000-000000000001', 'principal_id': 'p', 'kind': 'SERVICE'}


class TokenEndpoint:
    def __init__(self, status=200, body=None, error=None):
        self.calls, self.status, self.error = [], status, error
        self.body = body if body is not None else {'access_token': 'fresh-token', 'expires_in': 3599, 'token_type': 'Bearer'}

    def __call__(self, method, url, headers, body, timeout, max_bytes):
        self.calls.append((method, url, dict(headers), body))
        if self.error:
            raise self.error
        return HttpResponse(self.status, {}, json.dumps(self.body).encode())


def test_renewal_posts_only_the_grant_to_googles_token_endpoint():
    endpoint = TokenEndpoint()
    fresh, lifetime = GmailAdapter(endpoint).renew_access(GRANT)
    assert fresh == {**GRANT, 'access_token': 'fresh-token'} and lifetime == 3599
    [(method, url, headers, body)] = endpoint.calls
    assert method == 'POST' and url == 'https://oauth2.googleapis.com/token'
    assert 'Authorization' not in headers
    assert parse_qs(body.decode()) == {'client_id': [GRANT['client_id']], 'client_secret': [GRANT['client_secret']],
                                       'refresh_token': [GRANT['refresh_token']], 'grant_type': ['refresh_token']}


@pytest.mark.parametrize('endpoint', [
    TokenEndpoint(status=400, body={'error': 'invalid_grant', 'error_description': 'fixture-refresh-grant revoked'}),
    TokenEndpoint(body={'token_type': 'Bearer'}),
    TokenEndpoint(body={'access_token': 'x', 'token_type': 'mac'}),
    TokenEndpoint(error=OSError('connection reset while sending fixture-client-secret')),
])
def test_renewal_failures_are_one_fixed_code_without_secrets(endpoint):
    with pytest.raises(ProviderError) as raised:
        CalendarAdapter(endpoint).renew_access(GRANT)
    assert raised.value.code == 'PROVIDER_TOKEN_RENEWAL_FAILED'
    assert 'fixture' not in str(raised.value) and raised.value.__cause__ is None


@pytest.mark.parametrize('reported,expected', [(10, 60), (3599, 3599), (10**9, 86400), ('3599', 3600), (True, 3600)])
def test_reported_lifetime_is_bounded(reported, expected):
    endpoint = TokenEndpoint(body={'access_token': 'fresh-token', 'expires_in': reported})
    assert GmailAdapter(endpoint).renew_access(GRANT)[1] == expected


def services(endpoint, clock):
    adapters = {'gmail': GmailAdapter(endpoint), 'google_calendar': CalendarAdapter(endpoint), 'github': GitHubAdapter(endpoint)}
    return ServiceConnections(SimpleNamespace(db=object()), adapter_factory=lambda name: adapters[name],
                              credential_key='A' * 43 + '=', clock=clock)


def test_renewed_token_is_reused_until_shortly_before_expiry_and_scoped_to_grant_and_revision():
    endpoint, now = TokenEndpoint(), [1000.0]
    s = services(endpoint, lambda: now[0])
    first, renewed = s.renewed(IDENTITY, 'c1', '1', 'gmail', GRANT)
    assert renewed and first['access_token'] == 'fresh-token' and len(endpoint.calls) == 1
    now[0] += 3599 - 301
    assert s.renewed(IDENTITY, 'c1', '1', 'gmail', GRANT)[0]['access_token'] == 'fresh-token'
    assert len(endpoint.calls) == 1
    now[0] += 2  # Within the five-minute margin: renew again.
    s.renewed(IDENTITY, 'c1', '1', 'gmail', GRANT)
    assert len(endpoint.calls) == 2
    # Another revision or a different grant never reuses this token.
    s.renewed(IDENTITY, 'c1', '2', 'gmail', GRANT)
    s.renewed(IDENTITY, 'c1', '2', 'gmail', {**GRANT, 'refresh_token': 'other-grant'})
    assert len(endpoint.calls) == 4
    assert GRANT['access_token'] == 'stored-expired-token'  # The stored credential is not mutated.


@pytest.mark.parametrize('service,credential', [
    ('github', GRANT),
    ('gmail', {'access_token': 'only-access'}),
    ('gmail', {**GRANT, 'client_secret': ''}),
])
def test_services_and_grants_without_renewal_are_returned_unchanged(service, credential):
    endpoint = TokenEndpoint()
    s = services(endpoint, lambda: 0.0)
    assert s.renewed(IDENTITY, 'c1', '1', service, credential) == (credential, False)
    assert endpoint.calls == []


def test_renewal_cache_is_bounded():
    endpoint, now = TokenEndpoint(), [0.0]
    s = services(endpoint, lambda: now[0])
    s.MAX_RENEWALS = 3
    for index in range(5):
        s.renewed(IDENTITY, 'c' + str(index), '1', 'gmail', GRANT)
    assert len(s._renewals) == 3
