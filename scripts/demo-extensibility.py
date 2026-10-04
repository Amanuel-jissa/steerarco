#!/usr/bin/env python3
"""Run both governed workflows against the local fixture stack.

Uses deterministic model transcripts and reports SCRIPTED_NOT_LIVE.
For actual LLM execution, use docs/AGENT_SDK.md and the isolated single-root
runner separately for each confirmed task, resuming after exact human review.
"""
from __future__ import annotations
import argparse
import http.cookiejar
import json
from pathlib import Path
import sys
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from steerarco.agents import GovernedClient
from steerarco.agents.client import NoRedirect, json_object
from steerarco.agents.llm import OpenAICompatibleAgent
from steerarco.tool_gateway import command


class Transcript:
    """Test transport, deliberately not described as a model or live execution."""
    def __init__(self, action):
        self.responses = iter([
            {'tool_calls': [{'id': 'observe', 'type': 'function', 'function': {'name': 'observations', 'arguments': '{}'}}]},
            {'tool_calls': [{'id': 'act', 'type': 'function', 'function': {'name': 'submit_segment',
                'arguments': json.dumps({'action': action, 'arguments': {}})}}]},
            {'content': 'Inspect the durable outcome.'}])
    def complete(self, messages, tools):
        return {'choices': [{'message': next(self.responses)}]}


class Operator:
    def __init__(self, base, key, tenant):
        self.base = base.rstrip('/')
        self.opener = build_opener(NoRedirect(), HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = ''
        self.csrf = self.request('POST', '/local/login', {'operator_key': key, 'tenant': tenant})['csrf']
    def request(self, method, path, payload=None):
        headers = {'Content-Type': 'application/json', 'Idempotency-Key': str(uuid4()), 'X-CSRF-Token': self.csrf}
        body = json.dumps(payload).encode() if payload is not None else None
        with self.opener.open(Request(self.base+'/v1'+path, body, headers, method=method), timeout=30) as response:
            return json_object(response.read(1_048_576))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8000')
    parser.add_argument('--operator-key-file', type=Path, default=Path('.runtime/operator-bootstrap'))
    parser.add_argument('--tenant', choices=['a', 'b'], default='a')
    parser.add_argument('--approve-fixtures', action='store_true', required=True,
                        help='Explicitly approve only the synthetic tasks created by this harness.')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    owner = Operator(args.api, args.operator_key_file.read_text().strip(), args.tenant)
    token = 'local-agent-'+args.tenant
    agent_client = GovernedClient(args.api, token)
    candidates = owner.request('GET', '/agent/packages/available')['packages']
    results = []
    tasks = [('invoice', {'schema_version': 'steerarco.invoice.task/1'}, 'invoice.prepare', 'invoice.dispatch'),
             ('internal_report', {'schema_version': 'steerarco.internal_report.task/1',
                'title': 'Controlled operations report', 'content': 'Completed: 12\nPending: 2\nOwner follow-up: reconcile pending items.'}, 'report.prepare', 'report.update')]
    for name, payload, prepare, execute in tasks:
        candidate = next(p for p in candidates if p['name'] == name)
        reference = {k: candidate[k] for k in ('name', 'version', 'digest')}
        owner.request('POST', '/agent/packages/install', reference)
        envelope = {'schema_version': 'steerarco.task_envelope/1', 'package': reference, 'payload': payload}
        proposed = agent_client.propose_task(envelope, key='demo-'+str(uuid4()))
        proposal = agent_client.proposal(proposed['proposal_id'])
        accepted = owner.request('POST', '/agent/proposals/'+proposed['proposal_id']+'/accept',
                                {'envelope_digest': proposal['envelope_digest']})
        root = accepted['root_id']
        owner.request('POST', '/agent/tasks/'+root+'/confirm',
                      command({'draft_digest': accepted['contract_digest']}, challenge=accepted['confirmation_challenge']))
        def run(action):
            model = Transcript(action)
            return OpenAICompatibleAgent(agent_client, model, root, max_rounds=4).run(
                'Use permitted observations and '+action+' on the confirmed root, then inspect the durable outcome.')
        prepared = run(prepare)
        if prepared['status'] != 'WAITING_REVIEW':
            raise RuntimeError('Expected exact review barrier: '+json.dumps(prepared))
        review = owner.request('GET', '/agent/tasks/'+root+'/review')
        approval = {k: review[k] for k in ('binding_digest', 'challenge')}
        if 'plan_digest' in review:
            approval['plan_digest'] = review['plan_digest']
        owner.request('POST', '/agent/tasks/'+root+'/approve', approval)
        executed = run(execute)
        deadline = time.monotonic()+30
        status = agent_client.status(root)
        # The worker settles asynchronously. Wait for root finalization as well
        # as the operation projection before recording its ancestor accounting.
        while (status['status'] not in ('UNCERTAIN', 'BLOCKED', 'CANCELLED', 'FAILED')
               and not (status['status'] == 'SUCCEEDED' and status['outcome'] == 'SUCCEEDED')
               and time.monotonic()<deadline):
            time.sleep(.25)
            status = agent_client.status(root)
        if status['status'] != 'SUCCEEDED' or status['outcome'] != 'SUCCEEDED':
            raise RuntimeError('Task did not complete: '+json.dumps(status))
        dimension = 'send_ops' if name == 'invoice' else 'write_ops'
        expected_spent, expected_held = (('1',), '0') if name == 'invoice' else (('1', '2'), '1')
        charges = [b for b in status['ledger'] if b['dimension'] == dimension]
        if not charges or any(b['spent'] not in expected_spent or b['held'] != expected_held for b in charges):
            raise RuntimeError('Unexpected durable ancestor accounting: '+json.dumps(status))
        results.append({'domain': name, 'root_id': root, 'status': status['status'],
                        'operation_id': status.get('operation_id'), 'ledger': status['ledger'],
                        'agent': 'SCRIPTED_NOT_LIVE'})
    output = {'status': 'PASS', 'scope': 'local synthetic invoice and controlled report; not live provider qualification',
              'model_execution': 'NOT_RUN', 'tasks': results}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(output, indent=2)+'\n')
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()
