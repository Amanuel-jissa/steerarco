"""The documented Codex Gmail-draft walkthrough, end to end, through the real stdio MCP bridge.

Gmail is a simulated transport (MemoryProvider); identities are local. This
checks that the guide's exact policy, envelope, action names and approval order
work with the kernel. It is not live Gmail, Codex or Google qualification.
"""
from email import policy as email_policy
from email.parser import BytesParser
import base64
from email import policy as email_policy
from email.parser import BytesParser
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
import pytest

from steerarco.api import Application, Handler
from steerarco.connected_execution import ConnectedBroker
from steerarco.database import Database
from steerarco.scope_rules import ScopeRules
from steerarco.services.adapters import adapter_for
from steerarco.services.connections import ServiceConnections
from tests.integration.test_recovery import env, ledger, rows
from tests.unit.test_service_adapters import MemoryProvider, response

ROOT = Path(__file__).resolve().parents[2]
ME = 'designated@example.test'  # The Gmail account's own address (MemoryProvider profile).
SUBJECT = 'SteerArco live test 1'
BODY = ('Hello,\n\nThis draft was created by Codex through SteerArco governance.\n'
        'It was reviewed and approved before it reached Gmail.\n')


class Bridge:
    """The same stdio MCP process Codex launches from its config.toml entry."""
    def __init__(self, credential, root=None):
        command = [sys.executable, '-m', 'steerarco.agents.mcp', '--credential-file', str(credential)]
        if root:
            command += ['--root', root]
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env={**os.environ, 'PYTHONPATH': str(ROOT / 'backend')})
        self.ids = 0
        assert self.rpc('initialize', {'protocolVersion': '2025-06-18'})['serverInfo']['name'] == 'steerarco-governed'

    def rpc(self, method, params):
        self.ids += 1
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': self.ids, 'method': method, 'params': params}).encode() + b'\n')
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())['result']

    def tools(self):
        return sorted(tool['name'] for tool in self.rpc('tools/list', {})['tools'])

    def call(self, name, arguments):
        """('OK', result) or ('ERROR', reason code); the plain-language hint is in .last_error."""
        result = self.rpc('tools/call', {'name': name, 'arguments': arguments})
        text = result['content'][0]['text']
        if result.get('isError'):
            self.last_error = text
            return ('ERROR', text.split(':', 1)[0].split(' (', 1)[0])
        return ('OK', json.loads(text))

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=10)


@pytest.fixture
def walkthrough(env, tmp_path):
    tenant, human_id, service_id, client, contact = [str(uuid4()) for _ in range(5)]
    with psycopg.connect(env['owner']) as conn:
        conn.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)', (tenant,))
        conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,clock_timestamp())',
                     (tenant, Jsonb({'mode': 'injected-test', 'live_connectors': True}), 'b' * 64))
        for principal, kind, role in ((human_id, 'HUMAN', 'owner'), (service_id, 'SERVICE', 'service')):
            conn.execute('INSERT INTO steerarco.memberships VALUES(%s,%s,%s,%s,%s,1,NULL)',
                         (tenant, principal, kind, role, Jsonb({'client_ids': [client], 'send': True})))
        conn.execute('INSERT INTO steerarco.clients VALUES(%s,%s,%s,1)', (tenant, client, 'Designated internal test authority anchor'))
        conn.execute('INSERT INTO steerarco.contacts VALUES(%s,%s,%s,%s,1)', (tenant, client, contact, 'non-destination@invalid.test'))
        # The generated operator-config.json example ceilings.
        for dimension, cap in (('read_calls', 100), ('write_ops', 20), ('send_ops', 10), ('attempt_calls', 100), ('app_egress_bytes', 10485760)):
            conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,%s)', (tenant, dimension, cap))
    human = {'tenant_id': tenant, 'principal_id': human_id, 'kind': 'HUMAN'}
    service = {'tenant_id': tenant, 'principal_id': service_id, 'kind': 'SERVICE'}
    gmail = MemoryProvider()

    def transport(method, url, headers, body, timeout, max_bytes):
        if 'oauth2.googleapis.com/tokeninfo' in url:  # Scopes requested for a drafts-only connection.
            return response({'scope': 'https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.compose'})
        result = gmail(method, url, headers, body, timeout, max_bytes)
        if method == 'GET' and '/drafts/' in url and gmail.effects:
            # Real Gmail replaced the client Message-ID of the stored draft
            # (live run, 2026-10-12); the simulation now does the same.
            data = json.loads(result.body)
            raw = data['message']['raw']
            message = BytesParser(policy=email_policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
            del message['Message-ID']
            message['Message-ID'] = '<CAgmail-assigned@mail.gmail.com>'
            data['message']['raw'] = base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip('=')
            return response(data)
        return result
    adapter = adapter_for('gmail', transport=transport)
    app = Application(env['db'], env['store'], 'test-key', mode='live-tenant', challenge_secret='test-secret',
                      authentication=SimpleNamespace())
    key = base64.b64encode(bytes(range(32))).decode()
    app._services = ServiceConnections(app, adapter_factory=lambda _: adapter, credential_key=key)
    if 'connected_broker_dsn' not in env:
        login, password = 'connected_broker_' + uuid4().hex[:12], uuid4().hex
        with psycopg.connect(env['owner'], autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login), sql.Literal(password)))
            admin.execute(sql.SQL('GRANT steerarco_broker TO {}').format(sql.Identifier(login)))
        env['connected_broker_dsn'] = make_conninfo(**{**conninfo_to_dict(env['owner']), 'user': login, 'password': password})
    broker_app = SimpleNamespace(db=Database(env['connected_broker_dsn']), mode='live-tenant')
    broker = ConnectedBroker(broker_app.db, env['store'],
                             ServiceConnections(broker_app, adapter_factory=lambda _: adapter, credential_key=key),
                             scope_rules=ScopeRules(broker_app))
    app.connected_dispatch = lambda tenant_id, operation: broker.dispatch(service, operation)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.app = app
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(app=app, human=human, client=client, contact=contact, gmail=gmail, tmp=tmp_path,
                              base='http://127.0.0.1:' + str(server.server_port), env=env)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def pair_codex(w):
    """Connected Agents → Create pairing command → approve fingerprint → redeem."""
    issued = w.app.enrollment.mutate(w.human, '/enrollment', str(uuid4()),
                                     {'name': 'Codex on MacBook Air', 'agent_type': 'codex', 'server_url': w.base})
    claim, device = shlex.split(issued['command'])[-1], secrets.token_urlsafe(32)
    pending = w.app.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
    w.app.enrollment.mutate(w.human, '/enrollment/' + issued['enrollment_id'] + '/approve', str(uuid4()),
                            {'device_fingerprint': pending['device_fingerprint'], 'expected_revision': pending['revision']})
    identity = w.app.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
    credential = w.tmp / 'credential.json'
    credential.write_text(json.dumps({**identity, 'server_url': w.base}))
    credential.chmod(0o600)
    return identity['agent_id'], credential


def guide_policy(agent_id, connection_id):
    """Scope & Rules exactly as the guide tells the operator to enter it."""
    return {'schema_version': 'steerarco.scope_rules/1', 'name': 'Codex Gmail draft test',
            'agents': [agent_id], 'connections': [connection_id], 'packages': ['service_workflow'],
            'actions': ['gmail.drafts.create', 'task.observe'], 'accounts': [ME], 'repositories': [],
            'calendars': [], 'document_ids': [], 'recipients': [ME], 'destinations': ['https://gmail.googleapis.com'],
            'permissions': ['read', 'write'],
            'budgets': {'read_calls': '10', 'write_ops': '1', 'send_ops': '0', 'attempt_calls': '6', 'app_egress_bytes': '262144'},
            'valid_from': None, 'valid_until': None, 'deadline': None, 'required_approval': [], 'prohibited_actions': []}


def envelope(digest, w, connection_id, *, action='gmail.drafts.create', recipients=(ME,)):
    return {'schema_version': 'steerarco.task_envelope/1',
            'package': {'name': 'service_workflow', 'version': '1', 'digest': digest},
            'payload': {'schema_version': 'steerarco.service_workflow.task/1', 'client_id': w.client, 'contact_id': w.contact,
                        'connection_id': connection_id, 'connection_revision': '1', 'service': 'gmail',
                        'resources': {'calendars': [], 'recipients': [ME]},
                        'intents': [{'action': action, 'arguments': {'recipients': list(recipients), 'subject': SUBJECT, 'body': BODY}}]}}


def test_codex_gmail_draft_walkthrough_through_the_stdio_bridge(walkthrough):
    w, app, human = walkthrough, walkthrough.app, walkthrough.human
    # Part 4: connect Gmail for drafts only, with one designated recipient.
    connection = app.services.mutate(human, '/connections', str(uuid4()), {
        'service': 'gmail', 'credential': {'access_token': 'secret-provider-token'}, 'designated_test': True,
        'restrictions': {'actions': ['gmail.drafts.create'], 'resources': {'accounts': [ME], 'recipients': [ME]}}})
    connection_id = connection['connection_id']
    assert connection['account']['id'] == ME and 'gmail.drafts.create' in connection['actions']
    # Part 5: pair Codex (the policy needs its agent ID), then publish the rules.
    agent_id, credential = pair_codex(w)
    app.scope_rules.mutate(human, '/policies', str(uuid4()), {'expected_revision': '1', 'policy': guide_policy(agent_id, connection_id)})
    # Part 4: the operator installs the package (the console snippet does exactly this).
    available = app.governed.read(human, '/agent/packages/available')['packages']
    package = next(p for p in available if p['name'] == 'service_workflow')
    app.governed.mutate(human, '/agent/packages/install', str(uuid4()), {k: package[k] for k in ('name', 'version', 'digest')})

    # Part 6a: Codex (no root binding) proposes the task.
    unbound = Bridge(credential)
    try:
        assert unbound.tools() == ['steerarco_context', 'steerarco_observations', 'steerarco_packages', 'steerarco_proposal',
                                   'steerarco_propose_task', 'steerarco_status', 'steerarco_submit_action']
        state, listed = unbound.call('steerarco_packages', {})
        digest = next(p['digest'] for p in listed['packages'] if p['name'] == 'service_workflow')
        assert state == 'OK' and digest == package['digest']
        # Out-of-scope proposals are refused before any human sees them.
        assert unbound.call('steerarco_propose_task', {'envelope': envelope(digest, w, connection_id, recipients=('other@example.test',)),
                                                       'idempotency_key': 'gmail-draft-test-wrong-recipient'}) == ('ERROR', 'RESOURCE_OUTSIDE_CONFIRMED_SCOPE')
        state, proposal = unbound.call('steerarco_propose_task', {'envelope': envelope(digest, w, connection_id),
                                                                  'idempotency_key': 'gmail-draft-test-1'})
        assert state == 'OK', proposal
        assert unbound.call('steerarco_proposal', {'proposal_id': proposal['proposal_id']})[1]['proposal_id'] == proposal['proposal_id']
    finally:
        unbound.close()

    # Part 6b: the operator accepts the exact proposal and confirms the task.
    inspected = app.governed.read(human, '/agent/proposals/' + proposal['proposal_id'])
    accepted = app.governed.mutate(human, '/agent/proposals/' + proposal['proposal_id'] + '/accept', str(uuid4()),
                                   {'envelope_digest': inspected['envelope_digest']})
    root = accepted['root_id']
    app.governed.mutate(human, '/agent/tasks/' + root + '/confirm', str(uuid4()), {
        'schema_version': 'steerarco.command/1', 'expected_revision': '1', 'binding_digest': accepted['contract_digest'],
        'challenge': accepted['confirmation_challenge'], 'parameters': {'draft_digest': accepted['contract_digest']}})

    # Part 6c: the older fixed-root mode (an MCP entry bound with --root) still works.
    bound = Bridge(credential, root)
    try:
        assert bound.tools() == ['steerarco_observations', 'steerarco_status', 'steerarco_submit_action']
        assert bound.call('steerarco_status', {})[1]['lifecycle'] == 'CONFIRMED'
        assert bound.call('steerarco_observations', {})[0] == 'OK'
        # Dispatch before anything is prepared or approved does nothing.
        assert bound.call('steerarco_submit_action', {'action': 'service_workflow.dispatch', 'arguments': {},
                                                      'idempotency_key': 'early-dispatch'})[0] == 'ERROR'
        state, prepared = bound.call('steerarco_submit_action', {'action': 'service_workflow.prepare', 'arguments': {},
                                                                 'idempotency_key': 'prepare-1'})
        assert state == 'OK' and prepared['workflow_status'] == 'WAITING_REVIEW' and w.gmail.effects == []
        state, waiting = bound.call('steerarco_submit_action', {'action': 'service_workflow.dispatch', 'arguments': {},
                                                                'idempotency_key': 'dispatch-before-approval'})
        assert state == 'OK' and waiting['status'] == 'WAITING_REVIEW' and w.gmail.effects == []
        # A send is not a registered action for this confirmed task.
        assert bound.call('steerarco_submit_action', {'action': 'gmail.messages.send', 'arguments': {},
                                                      'idempotency_key': 'try-send'}) == ('ERROR', 'INVALID_ACTION_PROPOSAL')

        # Part 6d: the operator inspects the exact review and approves it.
        review = app.governed.read(human, '/agent/tasks/' + root + '/review')
        assert [r['action'] for r in review['reviews']] == ['gmail.drafts.create']
        assert json.loads(review['reviews'][0]['arguments_canonical_utf8']) == {'recipients': [ME], 'subject': SUBJECT, 'body': BODY}
        app.governed.mutate(human, '/agent/tasks/' + root + '/approve', str(uuid4()), {'reviews': [
            {k: r[k] for k in ('operation_id', 'binding_digest', 'challenge')} for r in review['reviews']]})

        # Part 6e: Codex dispatches; the broker drafts once and verifies the readback.
        state, done = bound.call('steerarco_submit_action', {'action': 'service_workflow.dispatch', 'arguments': {},
                                                             'idempotency_key': 'dispatch-1'})
        assert state == 'OK' and done['status'] == 'SUCCEEDED' and done['workflow_status'] == 'SUCCEEDED', done
        # The finished root accepts no further work; nothing is drafted twice.
        assert bound.call('steerarco_submit_action', {'action': 'service_workflow.dispatch', 'arguments': {},
                                                      'idempotency_key': 'dispatch-2'}) == ('ERROR', 'POLICY_DENIED')
        assert bound.call('steerarco_status', {})[1]['status'] == 'SUCCEEDED'
    finally:
        bound.close()

    # Part 7: exactly one draft with the approved content; nothing sent; ledger as documented.
    assert len(w.gmail.effects) == 1 and w.gmail.effects[0][1].endswith('/drafts')
    raw = w.gmail.messages['draft1']['message']['raw']
    mail = BytesParser(policy=email_policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
    assert mail['To'] == ME and mail['Subject'] == SUBJECT and mail.get_content().replace('\r\n', '\n') == BODY
    snapshot = app.snapshot(human, root)
    receipt = snapshot['receipts'][0]['evidence']
    assert snapshot['operations'][0]['state'] == 'SUCCEEDED'
    assert receipt['provider_outcome'] == 'VERIFIED' and receipt['verified']['delivery_verified'] is False
    scope = snapshot['roots'][0]['root_scope_id']
    assert (ledger(w.env, scope, 'write_ops')['spent'], ledger(w.env, scope, 'write_ops')['held']) == (1, 0)
    assert ledger(w.env, scope, 'send_ops')['spent'] == 0
    assert rows(w.env, 'SELECT count(*) AS n FROM steerarco.attempts WHERE tenant_id=%s', (human['tenant_id'],))[0]['n'] == 1
