#!/usr/bin/env python3
"""One bounded, independently reviewed connected-service smoke root at a time."""
from __future__ import annotations

import argparse
import base64
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from uuid import UUID, uuid4, uuid5

from steerarco.agents.client import GovernedClient, GovernanceError, JSONHTTP, endpoint_url, json_object
from steerarco.agents.onboard import private_write
from steerarco.database import DIMENSIONS, fixture_ids
from steerarco.domains import issue_triage, service_workflow
from steerarco.contracts import ContractError, canonical, semantic_digest, validate_record
from steerarco.connected_execution import request_commitment
from steerarco.services.adapters import adapter_for

SCHEMA = 'steerarco.live_smoke/1'
STATE_SCHEMA = 'steerarco.live_smoke_state/1'
CONFIG_KEYS = {'schema_version', 'server_url', 'tenant_id', 'agent_id', 'client_id',
               'contact_id', 'connection_id', 'connection_revision', 'package',
               'service', 'smoke', 'designated_test', 'resources', 'content', 'allow_gmail_send'}
UNCERTAIN = {'ATTEMPT_STARTED', 'OUTCOME_UNKNOWN', 'CONSERVATIVE_SPENT'}


class SmokeError(ValueError):
    pass


def hash_record(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def read_object(path, *, protected=False):
    path = Path(path)
    mode = path.stat().st_mode
    if path.is_symlink() or not stat.S_ISREG(mode) or protected and stat.S_IMODE(mode) & 0o077:
        raise SmokeError('INSECURE_INPUT_FILE')
    raw = path.read_bytes()
    if len(raw) > 262144:
        raise SmokeError('INPUT_LIMIT')
    return json_object(raw)


def validate_config(value):
    if not isinstance(value, dict) or set(value) != CONFIG_KEYS or value.get('schema_version') != SCHEMA:
        raise SmokeError('INVALID_SMOKE_CONFIGURATION')
    config = deepcopy(value)
    if any(not isinstance(config[field], str) for field in ('server_url', 'tenant_id', 'agent_id', 'client_id', 'contact_id', 'connection_id', 'service', 'smoke')):
        raise SmokeError('INVALID_SMOKE_CONFIGURATION')
    config['server_url'] = endpoint_url(config['server_url'])
    for field in ('tenant_id', 'agent_id', 'client_id', 'contact_id', 'connection_id'):
        if str(UUID(config[field])) != config[field]:
            raise SmokeError('INVALID_RESOURCE_ID')
    if config['tenant_id'] in {fixture_ids(n)['tenant'] for n in ('a', 'b')}:
        raise SmokeError('FIXTURE_LIVE_DENIED')
    if config['designated_test'] is not True or type(config['allow_gmail_send']) is not bool:
        raise SmokeError('DESIGNATED_TEST_REQUIRED')
    if not isinstance(config['connection_revision'], str) or not re.fullmatch(r'[1-9][0-9]{0,18}', config['connection_revision']):
        raise SmokeError('INVALID_CONNECTION_REVISION')
    package = config['package']
    if (not isinstance(package, dict) or set(package) != {'name', 'version', 'digest'}
            or package['version'] != '1' or not isinstance(package['digest'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', package['digest'])):
        raise SmokeError('PINNED_PACKAGE_REQUIRED')
    resources, content = config['resources'], config['content']
    if not isinstance(resources, dict) or not isinstance(content, dict):
        raise SmokeError('INVALID_RESOURCE_SCOPE')
    if config['service'] == 'github':
        if package['name'] != 'issue_triage' or config['smoke'] not in ('github_read', 'github_create') or set(resources) != {'repository'}:
            raise SmokeError('UNSUPPORTED_SMOKE')
        expected = set() if config['smoke'] == 'github_read' else {'title', 'body'}
    elif config['service'] == 'gmail':
        if package['name'] != 'service_workflow' or config['smoke'] not in ('gmail_draft', 'gmail_send') or set(resources) != {'recipients'}:
            raise SmokeError('UNSUPPORTED_SMOKE')
        if config['smoke'] == 'gmail_send' and not config['allow_gmail_send']:
            raise SmokeError('SEPARATE_GMAIL_SEND_AUTHORIZATION_REQUIRED')
        if not isinstance(resources['recipients'], list) or not 1 <= len(resources['recipients']) <= 3:
            raise SmokeError('DESIGNATED_RECIPIENT_REQUIRED')
        expected = {'subject', 'body'}
    elif config['service'] == 'google_calendar':
        if package['name'] != 'service_workflow' or config['smoke'] != 'calendar_create' or set(resources) != {'calendar_id'}:
            raise SmokeError('UNSUPPORTED_SMOKE')
        expected = {'title', 'description', 'start', 'end'}
    else:
        raise SmokeError('UNSUPPORTED_SMOKE')
    if set(content) != expected or any(not isinstance(v, str) or len(v.encode()) > 2048 for v in content.values()):
        raise SmokeError('INVALID_BOUNDED_CONTENT')
    # Reuse package/adapter strict schemas, including no invitation/header fields.
    envelope(config)
    return config


def envelope(config):
    payload = {k: config[k] for k in ('client_id', 'contact_id', 'connection_id', 'connection_revision')}
    if config['service'] == 'github':
        repository = config['resources']['repository']
        intents = [{'action': 'github.repositories.get', 'arguments': {'repository': repository}}]
        if config['smoke'] == 'github_create':
            intents.append({'action': 'github.issues.create', 'arguments': {'repository': repository, **config['content']}})
        payload.update(schema_version='steerarco.issue_triage.task/1', repository=repository, intents=intents)
        issue_triage.validate_payload(payload)
    else:
        if config['service'] == 'gmail':
            resources = {'calendars': [], 'recipients': config['resources']['recipients']}
            action = 'gmail.messages.send' if config['smoke'] == 'gmail_send' else 'gmail.drafts.create'
            arguments = {**config['content'], 'recipients': resources['recipients']}
        else:
            resources = {'calendars': [config['resources']['calendar_id']], 'recipients': []}
            action = 'google_calendar.events.create'
            arguments = {**config['content'], 'calendar_id': config['resources']['calendar_id']}
        payload.update(schema_version='steerarco.service_workflow.task/1', service=config['service'],
                       resources=resources, intents=[{'action': action, 'arguments': arguments}])
        service_workflow.validate_payload(payload)
    return {'schema_version': 'steerarco.task_envelope/1', 'package': config['package'], 'payload': payload}


def new_state(config):
    return {'schema_version': STATE_SCHEMA, 'run_id': str(uuid4()), 'config': config,
            'config_digest': hash_record(config), 'envelope': envelope(config),
            'phase': 'NEW', 'proposal_id': None, 'root_id': None, 'review': None,
            'review_digest': None, 'baseline_ledger': None, 'pending': None}


class SmokeRun:
    def __init__(self, state, agent, operator, save, *, input_fn=input, display=print):
        self.state, self.agent, self.operator = state, agent, operator
        self.save, self.input, self.display = save, input_fn, display
        if state.get('schema_version') != STATE_SCHEMA or hash_record(state['config']) != state['config_digest'] or envelope(state['config']) != state['envelope']:
            raise SmokeError('CHANGED_SCOPE_REQUIRES_NEW_ROOT')

    def key(self, stage):
        return 'live-smoke-'+str(uuid5(UUID(self.state['run_id']), stage))

    def mutate(self, stage, operation):
        if self.state['pending'] is not None:
            raise SmokeError('UNCERTAIN_MUTATION_REQUIRES_INSPECTION')
        self.state['pending'] = {'stage': stage, 'key': self.key(stage)}
        self.save(self.state)
        try:
            result = operation(self.key(stage))
        except GovernanceError as exc:
            # An error response from dispatch may follow earlier committed
            # actions or a failed response serializer. Preserve its identity
            # even when the connection itself returned an HTTP error.
            uncertain = exc.code == 'TRANSPORT_UNCERTAIN' or stage == 'dispatch' or exc.status is not None and exc.status >= 500
            if uncertain:
                self.state['phase'] = 'TRANSPORT_UNCERTAIN'
            else:
                self.state['pending'] = None
            self.save(self.state)
            if uncertain and exc.code != 'TRANSPORT_UNCERTAIN':
                raise GovernanceError('TRANSPORT_UNCERTAIN') from exc
            raise
        self.state['pending'] = None
        self.save(self.state)
        return result

    def identities(self, *, human=False):
        config = self.state['config']
        packages = self.agent.list_packages()
        # Session uses the normal authenticated v1 projection through the same
        # transport; no body chooses tenant/principal or an operator role.
        agent_http = getattr(self.agent, 'identity_http', None)
        if agent_http is None:
            raise SmokeError('IDENTITY_TRANSPORT_REQUIRED')
        session = agent_http.request('GET', '/local/session')
        value = session.get('identity', {})
        if session.get('mode') != 'live-tenant' or value.get('kind') != 'AGENT' or value.get('tenant_id') != config['tenant_id'] or value.get('principal_id') != config['agent_id']:
            raise SmokeError('AGENT_TENANT_MISMATCH')
        if human:
            if self.operator is None:
                raise SmokeError('INDEPENDENT_HUMAN_TOKEN_REQUIRED')
            session = self.operator.request('GET', '/local/session')
            if session.get('mode') != 'live-tenant' or session.get('identity', {}).get('kind') != 'HUMAN' or session['identity'].get('tenant_id') != config['tenant_id']:
                raise SmokeError('INDEPENDENT_HUMAN_REQUIRED')
        return packages

    def prepare(self):
        packages = self.identities()
        config = self.state['config']
        ref = config['package']
        if not any(all(p.get(k) == ref[k] for k in ('name', 'version', 'digest')) and p.get('enabled', True) for p in packages.get('packages', [])):
            raise SmokeError('PINNED_PACKAGE_NOT_INSTALLED')
        metadata = self.agent.identity_http.request('GET', '/connections/'+config['connection_id'])
        if metadata.get('service') != config['service'] or metadata.get('revision') != config['connection_revision'] or metadata.get('state') != 'ACTIVE' or metadata.get('designated_test') is not True:
            raise SmokeError('CONNECTION_SCOPE_CHANGED')
        if self.state['pending'] is not None:
            return self.inspect()
        if self.state['proposal_id'] is None:
            result = self.mutate('proposal', lambda key: self.agent.propose_task(self.state['envelope'], key=key))
            self.state['proposal_id'] = result['proposal_id']
            self.state['phase'] = 'WAITING_TASK_CONFIRMATION'
            self.save(self.state)
        proposal = self.agent.proposal(self.state['proposal_id'])
        if proposal.get('envelope') != self.state['envelope']:
            raise SmokeError('PROPOSAL_BINDING_CHANGED')
        root = proposal.get('root_id') or (proposal.get('binding') or {}).get('root_id')
        if not root:
            return {'status': 'WAITING_TASK_CONFIRMATION', 'proposal_id': self.state['proposal_id'],
                    'next': 'Accept and confirm this exact proposal as HUMAN in the dashboard; rerun prepare.'}
        if self.state['root_id'] not in (None, root):
            raise SmokeError('FIXED_ROOT_CHANGED')
        self.state['root_id'] = root
        status = self.agent.status(root)
        if status.get('lifecycle') == 'DRAFT':
            self.save(self.state)
            return {'status': 'WAITING_TASK_CONFIRMATION', 'root_id': root}
        if self.state['review'] is None:
            self.identities(human=True)
            if status.get('lifecycle') not in ('CONFIRMED', 'RUNNING', 'PAUSED_REVIEW') or status.get('outcome') != 'UNDECIDED':
                raise SmokeError('CONFIRMED_ROOT_REQUIRED')
            action = ref['name']+'.prepare'
            self.mutate('prepare', lambda key: self.agent.submit_segment(root, action, {}, key=key))
            review = self.operator.request('GET', '/agent/tasks/'+root+'/review')
            operator_status = self.operator.request('GET', '/agent/tasks/'+root)
            self.validate_review(review, operator_status)
            self.state['review'] = review
            self.state['review_digest'] = hash_record(review)
            self.state['baseline_ledger'] = operator_status['ledger']
            self.state['phase'] = 'WAITING_EXACT_REVIEW'
            self.save(self.state)
        return {'status': self.state['phase'], 'root_id': root, 'review_digest': self.state['review_digest'],
                'review': self.state['review'], 'next': 'Inspect exact arguments and irreversible effects; execute requires independent HUMAN approval.'}

    def validate_review(self, review, status):
        if review.get('root_id') != self.state['root_id'] or not isinstance(review.get('reviews'), list):
            raise SmokeError('INVALID_EXACT_REVIEW')
        intents = self.state['envelope']['payload']['intents']
        if len(review['reviews']) != len(intents):
            raise SmokeError('CHANGED_ACTION_COUNT')
        for item, intent in zip(review['reviews'], intents):
            if item.get('action') != intent['action'] or item.get('arguments') != intent['arguments']:
                raise SmokeError('CHANGED_CONTENT_REQUIRES_NEW_ROOT')
            if item.get('connection_id') != self.state['config']['connection_id'] or item.get('connection_revision') != self.state['config']['connection_revision']:
                raise SmokeError('CONNECTION_SCOPE_CHANGED')
            UUID(item['operation_id'])
            if not re.fullmatch(r'[0-9a-f]{64}', item.get('binding_digest', '')) or not isinstance(item.get('challenge'), str):
                raise SmokeError('INVALID_EXACT_REVIEW')
            self.verify_commitments(item, status)

    def verify_commitments(self, item, status):
        """Reconstruct exact bytes and commitments from the immutable record."""
        records = [record for record in status.get('operations', []) if record.get('operation_id') == item['operation_id']]
        if len(records) != 1:
            raise SmokeError('IMMUTABLE_OPERATION_REQUIRED')
        operation = records[0]
        try:
            binding = validate_record(operation['binding'], 'OperationBinding')
            manifest = operation['manifest']
            arguments = canonical(item['arguments'])
            if (item.get('operation_binding') != binding
                    or operation.get('binding_digest') != item['binding_digest']
                    or semantic_digest('operation-binding', binding) != item['binding_digest']
                    or binding['tenant_id'] != self.state['config']['tenant_id']
                    or binding['root_id'] != self.state['root_id']
                    or binding['operation_id'] != item['operation_id']
                    or manifest.get('tenant_id') != binding['tenant_id']
                    or manifest.get('root_id') != binding['root_id']
                    or manifest.get('action') != item['action']
                    or manifest.get('arguments') != item['arguments']
                    or manifest.get('connection_id') != item['connection_id']
                    or manifest.get('connection_revision') != item['connection_revision']
                    or item.get('policy_binding') != manifest.get('policy_binding')
                    or semantic_digest('connected-manifest', manifest) != binding['manifest_digest']
                    or item.get('arguments_canonical_utf8') != arguments.decode('utf-8')
                    or item.get('sha256') != hashlib.sha256(arguments).hexdigest()
                    or item.get('payload_byte_length') != str(len(arguments))
                    or binding['payload']['sha256'] != item['sha256']
                    or binding['payload']['byte_length'] != item['payload_byte_length']):
                raise SmokeError('EXACT_OPERATION_COMMITMENT_MISMATCH')
            request = manifest['provider_request']
            wire_body = base64.b64decode(request['body_base64'], validate=True)
            expected = adapter_for(self.state['config']['service']).prepare_request(item['action'], item['arguments'], item['operation_id']).to_dict()
            if (item.get('provider_request') != request or request != expected
                    or hashlib.sha256(wire_body).hexdigest() != request['body_sha256']
                    or request_commitment(manifest, arguments) != binding['request_digest']
                    or operation.get('request_digest') != binding['request_digest']):
                raise SmokeError('EXACT_PROVIDER_REQUEST_MISMATCH')
        except (KeyError, TypeError, ValueError, ContractError) as exc:
            if isinstance(exc, SmokeError):
                raise
            raise SmokeError('INVALID_IMMUTABLE_OPERATION') from exc

    def approvals(self, status):
        approved = status.get('approvals', [])
        return all(any(a.get('operation_id') == item['operation_id'] and a.get('binding_digest') == item['binding_digest'] and a.get('decision') == 'APPROVE'
                       for a in approved) for item in self.state['review']['reviews'])

    def execute(self, approval=None):
        self.identities(human=True)
        if not self.state['root_id'] or self.state['review'] is None:
            raise SmokeError('PREPARE_AND_CONFIRM_REQUIRED')
        if self.state['pending'] is not None:
            return self.inspect()
        root = self.state['root_id']
        status = self.operator.request('GET', '/agent/tasks/'+root)
        if any(item.get('state') in UNCERTAIN for item in status.get('connected_actions', [])):
            return self.inspect()
        if status.get('status') == 'SUCCEEDED':
            return self.inspect()
        if status.get('outcome') != 'UNDECIDED' or status.get('lifecycle') not in ('CONFIRMED', 'RUNNING', 'PAUSED_REVIEW'):
            raise SmokeError('TASK_STOPPED_OR_EXPIRED')
        current = self.operator.request('GET', '/agent/tasks/'+root+'/review')
        if hash_record(current) != self.state['review_digest']:
            raise SmokeError('EXACT_REVIEW_CHANGED')
        self.validate_review(current, status)
        binding = {'reviews': [{k: i[k] for k in ('operation_id', 'binding_digest', 'challenge')} for i in current['reviews']]}
        if approval is not None:
            expected = {'schema_version': 'steerarco.live_smoke_approval/1', 'root_id': root,
                        'review_digest': self.state['review_digest'], **binding}
            if approval != expected or not self.approvals(status):
                raise SmokeError('EXISTING_EXACT_APPROVAL_REQUIRED')
        elif not self.approvals(status):
            self.display(json.dumps(current, indent=2, ensure_ascii=False))
            typed = self.input('To approve these exact effects, type APPROVE '+self.state['review_digest']+': ')
            if typed != 'APPROVE '+self.state['review_digest']:
                raise SmokeError('EXPLICIT_EXACT_APPROVAL_REQUIRED')
            self.mutate('approval', lambda key: self.operator.request('POST', '/agent/tasks/'+root+'/approve', binding, key=key))
        after = self.operator.request('GET', '/agent/tasks/'+root)
        if not self.approvals(after):
            raise SmokeError('SERVER_EXACT_APPROVAL_REQUIRED')
        self.state['phase'] = 'APPROVED'
        self.save(self.state)
        self.mutate('dispatch', lambda key: self.agent.submit_segment(root, self.state['config']['package']['name']+'.dispatch', {}, key=key))
        return self.inspect()

    def inspect(self):
        root = self.state['root_id']
        if not root:
            return {'status': self.state['phase'], 'proposal_id': self.state['proposal_id'], 'pending': self.state['pending'],
                    'next': 'Inspect the saved command key with the operator; no mutation is retried.'}
        if self.operator is None:
            return {'status': 'HUMAN_INSPECTION_REQUIRED', 'root_id': root, 'agent_status': self.agent.status(root), 'pending': self.state['pending']}
        self.identities(human=True)
        status = self.operator.request('GET', '/agent/tasks/'+root)
        operations = status.get('connected_actions', [])
        ledger = status.get('ledger', [])
        scopes = {}
        for row in ledger:
            scopes.setdefault(row['scope_id'], {})[row['dimension']] = {k: row[k] for k in ('approved', 'spent', 'held')}
        summary = {'status': status.get('status'), 'root_id': root, 'pending': self.state['pending'],
                   'completed_actions': status.get('completed_actions'), 'planned_actions': status.get('planned_actions'),
                   'operations': operations, 'receipts': status.get('evidence', []), 'ancestor_accounting': scopes}
        if any(item.get('state') in UNCERTAIN for item in operations):
            summary['status'] = 'UNCERTAIN'
            summary['next'] = 'Preserve this root and holds; use trusted read-only reconciliation. No automatic resend.'
            return summary
        if self.state['pending'] is not None and status.get('status') != 'SUCCEEDED':
            summary.update(status='UNCERTAIN', next='Inspect the pending command and exact operations with the operator; no mutation is retried.')
            return summary
        if status.get('status') == 'SUCCEEDED':
            self.verify_evidence(status)
            self.state['phase'] = 'SMOKE_VERIFIED'
            self.state['pending'] = None
            self.save(self.state)
            summary.update(status='SMOKE_VERIFIED', qualification='BOUNDED_SMOKE_ONLY', verified_ancestor_accounting=True,
                           gmail_delivery_verified=False if self.state['config']['service'] == 'gmail' else None)
        return summary

    def verify_evidence(self, status):
        self.validate_review(self.state['review'], status)
        intents = self.state['envelope']['payload']['intents']
        operations = status.get('connected_actions', [])
        receipts = status.get('evidence', [])
        if len(operations) != len(intents) or any(o.get('state') != 'SUCCEEDED' for o in operations):
            raise SmokeError('UNVERIFIED_OPERATION_OUTCOME')
        for operation, intent in zip(operations, intents):
            if operation.get('action') != intent['action'] or operation.get('arguments') != intent['arguments']:
                raise SmokeError('DISPATCHED_SCOPE_CHANGED')
            matched = [r for r in receipts if r.get('operation_id') == operation['operation_id'] and r.get('evidence', {}).get('provider_outcome') == 'VERIFIED']
            if not matched:
                raise SmokeError('TRUSTED_PROVIDER_RECEIPT_REQUIRED')
            evidence = matched[-1]['evidence'].get('verified', {})
            immutable = next(o for o in status['operations'] if o['operation_id'] == operation['operation_id'])
            if matched[-1]['evidence'].get('request_digest') != immutable['binding']['request_digest']:
                raise SmokeError('PROVIDER_REQUEST_RECEIPT_MISMATCH')
            if evidence.get('operation_id') != operation['operation_id'] or evidence.get('arguments_digest') != hash_record(intent['arguments']):
                raise SmokeError('PROVIDER_ARGUMENT_BINDING_MISMATCH')
            if intent['action'].startswith('google_calendar.') and evidence.get('invitations_sent') is not False:
                raise SmokeError('INVITATION_OUTCOME_NOT_VERIFIED')
            if intent['action'].startswith('gmail.') and (evidence.get('provider_accepted') is not True or evidence.get('delivery_verified') is not False):
                raise SmokeError('GMAIL_ACCEPTANCE_NOT_VERIFIED')
        baseline = {(r['scope_id'], r['dimension']): r for r in self.state['baseline_ledger'] or []}
        ledger = status.get('ledger', [])
        scopes = {r['scope_id'] for r in ledger}
        if len(scopes) < 2 or set(baseline) != {(r['scope_id'], r['dimension']) for r in ledger}:
            raise SmokeError('ORIGINAL_ANCESTOR_ACCOUNTING_REQUIRED')
        effects = Counter('send_ops' if i['action'] == 'gmail.messages.send' else 'write_ops' if i['action'].endswith(('.create', '.update')) else 'read_calls' for i in intents)
        provider_requests = []
        for operation in operations:
            record = next((o for o in status.get('operations', []) if o.get('operation_id') == operation['operation_id']), None)
            if record is None or record.get('binding_digest') != operation['binding_digest'] or not isinstance(record.get('manifest', {}).get('provider_request'), dict):
                raise SmokeError('TRUSTED_PROVIDER_COST_BINDING_REQUIRED')
            provider_requests.append(record['manifest']['provider_request'])
        effects['attempt_calls'] = sum(int(p['request_count']) for p in provider_requests)
        effects['app_egress_bytes'] = sum(int(p['app_egress_bytes_ceiling']) for p in provider_requests)
        effects['read_calls'] = sum(int(p['read_count']) for p in provider_requests)
        if effects['attempt_calls'] < len(intents) or effects['app_egress_bytes'] <= 0:
            raise SmokeError('INVALID_BOUNDED_PROVIDER_COSTS')
        for row in ledger:
            previous = baseline[(row['scope_id'], row['dimension'])]
            approved, spent, held = (int(row[field]) for field in ('approved', 'spent', 'held'))
            if approved != int(previous['approved']) or spent < int(previous['spent']) or held or spent > approved or spent-int(previous['spent']) < effects[row['dimension']]:
                raise SmokeError('DURABLE_ACCOUNTING_MISMATCH')
        for scope in scopes:
            if not all(any(r['scope_id'] == scope and r['dimension'] == d for r in ledger) for d in DIMENSIONS):
                raise SmokeError('INCOMPLETE_ANCESTOR_LEDGER')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'execute', 'inspect'))
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--config', type=Path, help='Required for a new state; subsequent configuration must match exactly')
    parser.add_argument('--agent-credential-file', type=Path, required=True)
    parser.add_argument('--approval-file', type=Path, help='Exact saved binding already independently approved on the server')
    args = parser.parse_args(argv)
    try:
        if args.state.exists():
            state = read_object(args.state, protected=True)
            if args.config and validate_config(read_object(args.config)) != state['config']:
                raise SmokeError('CHANGED_SCOPE_REQUIRES_NEW_ROOT')
        else:
            if args.mode != 'prepare' or args.config is None:
                raise SmokeError('NEW_RUN_REQUIRES_PREPARE_CONFIGURATION')
            state = new_state(validate_config(read_object(args.config)))
            private_write(args.state, json.dumps(state, ensure_ascii=False).encode())
        record = read_object(args.agent_credential_file, protected=True)
        if (record.get('kind') != 'AGENT' or not str(record.get('token', '')).startswith('sa_agent_')
                or record.get('tenant_id') != state['config']['tenant_id']
                or record.get('agent_id', record.get('principal_id')) != state['config']['agent_id']
                or endpoint_url(record.get('server_url', '')) != state['config']['server_url']):
            raise SmokeError('PROTECTED_AGENT_IDENTITY_REQUIRED')
        agent = GovernedClient(state['config']['server_url'], record['token'], timeout=60)
        agent.identity_http = JSONHTTP(state['config']['server_url']+'/v1', record['token'])
        human_token = os.environ.get('STEERARCO_SMOKE_HUMAN_TOKEN')
        operator = JSONHTTP(state['config']['server_url']+'/v1', human_token, timeout=60) if human_token else None
        runner = SmokeRun(state, agent, operator,
                          lambda value: private_write(args.state, json.dumps(value, ensure_ascii=False).encode()))
        approval = read_object(args.approval_file, protected=True) if args.approval_file else None
        result = runner.prepare() if args.mode == 'prepare' else runner.execute(approval) if args.mode == 'execute' else runner.inspect()
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get('status') != 'UNCERTAIN' else 2
    except (SmokeError, GovernanceError, ValueError, TypeError, AttributeError, OSError, KeyError) as exc:
        code = exc.code if isinstance(exc, GovernanceError) else str(exc) if isinstance(exc, SmokeError) else 'INVALID_SMOKE_INPUT'
        print(json.dumps({'status': 'UNCERTAIN' if code == 'TRANSPORT_UNCERTAIN' else 'BLOCKED', 'reason_code': code}))
        return 2 if code == 'TRANSPORT_UNCERTAIN' else 1


if __name__ == '__main__':
    sys.exit(main())
