"""Actual local HTTP/SDK, PostgreSQL kernel and injected effects; NOT live."""
from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest

from steerarco.agents.client import GovernedClient, JSONHTTP
from steerarco.agents.onboard import private_write
from steerarco.api import Handler
from steerarco.contracts import ContractError
from steerarco.domains import issue_triage, service_workflow, package_digest
from tests.integration.test_recovery import env
from tests.integration.test_connected_execution import setup

SPEC = importlib.util.spec_from_file_location('integration_live_smoke', Path(__file__).resolve().parents[2]/'scripts/live-smoke.py')
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


def serve(app, human):
    def operator(token):
        if token != 'injected-independent-human-jwt':
            raise ContractError('UNAUTHENTICATED')
        return human
    # Signature validation has separate real JWT tests. This transport fixture
    # isolates HTTP orchestration while retaining real enrollment/kernel gates.
    app.authentication = SimpleNamespace(authenticate=operator)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.app = app
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, 'http://127.0.0.1:'+str(server.server_port)


def configuration(app, human, agent, old_root, connection, url, service_name, choice):
    contract = app.root(human, old_root)[0]['contract']
    implementation = issue_triage if service_name == 'github' else service_workflow
    content = ({'title': 'Designated smoke issue café', 'body': 'Exact approved test body'} if service_name == 'github'
               else {'subject': 'Designated draft café', 'body': 'Explicit draft; no delivery requested.'} if service_name == 'gmail'
               else {'title': 'Designated test meeting', 'description': 'No invitations', 'start': '2026-10-10T10:00:00Z', 'end': '2026-10-10T10:15:00Z'})
    if choice == 'github_read':
        content = {}
    return smoke.validate_config({'schema_version': smoke.SCHEMA, 'server_url': url,
        'tenant_id': human['tenant_id'], 'agent_id': agent['principal_id'], 'client_id': contract['client_id'],
        'contact_id': contract['contact_id'], 'connection_id': connection['connection_id'], 'connection_revision': connection['revision'],
        'package': {'name': implementation.manifest()['name'], 'version': '1', 'digest': package_digest(implementation.manifest())},
        'service': service_name, 'smoke': choice, 'designated_test': True, 'allow_gmail_send': choice == 'gmail_send',
        'resources': {'repository': 'designated/test'} if service_name == 'github' else {'recipients': ['designated@example.test']} if service_name == 'gmail' else {'calendar_id': 'designated@example.test'},
        'content': content})


def confirm_independently(operator, proposal_id):
    proposal = operator.request('GET', '/agent/proposals/'+proposal_id)
    accepted = operator.request('POST', '/agent/proposals/'+proposal_id+'/accept', {'envelope_digest': proposal['envelope_digest']}, key=str(uuid4()))
    operator.request('POST', '/agent/tasks/'+accepted['root_id']+'/confirm', {
        'schema_version': 'steerarco.command/1', 'expected_revision': '1', 'binding_digest': accepted['contract_digest'],
        'challenge': accepted['confirmation_challenge'], 'parameters': {'draft_digest': accepted['contract_digest']}}, key=str(uuid4()))


@pytest.mark.parametrize('service_name,choice,effects', [('github', 'github_create', 1), ('github', 'github_read', 0),
    ('gmail', 'gmail_draft', 1), ('gmail', 'gmail_send', 1), ('google_calendar', 'calendar_create', 1)])
def test_smoke_actual_kernel_http_exact_approval_receipts_and_ancestor_debits(env, tmp_path, capsys, service_name, choice, effects):
    app, human, agent, _, old_root, _, provider, connection, _ = setup(env, service_name=service_name)
    server, thread, url = serve(app, human)
    try:
        config = configuration(app, human, agent, old_root, connection, url, service_name, choice)
        state = smoke.new_state(config)
        credential = tmp_path/'credential.json'
        private_write(credential, json.dumps({'kind': 'AGENT', 'tenant_id': human['tenant_id'], 'agent_id': agent['principal_id'],
            'token': app.test_agent_token, 'server_url': url}).encode())
        private_write(tmp_path/'config.json', json.dumps(config).encode())
        state_file = tmp_path/'state.json'
        # Exercise the public CLI's exact protected enrollment-record format.
        assert smoke.main(['prepare', '--state', str(state_file), '--config', str(tmp_path/'config.json'), '--agent-credential-file', str(credential)]) == 0
        output = capsys.readouterr().out
        assert app.test_agent_token not in output and 'injected-independent-human-jwt' not in output
        state = smoke.read_object(state_file, protected=True)
        assert state['phase'] == 'WAITING_TASK_CONFIRMATION' and provider.effects == []
        operator = JSONHTTP(url+'/v1', 'injected-independent-human-jwt')
        confirm_independently(operator, state['proposal_id'])
        sdk = GovernedClient(url, app.test_agent_token)
        sdk.identity_http = JSONHTTP(url+'/v1', app.test_agent_token)
        runner = smoke.SmokeRun(state, sdk, operator, lambda value: private_write(state_file, json.dumps(value).encode()),
                                input_fn=lambda _: 'APPROVE '+state['review_digest'], display=lambda _: None)
        prepared = runner.prepare()
        assert prepared['status'] == 'WAITING_EXACT_REVIEW' and provider.effects == []
        result = runner.execute()
        assert result['status'] == 'SMOKE_VERIFIED' and result['verified_ancestor_accounting'] is True
        assert len(provider.effects) == effects
        snapshot = app.snapshot(human, state['root_id'])
        count = 2 if choice == 'github_create' else 1
        assert len(snapshot['operations']) == len(snapshot['attempts']) == len(snapshot['receipts']) == count
        assert len(result['ancestor_accounting']) >= 2
        for ancestor in result['ancestor_accounting'].values():
            assert int(ancestor['attempt_calls']['spent']) >= count
            assert int(ancestor['app_egress_bytes']['spent']) > 0
            assert all(row['held'] == '0' for row in ancestor.values())
        assert runner.execute()['status'] == runner.inspect()['status'] == 'SMOKE_VERIFIED'
        assert len(provider.effects) == effects and len(app.snapshot(human, state['root_id'])['attempts']) == count
        if service_name == 'gmail':
            assert result['gmail_delivery_verified'] is False
        if service_name == 'google_calendar':
            assert all('sendUpdates=none' in call['url'] for call in provider.calls if call['method'] == 'POST')
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)


def test_smoke_possible_commit_stops_with_durable_hold_and_no_repeat(env, tmp_path):
    app, human, agent, _, old_root, _, provider, connection, _ = setup(env)
    server, thread, url = serve(app, human)
    try:
        state = smoke.new_state(configuration(app, human, agent, old_root, connection, url, 'github', 'github_create'))
        sdk = GovernedClient(url, app.test_agent_token)
        sdk.identity_http = JSONHTTP(url+'/v1', app.test_agent_token)
        operator = JSONHTTP(url+'/v1', 'injected-independent-human-jwt')
        runner = smoke.SmokeRun(state, sdk, operator, lambda value: private_write(tmp_path/'state.json', json.dumps(value).encode()),
                                input_fn=lambda _: 'APPROVE '+state['review_digest'], display=lambda _: None)
        runner.prepare(); confirm_independently(operator, state['proposal_id']); runner.prepare()
        provider.lose_after_commit = True
        result = runner.execute()
        assert result['status'] == 'UNCERTAIN' and len(provider.effects) == 1
        assert any(row['write_ops']['held'] == '1' for row in result['ancestor_accounting'].values())
        snapshot = app.snapshot(human, state['root_id'])
        assert any(operation['state'] == 'OUTCOME_UNKNOWN' and operation['manifest']['action'] == 'github.issues.create' for operation in snapshot['operations'])
        assert runner.execute()['status'] == 'UNCERTAIN'
        assert len(provider.effects) == 1 and len(app.snapshot(human, state['root_id'])['attempts']) == len(snapshot['attempts'])
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=2)
