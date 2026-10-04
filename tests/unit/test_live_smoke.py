"""Bounded smoke orchestration through actual SDK HTTP request construction."""
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
from urllib.error import URLError
from uuid import uuid4

import pytest

from steerarco.agents.client import GovernedClient, GovernanceError, JSONHTTP

SPEC = importlib.util.spec_from_file_location('steerarco_live_smoke', Path(__file__).resolve().parents[2]/'scripts/live-smoke.py')
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


def config(service='github', choice=None):
    value = {'schema_version': smoke.SCHEMA, 'server_url': 'https://self-hosted.example.test',
             **{k: str(uuid4()) for k in ('tenant_id', 'agent_id', 'client_id', 'contact_id', 'connection_id')},
             'connection_revision': '1', 'package': {'name': 'issue_triage' if service == 'github' else 'service_workflow', 'version': '1', 'digest': 'a'*64},
             'service': service, 'smoke': choice or {'github': 'github_create', 'gmail': 'gmail_draft', 'google_calendar': 'calendar_create'}[service],
             'designated_test': True, 'allow_gmail_send': False,
             'resources': {'repository': 'designated/test'} if service == 'github' else {'recipients': ['designated@example.test']} if service == 'gmail' else {'calendar_id': 'designated@example.test'},
             'content': {'title': 'Explicit smoke title', 'body': 'Explicit bounded test body'} if service == 'github' else {'subject': 'Explicit test draft', 'body': 'No delivery requested.'} if service == 'gmail' else {'title': 'Explicit test meeting', 'description': 'No invitations', 'start': '2026-10-10T10:00:00Z', 'end': '2026-10-10T10:15:00Z'}}
    return smoke.validate_config(value)


class Transport:
    def __init__(self, configuration):
        self.config = configuration
        self.requests = []
        self.proposal_id, self.root = str(uuid4()), str(uuid4())
        self.confirmed = False
        self.prepared = False
        self.approved = False
        self.finished = False
        self.unknown = False
        self.wrong_operator = False
        self.changed_review = False
        self.effects = 0
        self.saved_envelope = None
        self.scope_ids = [str(uuid4()), str(uuid4())]
        self.review = None
        self.records = []

    def make_review(self):
        reviews = []
        for n, item in enumerate(body_intents(self.config)):
            operation = str(uuid4())
            raw = smoke.canonical(item['arguments'])
            request = smoke.adapter_for(self.config['service']).prepare_request(item['action'], item['arguments'], operation).to_dict()
            manifest = {'schema_version': 'steerarco.connected_action/1', 'tenant_id': self.config['tenant_id'], 'root_id': self.root,
                        'connection_id': self.config['connection_id'], 'connection_revision': '1', 'action': item['action'],
                        'arguments': item['arguments'], 'provider_request': request, 'policy_binding': {'revision': '1'}}
            binding = {'mode': 'FORWARD', 'reconciles_operation_id': None, 'tenant_id': self.config['tenant_id'], 'root_id': self.root,
                       'scope_id': self.scope_ids[0], 'operation_id': operation, 'effect_slot': 'connected-'+str(n), 'generation': '1',
                       'node_id': str(uuid4()), 'action': {'name': item['action'], 'version': '1', 'digest': 'a'*64},
                       'contract_revision': '1', 'plan_revision': '1', 'policy_epoch': '1',
                       'manifest_digest': smoke.semantic_digest('connected-manifest', manifest), 'request_digest': smoke.request_commitment(manifest, raw),
                       'payload': {'blob_id': str(uuid4()), 'storage_generation': str(uuid4()), 'sha256': smoke.hash_record(item['arguments']), 'byte_length': str(len(raw)), 'media_type': 'application/json'},
                       'adapter_config_digest': 'b'*64, 'provider_key': 'sa1-'+operation}
            digest = smoke.semantic_digest('operation-binding', binding)
            self.records.append({'operation_id': operation, 'binding_digest': digest, 'binding': binding, 'manifest': manifest, 'request_digest': binding['request_digest']})
            reviews.append({'operation_id': operation, 'binding_digest': digest, 'challenge': 'server-challenge-'+str(n),
                            'action': item['action'], 'arguments': item['arguments'], 'connection_id': self.config['connection_id'], 'connection_revision': '1',
                            'operation_binding': binding, 'provider_request': request, 'policy_binding': manifest['policy_binding'],
                            'sha256': binding['payload']['sha256'], 'payload_byte_length': str(len(raw)), 'arguments_canonical_utf8': raw.decode()})
        self.review = {'root_id': self.root, 'reviews': reviews, 'irreversible_effects': 'Approved issue creation is visible.'}

    def status(self):
        intents = smoke.envelope(self.config)['payload']['intents']
        reviews = self.review['reviews'] if self.review else []
        costs = {'read_calls': sum(int(r['manifest']['provider_request']['read_count']) for r in self.records), 'write_ops': int(self.config['smoke'] == 'github_create'), 'send_ops': 0,
                 'attempt_calls': sum(int(r['manifest']['provider_request']['request_count']) for r in self.records),
                 'app_egress_bytes': sum(int(r['manifest']['provider_request']['app_egress_bytes_ceiling']) for r in self.records)}
        operations = [{'operation_id': item['operation_id'], 'action': item['action'], 'arguments': item['arguments'],
                       'binding_digest': item['binding_digest'], 'state': 'OUTCOME_UNKNOWN' if self.unknown else 'SUCCEEDED' if self.finished else 'PROPOSED'} for item in reviews]
        receipts = [{'operation_id': item['operation_id'], 'evidence': {'provider_outcome': 'VERIFIED', 'request_digest': item['operation_binding']['request_digest'],
                     'verified': {'operation_id': item['operation_id'], 'arguments_digest': smoke.hash_record(item['arguments'])}}} for item in reviews] if self.finished else []
        return {'root_id': self.root, 'lifecycle': 'RUNNING' if self.finished else 'CONFIRMED' if self.confirmed else 'DRAFT',
                'outcome': 'SUCCEEDED' if self.finished else 'UNDECIDED', 'status': 'SUCCEEDED' if self.finished else 'UNCERTAIN' if self.unknown else 'WAITING_REVIEW',
                'completed_actions': str(len(intents) if self.finished else 0), 'planned_actions': str(len(intents)), 'connected_actions': operations,
                'operations': deepcopy(self.records),
                'evidence': receipts, 'approvals': [{'operation_id': item['operation_id'], 'binding_digest': item['binding_digest'], 'decision': 'APPROVE'} for item in reviews] if self.approved else [],
                'ledger': [{'scope_id': scope, 'dimension': d, 'approved': '1000000', 'spent': str(costs[d] if self.finished else 0), 'held': '0'} for scope in self.scope_ids for d in smoke.DIMENSIONS]}

    def open(self, request, **_options):
        role = 'operator' if request.get_header('Authorization') == 'Bearer operator-role' else 'agent'
        path = request.full_url.split('/v1', 1)[1]
        body = json.loads(request.data) if request.data is not None else None
        self.requests.append((request.method, path, body, request.get_header('Idempotency-key'), role))
        if path == '/local/session':
            result = {'mode': 'live-tenant', 'identity': {'tenant_id': self.config['tenant_id'], 'principal_id': self.config['agent_id'] if role == 'agent' else str(uuid4()),
                       'kind': 'AGENT' if role == 'agent' or self.wrong_operator else 'HUMAN'}}
        elif path == '/agent/packages':
            result = {'packages': [{**self.config['package'], 'enabled': True}]}
        elif path.startswith('/connections/'):
            result = {'service': self.config['service'], 'revision': '1', 'state': 'ACTIVE', 'designated_test': True}
        elif path == '/agent/proposals':
            self.saved_envelope = body
            result = {'proposal_id': self.proposal_id}
        elif path == '/agent/proposals/'+self.proposal_id:
            result = {'envelope': self.saved_envelope, 'root_id': self.root if self.confirmed else None}
        elif path == '/agent/tasks/'+self.root+'/segments':
            if body['action'].endswith('.prepare'):
                self.prepared = True
                self.make_review()
                result = self.status()
            else:
                assert self.approved
                self.effects += 1
                if self.unknown:
                    raise URLError('lost response after possible commitment')
                self.finished = True
                result = self.status()
        elif path == '/agent/tasks/'+self.root+'/approve':
            assert role == 'operator'
            expected = {'reviews': [{k: item[k] for k in ('operation_id', 'binding_digest', 'challenge')} for item in self.review['reviews']]}
            assert body == expected
            self.approved = True
            result = self.status()
        elif path == '/agent/tasks/'+self.root+'/review':
            result = deepcopy(self.review)
            if self.changed_review:
                result['reviews'][-1]['binding_digest'] = 'f'*64
        elif path == '/agent/tasks/'+self.root:
            result = self.status()
        else:
            raise AssertionError('Unexpected HTTP route '+path)
        return io.BytesIO(json.dumps(result).encode())


def body_intents(configuration):
    return smoke.envelope(configuration)['payload']['intents']


def run_fixture():
    configuration = config()
    transport = Transport(configuration)
    agent = GovernedClient(configuration['server_url'], 'sa_agent_restricted-test')
    agent.http.opener = transport
    agent.identity_http = JSONHTTP(configuration['server_url']+'/v1', 'sa_agent_restricted-test')
    agent.identity_http.opener = transport
    operator = JSONHTTP(configuration['server_url']+'/v1', 'operator-role')
    operator.opener = transport
    state = smoke.new_state(configuration)
    saved = []
    runner = smoke.SmokeRun(state, agent, operator, lambda value: saved.append(deepcopy(value)),
                            input_fn=lambda _: 'APPROVE '+state['review_digest'], display=lambda _: None)
    return runner, transport, saved


def prepared():
    runner, transport, saved = run_fixture()
    assert runner.prepare()['status'] == 'WAITING_TASK_CONFIRMATION'
    assert transport.effects == 0
    transport.confirmed = True  # An independent dashboard operator confirms.
    assert runner.prepare()['status'] == 'WAITING_EXACT_REVIEW'
    return runner, transport, saved


def test_prepare_never_approves_or_dispatches_and_reuses_saved_proposal():
    runner, transport, _ = prepared()
    runner.prepare()
    posts = [r for r in transport.requests if r[0] == 'POST']
    assert [r[1] for r in posts] == ['/agent/proposals', '/agent/tasks/'+transport.root+'/segments']
    assert all(not (r[1].endswith('/approve') or r[2].get('action', '').endswith('.dispatch')) for r in posts)
    assert transport.effects == 0


def test_independent_exact_review_then_agent_dispatch_and_receipts_ancestor_accounting():
    runner, transport, saved = prepared()
    result = runner.execute()
    assert result['status'] == 'SMOKE_VERIFIED' and result['verified_ancestor_accounting']
    posts = [r for r in transport.requests if r[0] == 'POST']
    assert posts[-2][1].endswith('/approve') and posts[-2][-1] == 'operator'
    assert posts[-1][1].endswith('/segments') and posts[-1][-1] == 'agent'
    assert len(result['receipts']) == 2 and len(result['ancestor_accounting']) == 2
    assert saved[-1]['phase'] == 'SMOKE_VERIFIED'
    assert runner.execute()['status'] == 'SMOKE_VERIFIED'
    assert transport.effects == 1
    assert len([r for r in transport.requests if r[0] == 'POST']) == len(posts)


def test_changed_review_forged_approval_and_agent_operator_cannot_dispatch():
    runner, transport, _ = prepared()
    forged = {'schema_version': 'steerarco.live_smoke_approval/1', 'root_id': transport.root, 'review_digest': runner.state['review_digest'],
              'reviews': [{k: i[k] for k in ('operation_id', 'binding_digest', 'challenge')} for i in runner.state['review']['reviews']]}
    with pytest.raises(smoke.SmokeError, match='EXISTING_EXACT_APPROVAL_REQUIRED'):
        runner.execute(forged)
    transport.changed_review = True
    with pytest.raises(smoke.SmokeError, match='EXACT_REVIEW_CHANGED'):
        runner.execute()
    transport.changed_review = False; transport.wrong_operator = True
    with pytest.raises(smoke.SmokeError, match='INDEPENDENT_HUMAN_REQUIRED'):
        runner.execute()
    assert transport.effects == 0 and not transport.approved


def test_unknown_commit_never_retries_dispatch_and_preserves_stable_pending_key():
    runner, transport, saved = prepared()
    transport.approved = True; transport.unknown = True
    # Unknown starts only when the submitted dispatch loses its response.
    original_status = transport.status
    transport.status = lambda: {**original_status(), 'connected_actions': [{**item, 'state': 'PROPOSED'} for item in original_status()['connected_actions']]} if not transport.effects else original_status()
    with pytest.raises(GovernanceError, match='TRANSPORT_UNCERTAIN'):
        runner.execute()
    pending = deepcopy(runner.state['pending'])
    assert pending == {'stage': 'dispatch', 'key': runner.key('dispatch')}
    result = runner.execute()
    assert result['status'] == 'UNCERTAIN' and transport.effects == 1
    assert runner.state['pending'] == pending and saved[-1]['phase'] == 'TRANSPORT_UNCERTAIN'


def test_dispatch_error_response_after_possible_effect_also_preserves_command_identity():
    runner, transport, _ = prepared()
    transport.approved = True
    original = runner.agent.submit_segment
    def error_after_dispatch(root, action, arguments, *, key):
        original(root, action, arguments, key=key)
        raise GovernanceError('HTTP_ERROR', status=500)
    runner.agent.submit_segment = error_after_dispatch
    with pytest.raises(GovernanceError, match='TRANSPORT_UNCERTAIN'):
        runner.execute()
    assert transport.effects == 1 and runner.state['pending']['stage'] == 'dispatch'
    assert runner.execute()['status'] == 'SMOKE_VERIFIED'
    assert runner.state['pending'] is None and transport.effects == 1


def test_scope_changes_stop_before_network_and_gmail_send_needs_separate_explicit_selection():
    runner, transport, _ = prepared()
    changed = deepcopy(runner.state); changed['config']['resources']['repository'] = 'unauthorized/repository'
    count = len(transport.requests)
    with pytest.raises(smoke.SmokeError, match='CHANGED_SCOPE_REQUIRES_NEW_ROOT'):
        smoke.SmokeRun(changed, runner.agent, runner.operator, lambda _: None)
    assert len(transport.requests) == count
    draft = config('gmail')
    assert body_intents(draft)[0]['action'] == 'gmail.drafts.create'
    draft['smoke'] = 'gmail_send'
    with pytest.raises(smoke.SmokeError, match='SEPARATE_GMAIL_SEND'):
        smoke.validate_config(draft)
    draft['allow_gmail_send'] = True
    assert body_intents(smoke.validate_config(draft))[0]['action'] == 'gmail.messages.send'
    calendar = config('google_calendar'); calendar['content']['attendees'] = ['unauthorized@example.test']
    with pytest.raises(smoke.SmokeError, match='INVALID_BOUNDED_CONTENT'):
        smoke.validate_config(calendar)


def test_missing_verified_receipt_or_ancestor_debit_is_not_a_success():
    runner, transport, _ = prepared()
    runner.execute()
    status = transport.status()
    status['evidence'] = []
    with pytest.raises(smoke.SmokeError, match='TRUSTED_PROVIDER_RECEIPT_REQUIRED'):
        runner.verify_evidence(status)
    status = transport.status()
    for row in status['ledger']:
        if row['dimension'] == 'attempt_calls': row['spent'] = '0'
    with pytest.raises(smoke.SmokeError, match='DURABLE_ACCOUNTING_MISMATCH'):
        runner.verify_evidence(status)


def test_exact_review_rejects_forged_bytes_even_when_attacker_rehashes_all_commitments():
    runner, transport, _ = prepared()
    review, status = deepcopy(runner.state['review']), transport.status()
    item, operation = review['reviews'][-1], status['operations'][-1]
    request = operation['manifest']['provider_request']
    # Preserve the approved typed arguments, but substitute another wire body.
    request['body_base64'] = 'e30='
    request['body_sha256'] = smoke.hashlib.sha256(b'{}').hexdigest()
    operation['binding']['manifest_digest'] = smoke.semantic_digest('connected-manifest', operation['manifest'])
    operation['binding']['request_digest'] = smoke.request_commitment(operation['manifest'], smoke.canonical(item['arguments']))
    operation['request_digest'] = operation['binding']['request_digest']
    operation['binding_digest'] = smoke.semantic_digest('operation-binding', operation['binding'])
    item.update(provider_request=deepcopy(request), operation_binding=deepcopy(operation['binding']), binding_digest=operation['binding_digest'])
    with pytest.raises(smoke.SmokeError, match='EXACT_PROVIDER_REQUEST_MISMATCH'):
        runner.validate_review(review, status)
    assert transport.effects == 0 and not transport.approved
    review, status = deepcopy(runner.state['review']), transport.status()
    review['reviews'][-1]['arguments_canonical_utf8'] = '{}'
    with pytest.raises(smoke.SmokeError, match='EXACT_OPERATION_COMMITMENT_MISMATCH'):
        runner.validate_review(review, status)
