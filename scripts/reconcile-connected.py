#!/usr/bin/env python3
"""Operator-host-only read-only reconciliation; credentials stay in the broker."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
from types import SimpleNamespace
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from uuid import UUID

from steerarco.connected_execution import ConnectedBroker
from steerarco.contracts import ContractError
from steerarco.database import Database, KernelError
from steerarco.services.connections import ServiceConnections
from steerarco.storage import HTTPStore
from steerarco.services.adapters import adapter_for, http_transport, ProviderError
from psycopg.types.json import Jsonb


def gmail_checks(data, arguments, operation_id, provider_id):
    """Diagnostic flags only; the unchanged adapter decides verified outcome."""
    message = data.get('message', {})
    raw = message.get('raw')
    result = {'draft_id_matches': data.get('id') == provider_id,
              'raw_present': isinstance(raw, str),
              'raw_within_verifier_limit': isinstance(raw, str) and len(raw) <= 200000}
    if not result['raw_present'] or not result['raw_within_verifier_limit']:
        return result
    parsed = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
    expected_id = '<' + hashlib.sha256(operation_id.encode()).hexdigest() + '@steerarco.invalid>'
    result.update({
        'recipients_match': sorted(address for _, address in getaddresses(parsed.get_all('To', []))) == sorted(arguments['recipients']),
        'subject_matches': parsed['Subject'] == arguments['subject'],
        'operation_message_id_matches': parsed['Message-ID'] == expected_id,
        'no_cc': not bool(parsed.get('Cc')), 'no_bcc': not bool(parsed.get('Bcc')),
        'single_part': not parsed.is_multipart()})
    try:
        normalize = lambda text: text.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n')
        result['body_matches'] = normalize(parsed.get_content()) == normalize(arguments['body'])
    except Exception:
        result['body_decodable'] = False
    return result


def reconcile(root_id, operation_id, key=None, tenant_id=None, *, inspect=False):
    if os.environ.get('STEERARCO_MODE') != 'live-tenant':
        raise ContractError('LIVE_TENANT_REQUIRED')
    root_id, operation_id = str(UUID(root_id)), str(UUID(operation_id))
    if not inspect and (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', key)):
        raise ContractError('INVALID_COMMAND_KEY')
    actors = json.loads(os.environ['STEERARCO_CONNECTED_SERVICE_ACTORS'])
    if tenant_id is None:
        if len(actors) != 1:
            raise ContractError('SELECT_CONFIGURED_TENANT')
        tenant_id = next(iter(actors))
    tenant_id = str(UUID(tenant_id))
    if tenant_id not in actors:
        raise ContractError('TENANT_NOT_CONFIGURED')
    identity = {'tenant_id': tenant_id, 'principal_id': actors[tenant_id], 'kind': 'SERVICE'}
    database = Database(os.environ['STEERARCO_CONNECTED_BROKER_DSN'])
    rows = database.read_index(tenant_id, identity['principal_id'], 'operation', operation_id)
    if len(rows) != 1 or rows[0]['root_id'] != root_id:
        raise ContractError('ROOT_OPERATION_MISMATCH')
    snapshot = database.snapshot(tenant_id, identity['principal_id'], root_id)
    operation = next((value for value in snapshot['operations']
                      if value['operation_id'] == operation_id), None)
    if operation is None or operation['manifest'].get('schema_version') != 'steerarco.connected_action/1':
        raise ContractError('EXPECTED_CONNECTED_OPERATION')
    if inspect:
        app = SimpleNamespace(db=database, mode='live-tenant')
        manifest = operation['manifest']
        services = ServiceConnections(app)
        current = services._read(identity, 'get', manifest['connection_id'])
        source_matches, credential_revision = None, None
        if operation['state'] == 'OUTCOME_UNKNOWN':
            context = services._call(identity,
                'SELECT steerarco.service_connection_reconcile_context(%s,%s,%s,%s,%s) AS result',
                (manifest['connection_id'], int(manifest['connection_revision']),
                 manifest['action'], Jsonb(manifest['arguments']), operation_id))
            source_matches = services.decorate(context['metadata'])['config_digest'] == context['adapter_config_digest']
            if source_matches:
                historical = services.credentials(identity, manifest['connection_id'],
                    manifest['connection_revision'], reconciliation_operation=operation_id)
                _, credential_revision = services._reconciliation_credentials(
                    identity, manifest['connection_id'], manifest['action'], manifest['arguments'],
                    context['metadata'], historical, manifest['connection_revision'])
        return {'root_id': root_id, 'operation_id': operation_id,
                'state': operation['state'], 'action': manifest['action'],
                'connection_id': manifest['connection_id'],
                'historical_connection_revision': manifest['connection_revision'],
                'current_connection_revision': current['revision'],
                'account_id': current['account']['id'],
                'connection_state': current['state'], 'connection_health': current['health'],
                'approved_verifier_matches': source_matches,
                'credential_revision_available': credential_revision,
                'newer_same_grant_credential_available': (
                    credential_revision is not None
                    and credential_revision != str(manifest['connection_revision'])),
                'observation_requested': False}
    if operation['state'] == 'ATTEMPT_STARTED':
        # An orphaned attempt (broker crash or lost finish) must first become
        # OUTCOME_UNKNOWN through the kernel's fenced lease recovery. Only a lease
        # expired well beyond any in-flight request is eligible; nothing is resent.
        sweeper = ConnectedBroker(database, HTTPStore(), ServiceConnections(SimpleNamespace(db=database, mode='live-tenant')))
        sweeper.recover_expired(identity)
        snapshot = database.snapshot(tenant_id, identity['principal_id'], root_id)
        operation = next(value for value in snapshot['operations'] if value['operation_id'] == operation_id)
        if operation['state'] == 'ATTEMPT_STARTED':
            raise ContractError('ATTEMPT_LEASE_ACTIVE')
    if operation['state'] == 'SUCCEEDED':
        return {'root_id': root_id, 'operation_id': operation_id,
                'state': 'SUCCEEDED', 'observation_requested': False}
    if operation['state'] != 'OUTCOME_UNKNOWN':
        raise ContractError('EXPECTED_OUTCOME_UNKNOWN')
    app = SimpleNamespace(db=database, mode='live-tenant')
    trace, reads = {}, 0
    receipts = [value for value in snapshot['receipts']
                if value['operation_id'] == operation_id and value.get('provider_message_id')]
    provider_id = (max(receipts, key=lambda value: int(value['attempt_number']))['provider_message_id']
                   if receipts else None)

    def observe(method, url, headers, body, timeout, max_bytes):
        nonlocal reads
        if method != 'GET' or reads >= 1:
            raise ProviderError('RECONCILIATION_READ_BOUND_EXCEEDED')
        reads += 1
        response = http_transport(method, url, headers, body, timeout, max_bytes)
        trace['readback_http_status'] = response.status
        if 200 <= response.status < 300 and operation['manifest']['action'] == 'gmail.drafts.create':
            try:
                trace['comparisons'] = gmail_checks(json.loads(response.body),
                    operation['manifest']['arguments'], operation_id, provider_id)
            except Exception as error:
                trace['parse_error_type'] = type(error).__name__
        return response

    services = ServiceConnections(app, adapter_factory=lambda service: adapter_for(service, observe))
    broker = ConnectedBroker(database, HTTPStore(), services)
    result = broker.reconcile(identity, operation_id, key)
    return {'root_id': root_id, 'operation_id': operation_id,
            'state': result['state'], 'observation_requested': True,
            'provider_reads_this_run': reads, **trace}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--operation', required=True)
    parser.add_argument('--key',
                        help='Stable key for one bounded observation; repetition does not reread')
    parser.add_argument('--tenant', help='Required only for a broker configured for multiple tenants')
    parser.add_argument('--inspect', action='store_true', help='Local metadata only; no provider read or charge')
    args = parser.parse_args(argv)
    if not args.inspect and not args.key:
        parser.error('--key is required unless --inspect is selected')
    try:
        result = reconcile(args.root, args.operation, args.key, args.tenant, inspect=args.inspect)
    except (ContractError, KernelError) as error:
        print(json.dumps({'status': 'BLOCKED', 'code': error.code}, indent=2))
        return 1
    except Exception as error:
        # DSNs, tokens, provider URLs and exception messages never reach output.
        print(json.dumps({'status': 'BLOCKED', 'reason_type': type(error).__name__}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
