"""The from-scratch draft-and-send test, end to end, the way docs/FRESH_START.md runs it.

Every operator step uses the same server routes the dashboard buttons call;
Codex uses the real stdio MCP bridge without any root binding or restart.
Gmail and Google's token endpoint are simulated (MemoryProvider); identities
are local. This proves wiring and governance, not live Google or Codex.
"""
from email import policy as email_policy
from email.parser import BytesParser
import base64
import json
from copy import deepcopy
from uuid import uuid4

import jsonschema
import pytest

from steerarco.contracts import ContractError
from tests.integration.test_codex_gmail_draft_walkthrough import Bridge, ME, pair_codex, walkthrough  # noqa: F401
from tests.integration.test_recovery import env, ledger, rows  # noqa: F401
from tests.unit.test_service_adapters import response

GRANT = {'access_token': 'stored-token-expires-in-an-hour', 'refresh_token': 'fixture-refresh-grant',
         'client_id': 'fixture-client.apps.googleusercontent.com', 'client_secret': 'fixture-client-secret'}
RENEWED = 'renewed-in-memory-token'


def operator_setup(w):
    """Dashboard: Install package, connect Gmail (drafts + send), pair Codex, fill and save rules."""
    app, human = w.app, w.human
    available = app.governed.read(human, '/agent/packages/available')['packages']
    package = next(p for p in available if p['name'] == 'service_workflow')
    app.governed.mutate(human, '/agent/packages/install', str(uuid4()), {k: package[k] for k in ('name', 'version', 'digest')})
    connection = app.services.mutate(human, '/connections', str(uuid4()), {
        'service': 'gmail', 'credential': deepcopy(GRANT), 'designated_test': True,
        'restrictions': {'actions': ['gmail.drafts.create', 'gmail.messages.send'],
                         'resources': {'accounts': [ME], 'recipients': [ME]}}})
    agent_id, credential = pair_codex(w)
    suggestion = app.read(human, '/policies/suggestion/' + agent_id + '/' + connection['connection_id'])
    spec = json.loads((__import__('pathlib').Path(__file__).resolve().parents[2] / 'contracts/live-integration-openapi.json').read_text())
    jsonschema.Draft202012Validator({'$ref': '#/components/schemas/PolicySuggestion', 'components': spec['components']}).validate(suggestion)
    policy = suggestion['policy']
    assert policy['agents'] == [agent_id] and policy['connections'] == [connection['connection_id']]
    assert policy['actions'] == ['gmail.drafts.create', 'gmail.messages.send', 'task.observe']
    assert policy['permissions'] == ['read', 'send', 'write'] and policy['recipients'] == [ME]
    assert policy['budgets']['send_ops'] == '1' and policy['destinations'] == ['https://gmail.googleapis.com']
    app.scope_rules.mutate(human, '/policies', str(uuid4()), {'expected_revision': suggestion['replaces_revision'], 'policy': policy})
    return connection, agent_id, credential


def renewing_transport(w):
    """Google's token endpoint grants in-memory renewal. Once `clock['expired']`
    is set (an hour after connecting), Gmail rejects the stored access token."""
    adapter = w.app.services.adapter('gmail')
    original, renewals, clock = adapter.transport, [], {'expired': False}

    def transport(method, url, headers, body, timeout, max_bytes):
        if url == 'https://oauth2.googleapis.com/token':
            renewals.append(method)
            return response({'access_token': RENEWED, 'expires_in': 3599, 'token_type': 'Bearer'})
        if 'oauth2.googleapis.com/tokeninfo' in url:
            return response({'aud': GRANT['client_id'], 'scope': 'https://www.googleapis.com/auth/gmail.readonly '
                                                                 'https://www.googleapis.com/auth/gmail.compose'})
        if clock['expired'] and '/gmail/' in url and headers.get('Authorization') == 'Bearer ' + GRANT['access_token']:
            return response(status=401)
        return original(method, url, {**headers, 'Authorization': 'Bearer secret-provider-token'}, body, timeout, max_bytes)
    adapter.transport = transport
    return renewals, clock


def propose(bridge, action, subject):
    state, context = bridge.call('steerarco_context', {})
    assert state == 'OK' and context['ready'], context
    [entry] = context['connections']
    envelope = deepcopy(entry['envelope_template'])
    envelope['payload']['intents'] = [{'action': action, 'arguments': {
        'recipients': [entry['designated_recipients'][0]], 'subject': subject,
        'body': 'Hello,\n\nCreated by Codex through SteerArco.\nApproved before it reached Gmail.\n'}}]
    state, proposal = bridge.call('steerarco_propose_task', {'envelope': envelope})
    assert state == 'OK', proposal
    # Repeating the identical proposal (an agent retry) creates no duplicate.
    assert bridge.call('steerarco_propose_task', {'envelope': envelope})[1]['proposal_id'] == proposal['proposal_id']
    return proposal['proposal_id']


def accept_and_confirm(w, proposal_id):
    """Dashboard: the proposal appears in the waiting list; Accept, then Confirm."""
    app, human = w.app, w.human
    listed = app.governed.read(human, '/agent/proposals')['proposals']
    waiting = next(item for item in listed if item['proposal_id'] == proposal_id)
    assert waiting['state'] == 'WAITING_REVIEW' and waiting['proposer_name'] == 'Codex on MacBook Air'
    assert waiting['recipients'] == [ME]
    inspected = app.governed.read(human, '/agent/proposals/' + proposal_id)
    accepted = app.governed.mutate(human, '/agent/proposals/' + proposal_id + '/accept', str(uuid4()),
                                   {'envelope_digest': inspected['envelope_digest']})
    root = accepted['root_id']
    app.governed.mutate(human, '/agent/tasks/' + root + '/confirm', str(uuid4()), {
        'schema_version': 'steerarco.command/1', 'expected_revision': '1', 'binding_digest': accepted['contract_digest'],
        'challenge': accepted['confirmation_challenge'], 'parameters': {'draft_digest': accepted['contract_digest']}})
    assert next(item for item in app.governed.read(human, '/agent/proposals')['proposals']
                if item['proposal_id'] == proposal_id)['root_id'] == root
    return root


def approve(w, root):
    review = w.app.governed.read(w.human, '/agent/tasks/' + root + '/review')
    w.app.governed.mutate(w.human, '/agent/tasks/' + root + '/approve', str(uuid4()), {'reviews': [
        {k: r[k] for k in ('operation_id', 'binding_digest', 'challenge')} for r in review['reviews']]})
    return review


def message(w, key):
    stored = w.gmail.messages[key]
    raw = stored['message']['raw'] if 'message' in stored else stored['raw']
    return BytesParser(policy=email_policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))


def test_fresh_start_draft_then_send_without_binding_restarts_or_manual_ids(walkthrough):
    w, app, human = walkthrough, walkthrough.app, walkthrough.human
    renewals, clock = renewing_transport(w)
    connection, agent_id, credential = operator_setup(w)
    clock['expired'] = True
    codex = Bridge(credential)
    try:
        # ---- Draft: Codex proposes, prepares and dispatches with the root_id it was given.
        proposal_id = propose(codex, 'gmail.drafts.create', 'SteerArco fresh start draft')
        assert codex.call('steerarco_proposal', {'proposal_id': proposal_id})[1]['state'] == 'WAITING_REVIEW'
        assert codex.call('steerarco_status', {'root_id': str(uuid4())})[0] == 'ERROR'
        root = accept_and_confirm(w, proposal_id)
        bound = codex.call('steerarco_proposal', {'proposal_id': proposal_id})[1]
        assert bound['state'] == 'BOUND' and bound['root_id'] == root
        assert codex.call('steerarco_status', {'root_id': root})[1]['lifecycle'] == 'CONFIRMED'
        state, prepared = codex.call('steerarco_submit_action', {'root_id': root, 'action': 'service_workflow.prepare', 'arguments': {}})
        assert state == 'OK' and prepared['workflow_status'] == 'WAITING_REVIEW' and w.gmail.effects == []
        state, early = codex.call('steerarco_submit_action', {'root_id': root, 'action': 'service_workflow.dispatch', 'arguments': {}})
        assert state == 'OK' and early['status'] == 'WAITING_REVIEW' and w.gmail.effects == []
        review = approve(w, root)
        assert [r['action'] for r in review['reviews']] == ['gmail.drafts.create']
        state, done = codex.call('steerarco_submit_action', {'root_id': root, 'action': 'service_workflow.dispatch', 'arguments': {}})
        assert state == 'OK' and done['workflow_status'] == 'SUCCEEDED', done
        assert [path for _, path, _ in w.gmail.effects] == ['/gmail/v1/users/me/drafts']
        draft = message(w, 'draft1')
        assert draft['To'] == ME and draft['Subject'] == 'SteerArco fresh start draft'

        # ---- Send: Codex proposes; the operator does everything else from the dashboard.
        send_proposal = propose(codex, 'gmail.messages.send', 'SteerArco fresh start send')
        send_root = accept_and_confirm(w, send_proposal)
        prepared = app.governed.mutate(human, '/agent/tasks/' + send_root + '/prepare', str(uuid4()), {})
        assert prepared['workflow_status'] == 'WAITING_REVIEW' and len(w.gmail.effects) == 1
        approve(w, send_root)
        sent = app.governed.mutate(human, '/agent/tasks/' + send_root + '/segments', str(uuid4()), {
            'schema_version': 'steerarco.action_proposal/1', 'action': 'service_workflow.dispatch', 'arguments': {}})
        assert sent['workflow_status'] == 'SUCCEEDED', sent
        assert [path for _, path, _ in w.gmail.effects] == ['/gmail/v1/users/me/drafts', '/gmail/v1/users/me/messages/send']
        assert message(w, 'msg1')['Subject'] == 'SteerArco fresh start send'
        assert codex.call('steerarco_status', {'root_id': send_root})[1]['status'] == 'SUCCEEDED'
        # A finished task accepts nothing more; nothing is sent twice.
        state, code = codex.call('steerarco_submit_action', {'root_id': send_root, 'action': 'service_workflow.dispatch', 'arguments': {}})
        assert (state, code) == ('ERROR', 'POLICY_DENIED') and 'finished' in codex.last_error
        assert len(w.gmail.effects) == 2
    finally:
        codex.close()

    # Google access was renewed in memory once; the connection never changed revision.
    assert renewals == ['POST']
    assert app.services.read(human, '/connections/' + connection['connection_id'])['revision'] == '1'
    snapshot = app.snapshot(human, send_root)
    receipt = snapshot['receipts'][0]['evidence']
    assert receipt['provider_outcome'] == 'VERIFIED' and receipt['provider_receipt'] == 'accepted'
    scope = snapshot['roots'][0]['root_scope_id']
    assert ledger(w.env, scope, 'send_ops')['spent'] == 1 and ledger(w.env, scope, 'send_ops')['held'] == 0


def test_another_agent_cannot_use_a_root_it_did_not_propose(walkthrough):
    w = walkthrough
    renewing_transport(w)
    _, _, credential = operator_setup(w)
    codex = Bridge(credential)
    try:
        root = accept_and_confirm(w, propose(codex, 'gmail.drafts.create', 'Owned by the first agent'))
    finally:
        codex.close()
    _, other_credential = pair_codex(w)
    other = Bridge(other_credential)
    try:
        for name, arguments in (('steerarco_status', {'root_id': root}), ('steerarco_observations', {'root_id': root}),
                                ('steerarco_submit_action', {'root_id': root, 'action': 'service_workflow.prepare', 'arguments': {}})):
            state, code = other.call(name, arguments)
            assert state == 'ERROR' and code in ('POLICY_DENIED', 'SCOPE_DENIED'), (name, code)
        # The second agent is not in the published rules, and its context says so.
        context = other.call('steerarco_context', {})[1]
        assert not context['ready'] and context['blocking'] == ['AGENT_NOT_IN_SCOPE_RULES']
    finally:
        other.close()
    assert w.gmail.effects == []


def test_agent_context_and_proposal_list_are_role_checked(walkthrough):
    w, app, human = walkthrough, walkthrough.app, walkthrough.human
    renewing_transport(w)
    _, agent_id, credential = operator_setup(w)
    preview = app.read(human, '/agent/context/' + agent_id)
    assert preview['ready'] and preview['agent_id'] == agent_id
    with pytest.raises(ContractError, match='AGENT_IDENTITY_REQUIRED'):
        app.read(human, '/agent/context')
    codex = Bridge(credential)
    try:
        # Agents cannot list other proposals, preview other agents or draft rules.
        identity = app.enrollment.authenticate(json.loads(credential.read_text())['token'])
        for path in ('/agent/proposals', '/agent/context/' + agent_id, '/policies/suggestion/' + agent_id + '/' + str(uuid4())):
            with pytest.raises(Exception, match='HUMAN_APPROVAL_REQUIRED|POLICY_DENIED'):
                app.read(identity, path)
        assert codex.call('steerarco_context', {})[1]['connections'][0]['permitted_actions'] == ['gmail.drafts.create', 'gmail.messages.send']
        # Anchors are two opaque IDs for the listed agent only; never a mailbox.
        anchors = app.db.scope_anchors(identity['tenant_id'], identity['principal_id'])
        assert anchors == [{'client_id': w.client, 'contact_id': w.contact}]
        unlisted_id, _ = pair_codex(w)
        assert app.db.scope_anchors(identity['tenant_id'], unlisted_id) == []
    finally:
        codex.close()
    assert rows(w.env, "SELECT count(*) AS n FROM steerarco.agent_task_proposals WHERE tenant_id=%s",
                (human['tenant_id'],))[0]['n'] == 0
