"""Same-grant credential renewal only; provider effects are identified fixtures."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4
import json

import pytest

from steerarco.contracts import ContractError
from steerarco.database import KernelError
from steerarco.services.adapters import GmailAdapter
from steerarco.services.connections import ServiceConnections
from tests.unit.test_service_adapters import MAIL, MemoryProvider, response


@pytest.fixture
def scenario(monkeypatch):
    operation = str(uuid4())
    historical = {
        'tenant_id': str(uuid4()), 'connection_id': str(uuid4()),
        'owner_id': str(uuid4()), 'service': 'gmail', 'revision': '1',
        'state': 'ACTIVE', 'health': 'HEALTHY',
        'account': {'id': 'designated@example.test', 'display_name': 'Fixture'},
        'scopes': ['https://www.googleapis.com/auth/gmail.compose',
                   'https://www.googleapis.com/auth/gmail.readonly'],
        'actions': ['gmail.drafts.create'],
        'restrictions': {'actions': ['gmail.drafts.create'], 'resources': {
            'accounts': ['designated@example.test'],
            'recipients': MAIL['recipients']}},
    }
    current = {**deepcopy(historical), 'revision': '3'}
    old = {'access_token': 'secret-provider-token', 'client_id': 'fixture-client',
           'client_secret': 'fixture-client-secret', 'refresh_token': 'fixture-grant'}
    renewed = {**old, 'access_token': 'renewed-fixture-token'}
    credentials = {'1': old, '3': renewed}
    provider = MemoryProvider()
    reads, decryptions, gates, renewals = [], [], [], []
    # Google's token endpoint. By default it refuses (for example a revoked
    # grant) so the stored-token / proven-newer-version fallback is exercised;
    # tests of in-memory renewal set renewal['grant'] = True.
    renewal = {'grant': False}

    def transport(method, url, headers, body, timeout, max_bytes):
        if url == 'https://oauth2.googleapis.com/token':
            renewals.append({'method': method, 'headers': dict(headers), 'body': body})
            if not renewal['grant']:
                return response({'error': 'invalid_grant'}, status=400)
            return response({'access_token': 'renewed-in-memory-token', 'expires_in': 3599, 'token_type': 'Bearer'})
        if method == 'GET' and '/drafts/' in url:
            reads.append(headers['Authorization'])
            if headers['Authorization'] == 'Bearer ' + old['access_token']:
                return response(status=401)
        return provider(method, url, {
            **headers, 'Authorization': 'Bearer secret-provider-token'
        }, body, timeout, max_bytes)

    adapter = GmailAdapter(transport)
    accepted = adapter.execute('gmail.drafts.create', MAIL, old, operation)
    assert accepted.state == 'UNKNOWN' and len(provider.effects) == 1
    services = ServiceConnections(SimpleNamespace(db=object()),
                                  adapter_factory=lambda _: adapter)
    context = {'service': 'gmail', 'metadata': deepcopy(historical),
               'adapter_config_digest': services.decorate(historical)['config_digest'],
               'provider_id': accepted.provider_id}

    def call(identity, query, params):
        assert identity['kind'] == 'SERVICE'
        if 'service_connection_reconcile_context' in query:
            assert params[-1] == operation
            return deepcopy(context)
        if 'require_service_connection' in query:
            gates.append(params)
            return None
        raise AssertionError('Unexpected SQL')

    def secret(identity, connection, revision, *, reconciliation_operation=None):
        assert connection == historical['connection_id']
        decryptions.append((str(revision), reconciliation_operation))
        return deepcopy(credentials[str(revision)])

    monkeypatch.setattr(services, '_call', call)
    monkeypatch.setattr(services, '_read', lambda *args: deepcopy(current))
    monkeypatch.setattr(services, 'credentials', secret)
    identity = {'tenant_id': historical['tenant_id'],
                'principal_id': str(uuid4()), 'kind': 'SERVICE'}
    return SimpleNamespace(
        services=services, identity=identity, operation=operation,
        historical=historical, current=current, credentials=credentials,
        context=context, adapter=adapter, provider=provider,
        reads=reads, decryptions=decryptions, gates=gates,
        renewals=renewals, renewal=renewal)


def observe(s):
    return s.services.reconcile(
        s.identity, s.historical['connection_id'], 'gmail.drafts.create',
        MAIL, s.operation, '1')


def test_renewed_same_grant_verifies_original_effect_without_repeating_write(scenario):
    s = scenario
    frozen = deepcopy(s.context)
    result = observe(s)
    assert result.state == 'VERIFIED' and result.evidence['content_verified']
    assert result.evidence['historical_connection_revision'] == '1'
    assert result.evidence['credential_revision_used'] == '3'
    assert s.decryptions == [('1', s.operation), ('3', None)]
    assert s.reads[-1] == 'Bearer renewed-fixture-token'
    assert len(s.gates) == 1 and len(s.provider.effects) == 1
    assert s.context == frozen
    assert not any(method != 'POST' for method, _, _ in s.provider.effects)
    for credential in s.credentials.values():
        for secret in credential.values():
            assert secret not in json.dumps(result.evidence)


@pytest.mark.parametrize('field,value', [
    ('tenant_id', 'other-tenant'), ('connection_id', 'other-connection'),
    ('owner_id', 'other-owner'), ('service', 'google_calendar'),
    ('account', {'id': 'different@example.test'}),
    ('state', 'REVOKED'), ('state', 'DISCONNECTED'),
    ('health', 'REFRESH_UNCERTAIN'), ('health', 'FAILED'),
    ('scopes', ['https://www.googleapis.com/auth/gmail.modify']),
    ('revision', '1'), ('revision', '0'),
])
def test_changed_identity_grant_or_health_cannot_borrow_new_credentials(scenario, field, value):
    s = scenario
    s.current[field] = value
    result = observe(s)
    assert result.state == 'UNKNOWN'
    assert s.decryptions == [('1', s.operation)]
    assert len(s.provider.effects) == 1
    assert result.evidence['credential_revision_used'] == '1'


@pytest.mark.parametrize('field,value', [
    ('client_id', 'other-client'), ('refresh_token', 'different-grant'),
    ('refresh_token', None), ('client_id', None),
])
def test_reconnection_without_grant_continuity_remains_unknown(scenario, field, value):
    s = scenario
    if value is None:
        s.credentials['3'].pop(field)
    else:
        s.credentials['3'][field] = value
    result = observe(s)
    assert result.state == 'UNKNOWN'
    assert result.evidence['credential_revision_used'] == '1'
    assert s.reads[-1] == 'Bearer secret-provider-token'
    assert len(s.provider.effects) == 1


@pytest.mark.parametrize('field', ['client_id', 'refresh_token'])
def test_missing_historical_grant_proof_does_not_decrypt_current(scenario, field):
    s = scenario
    s.credentials['1'].pop(field)
    result = observe(s)
    assert result.state == 'UNKNOWN'
    assert s.decryptions == [('1', s.operation)]


@pytest.mark.parametrize('change', ['action', 'recipient', 'account'])
def test_current_resource_and_action_denials_cannot_supply_renewed_credentials(scenario, change):
    s = scenario
    if change == 'action':
        s.current['restrictions']['actions'] = []
    else:
        field = 'recipients' if change == 'recipient' else 'accounts'
        s.current['restrictions']['resources'][field] = ['other@example.test']
    assert observe(s).state == 'UNKNOWN'
    assert s.decryptions == [('1', s.operation)]
    assert len(s.provider.effects) == 1


def test_concurrent_revision_change_fails_closed_before_new_secret(scenario, monkeypatch):
    s = scenario

    def conflict(*args, **kwargs):
        raise KernelError('CONNECTION_VERSION_CHANGED')

    monkeypatch.setattr(s.services, 'preflight', conflict)
    assert observe(s).state == 'UNKNOWN'
    assert s.decryptions == [('1', s.operation)]
    assert len(s.provider.effects) == 1


def test_changed_content_is_not_verified_with_a_renewed_token(scenario):
    s = scenario
    s.provider.messages[s.context['provider_id']]['message']['raw'] = (
        s.adapter._mail({**MAIL, 'body': 'Changed after approval'}, s.operation))
    assert observe(s).state == 'UNKNOWN'
    assert len(s.provider.effects) == 1


def test_draft_attribution_is_the_receipt_draft_id_plus_exact_content(scenario):
    """Gmail replaces a stored draft's Message-ID (live run 2026-10-12), so a
    draft is attributed by the draft ID from the durable receipt, and its
    content must still match the approved arguments exactly."""
    s = scenario
    stored = s.provider.messages[s.context['provider_id']]['message']
    stored['raw'] = s.adapter._mail(MAIL, str(uuid4()))  # Gmail-assigned Message-ID
    assert observe(s).state == 'VERIFIED'
    stored['raw'] = s.adapter._mail({**MAIL, 'subject': MAIL['subject'] + ' (edited)'}, str(uuid4()))
    assert observe(s).state == 'UNKNOWN'
    assert len(s.provider.effects) == 1


def test_changed_verifier_still_blocks_before_either_credential(scenario, monkeypatch):
    s = scenario
    monkeypatch.setattr(s.services, '_adapter_digest', lambda: 'f' * 64)
    with pytest.raises(ContractError, match='APPROVED_ADAPTER_CONFIG_CHANGED'):
        observe(s)
    assert s.decryptions == [] and len(s.provider.effects) == 1


def test_reconciliation_renews_its_own_grant_in_memory_without_mutating_retries(scenario):
    """The historical grant's refresh token renews access for this read only:
    no newer version is decrypted, nothing is persisted, and the original
    write is never repeated. Google's token endpoint receives no task data."""
    s = scenario
    s.renewal['grant'] = True
    s.adapter.refresh = lambda *args: pytest.fail('Reconciliation must not use the persisted refresh route')
    result = observe(s)
    assert result.state == 'VERIFIED' and result.evidence['access_renewed'] is True
    assert result.evidence['credential_revision_used'] == '1'
    assert s.decryptions == [('1', s.operation)] and s.gates == []
    assert s.reads[-1] == 'Bearer renewed-in-memory-token'
    assert len(s.renewals) == 1 and 'Authorization' not in s.renewals[0]['headers']
    assert b'grant_type=refresh_token' in s.renewals[0]['body'] and b'Exact' not in s.renewals[0]['body']
    assert all(call['method'] == 'GET' for call in s.provider.calls[1:])
    assert len(s.provider.effects) == 1
    for secret in ('renewed-in-memory-token', 'fixture-grant', 'fixture-client-secret'):
        assert secret not in json.dumps(result.evidence)
    # The renewed token is reused from memory for the next read of the same grant.
    assert observe(s).state == 'VERIFIED' and len(s.renewals) == 1


def test_refused_renewal_falls_back_without_mutating_retries(scenario):
    s = scenario
    s.adapter.refresh = lambda *args: pytest.fail('Reconciliation must not use the persisted refresh route')
    result = observe(s)
    assert result.state == 'VERIFIED' and result.evidence['access_renewed'] is False
    assert len(s.renewals) == 1
    assert all(call['method'] == 'GET' for call in s.provider.calls[1:])
    assert len(s.provider.effects) == 1
