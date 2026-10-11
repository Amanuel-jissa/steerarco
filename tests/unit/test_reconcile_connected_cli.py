"""The operator CLI cannot select another root, retry writes or disclose errors."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from steerarco.contracts import ContractError

ROOT = str(uuid4())
OP = str(uuid4())
TENANT = str(uuid4())
PRINCIPAL = str(uuid4())
CONNECTION = str(uuid4())


@pytest.fixture
def cli(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        'reconcile_connected_cli', Path(__file__).resolve().parents[2] / 'scripts/reconcile-connected.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv('STEERARCO_MODE', 'live-tenant')
    monkeypatch.setenv('STEERARCO_CONNECTED_SERVICE_ACTORS', json.dumps({TENANT: PRINCIPAL}))
    monkeypatch.setenv('STEERARCO_CONNECTED_BROKER_DSN', 'fixture-only-dsn')
    state = SimpleNamespace(root=ROOT, state='OUTCOME_UNKNOWN', calls=[], constructors=0,
                            lease_expired=True, recoveries=[])
    class DB:
        def read_index(self, tenant, principal, kind, operation):
            assert (tenant, principal, kind, operation) == (TENANT, PRINCIPAL, 'operation', OP)
            return [{'root_id': state.root}]
        def snapshot(self, tenant, principal, root):
            return {'operations': [{'operation_id': OP, 'state': state.state,
                    'manifest': {'schema_version': 'steerarco.connected_action/1',
                                 'connection_id': CONNECTION, 'connection_revision': '1',
                                 'action': 'gmail.drafts.create', 'arguments': {}}}], 'receipts': []}
    class Broker:
        def __init__(self, *args):
            state.constructors += 1
        def recover_expired(self, identity):
            state.recoveries.append(identity)
            if state.state == 'ATTEMPT_STARTED' and state.lease_expired:
                state.state = 'OUTCOME_UNKNOWN'
        def reconcile(self, identity, operation, key):
            state.calls.append((identity, operation, key))
            return {'state': 'OUTCOME_UNKNOWN'}
    class Connections:
        def __init__(self, app, **kwargs):
            pass
        def _read(self, identity, kind, connection):
            return {'revision': '3', 'account': {'id': 'designated@example.test'},
                    'state': 'ACTIVE', 'health': 'HEALTHY'}
        def _call(self, *args):
            return {'metadata': {}, 'adapter_config_digest': 'fixture-digest'}
        def decorate(self, metadata):
            return {'config_digest': 'fixture-digest'}
        def credentials(self, *args, **kwargs):
            return {'access_token': 'fixture-token'}
        def _reconciliation_credentials(self, *args):
            return {'access_token': 'renewed-fixture-token'}, '3'
    monkeypatch.setattr(module, 'Database', lambda _: DB())
    monkeypatch.setattr(module, 'ConnectedBroker', Broker)
    monkeypatch.setattr(module, 'ServiceConnections', Connections)
    monkeypatch.setattr(module, 'HTTPStore', lambda: object())
    return module, state


def test_one_bound_observation_and_no_write_retry(cli):
    module, state = cli
    result = module.reconcile(ROOT, OP, 'one-observation')
    assert result['state'] == 'OUTCOME_UNKNOWN'
    assert len(state.calls) == 1
    identity, operation, key = state.calls[0]
    assert identity == {'tenant_id': TENANT, 'principal_id': PRINCIPAL, 'kind': 'SERVICE'}
    assert operation == OP and key == 'one-observation'


def test_inspection_has_no_broker_or_provider_call(cli):
    module, state = cli
    result = module.reconcile(ROOT, OP, inspect=True)
    assert result['connection_id'] == CONNECTION
    assert result['historical_connection_revision'] == '1'
    assert result['current_connection_revision'] == '3'
    assert not result['observation_requested']
    assert result['approved_verifier_matches']
    assert result['newer_same_grant_credential_available']
    assert result['credential_revision_available'] == '3'
    assert 'fixture-token' not in json.dumps(result)
    assert not state.calls and state.constructors == 0


def test_already_verified_operation_does_not_observe_again(cli):
    module, state = cli
    state.state = 'SUCCEEDED'
    assert not module.reconcile(ROOT, OP, 'same-key')['observation_requested']
    assert not state.calls and state.constructors == 0


@pytest.mark.parametrize('state_name', ['PROPOSED', 'DISPATCH_COMMITTED', 'FAILED_NO_EFFECT'])
def test_cli_cannot_dispatch_or_resurrect_other_states(cli, state_name):
    module, state = cli
    state.state = state_name
    with pytest.raises(ContractError, match='EXPECTED_OUTCOME_UNKNOWN'):
        module.reconcile(ROOT, OP, 'blocked-state')
    assert not state.calls and state.constructors == 0


def test_wrong_root_does_not_admit_observation(cli):
    module, state = cli
    with pytest.raises(ContractError, match='ROOT_OPERATION_MISMATCH'):
        module.reconcile(str(uuid4()), OP, 'wrong-root')
    assert not state.calls and state.constructors == 0


def test_unconfigured_tenant_cannot_use_broker_identity(cli):
    module, state = cli
    with pytest.raises(ContractError, match='TENANT_NOT_CONFIGURED'):
        module.reconcile(ROOT, OP, 'wrong-tenant', str(uuid4()))
    assert not state.calls and state.constructors == 0


def test_fixture_mode_cannot_run_live_reconciliation(cli, monkeypatch):
    module, state = cli
    monkeypatch.setenv('STEERARCO_MODE', 'local-fixture')
    with pytest.raises(ContractError, match='LIVE_TENANT_REQUIRED'):
        module.reconcile(ROOT, OP, 'fixture')
    assert not state.calls and state.constructors == 0


def test_unexpected_error_never_prints_dsn_or_tokens(cli, monkeypatch, capsys):
    module, state = cli
    def fail(*args, **kwargs):
        raise RuntimeError('SECRET-token postgresql://SECRET-password@host')
    monkeypatch.setattr(module, 'reconcile', fail)
    assert module.main(['--root', ROOT, '--operation', OP, '--key', 'safe-error']) == 1
    output = capsys.readouterr().out
    assert 'RuntimeError' in output
    assert 'SECRET' not in output and 'postgresql' not in output


def test_diagnostic_flags_do_not_dump_mail_or_credentials(cli):
    from steerarco.services.adapters import GmailAdapter
    from tests.unit.test_service_adapters import MAIL
    module, state = cli
    raw = GmailAdapter()._mail(MAIL, OP)
    data = {'id': 'trusted-draft', 'message': {'raw': raw}}
    flags = module.gmail_checks(data, MAIL, OP, 'trusted-draft')
    assert all(flags.values())
    assert MAIL['subject'] not in json.dumps(flags)
    assert MAIL['body'] not in json.dumps(flags)
    changed = {**MAIL, 'body': 'Different content'}
    data['message']['raw'] = GmailAdapter()._mail(changed, OP)
    assert not module.gmail_checks(data, MAIL, OP, 'trusted-draft')['body_matches']


def test_orphaned_attempt_is_recovered_before_one_bounded_observation(cli):
    module, state = cli
    state.state = 'ATTEMPT_STARTED'
    result = module.reconcile(ROOT, OP, 'orphaned-attempt')
    assert state.recoveries == [{'tenant_id': TENANT, 'principal_id': PRINCIPAL, 'kind': 'SERVICE'}]
    assert result['observation_requested'] and len(state.calls) == 1


def test_live_attempt_lease_is_not_observed(cli):
    module, state = cli
    state.state, state.lease_expired = 'ATTEMPT_STARTED', False
    with pytest.raises(ContractError, match='ATTEMPT_LEASE_ACTIVE'):
        module.reconcile(ROOT, OP, 'live-lease')
    assert not state.calls
