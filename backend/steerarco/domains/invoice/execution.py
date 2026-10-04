"""Validate frozen M1 package and reviewed/provider bytes at both execution boundaries.

This fixture-only verifier receives durable database records and already entitled
controlled-store reads. Callers must never populate approvals from HTTP claims.
Database live gates remain mandatory after this pure check and before an attempt.
"""
from __future__ import annotations
import base64
from datetime import datetime
import hashlib
from .. import invoice as fixtures
from ...contracts import ContractError, canonical, semantic_digest, strict_loads, uint63, validate_record
from ...native_validator import validate_ir


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def request_commitment(body: bytes, adapter_config_digest: str, adapter_ref: dict, sender_identity_id: str) -> str:
    return semantic_digest('request', {
        'method':'POST','endpoint':'fixture://provider/emails','adapter':adapter_ref,
        'adapter_config_digest':adapter_config_digest,'sender_identity_id':sender_identity_id,
        'body_sha256':sha256(body),
    })


def referenced_blobs(operation: dict) -> list[str]:
    message=operation['manifest']
    return list(dict.fromkeys([
        operation['binding']['payload']['blob_id'],message['subject']['blob_id'],message['body']['blob_id'],
        *[attachment['artifact']['bytes']['blob_id'] for attachment in message['attachments']],
    ]))


def _time(value: str):
    try:return datetime.fromisoformat(value.replace('Z','+00:00'))
    except (ValueError,AttributeError) as exc:raise ContractError('INVALID_TIME') from exc


def validate_operation_execution(operation: dict, contract: dict, approvals: list[dict], *, blob_bytes: dict[str,bytes], now: str, concrete: bool = True, evidence_records: list[dict] | None = None):
    """Recompute independent route validation over the exact persisted IR.

The pinned fixture renderer's bytes are verified directly. Equality to those
bytes proves this synthetic invoice provenance; it does not qualify real imports.
    """
    binding=operation['binding'];validate_record(binding,'OperationBinding');validate_record(contract,'Contract')
    # Only this one explicitly declared storage-envelope field is nonsemantic.
    message={key:value for key,value in operation['manifest'].items() if key!='_fixture_config'}
    validate_record(message,'Message')
    package=operation['plan']
    domain,action=fixtures.registry()
    if package['domain']!=domain or package['action']!=action:raise ContractError('UNREVIEWED_ACTION')
    if semantic_digest('operation-binding',binding)!=operation['binding_digest']:raise ContractError('OPERATION_HASH_MISMATCH')
    if semantic_digest('message',message)!=binding['manifest_digest']:raise ContractError('MANIFEST_DIGEST_MISMATCH')
    for name in ('tenant_id','root_id','scope_id','operation_id','node_id','contract_revision','plan_revision','policy_epoch','request_digest','adapter_config_digest','provider_key'):
        if name not in operation or str(operation[name])!=binding[name]:raise ContractError('BINDING_COLUMN_MISMATCH',name)
    if binding['effect_slot']!=operation['slot_name'] or binding['generation']!=str(operation['generation']) or binding['action']['digest']!=operation['action_digest']:
        raise ContractError('BINDING_COLUMN_MISMATCH')
    if binding['mode']!='FORWARD' or binding['reconciles_operation_id'] is not None:raise ContractError('UNSUPPORTED_OPERATION_MODE')
    if binding['payload']['blob_id']!=operation['payload_resource_id']:raise ContractError('BINDING_COLUMN_MISMATCH','payload')
    if any(binding[k]!=message[k] or binding[k]!=contract[k] for k in ('tenant_id','root_id')):raise ContractError('TENANT_ROOT_MISMATCH')
    if binding['contract_revision']!=contract['revision'] or binding['plan_revision']!=package['ir']['revision']:raise ContractError('VERSION_CHANGED')
    if binding['action']!=action['action'] or binding['node_id']!=package['ir']['nodes'][0]['node_id']:raise ContractError('OPERATION_PLAN_MISMATCH')
    if len(package['ir']['nodes'])!=1 or package['ir']['nodes'][0]['effect_slot']!=binding['effect_slot']:raise ContractError('OPERATION_PLAN_MISMATCH')
    node=package['ir']['nodes'][0]
    if node['bindings'].get('operation',{}).get('object_id')!=binding['operation_id']:raise ContractError('OPERATION_PLAN_MISMATCH')
    invoice=fixtures.catalog(binding['tenant_id']);content=fixtures.content(binding['tenant_id'])
    if contract['client_id']!=invoice['client_id'] or contract['contact_id']!=invoice['contact_id']:raise ContractError('CLIENT_OUTSIDE_SCOPE')
    if message['invoice_version_id']!=invoice['invoice_version_id'] or message['catalog_revision']!='1':raise ContractError('INVOICE_PROVENANCE_MISMATCH')
    if message['sender_identity_id']!=fixtures.child_id(binding['tenant_id'],'sender') or message['sender_mailbox']!=content['sender']:
        raise ContractError('SENDER_IDENTITY_MISMATCH')
    if message['to']!=content['to'] or message['cc'] or message['bcc'] or message['headers']:raise ContractError('DESTINATION_OUTSIDE_SCOPE')
    if message['to']!=contract['scope']['to'] or contract['scope']['cc'] or contract['scope']['bcc']:raise ContractError('DESTINATION_OUTSIDE_SCOPE')
    def verified_bytes(ref):
        value=blob_bytes.get(ref['blob_id'])
        if not isinstance(value,bytes) or sha256(value)!=ref['sha256'] or len(value)!=uint63(ref['byte_length']):raise ContractError('BLOB_INTEGRITY_FAILED')
        return value
    subject=verified_bytes(message['subject']);text=verified_bytes(message['body'])
    if subject!=content['subject'].encode('utf-8') or text!=content['body'].encode('utf-8'):raise ContractError('CONTENT_PROVENANCE_MISMATCH')
    if len(message['attachments'])!=1:raise ContractError('ATTACHMENT_PROVENANCE_MISMATCH')
    attachment=message['attachments'][0];artifact=attachment['artifact'];pdf=verified_bytes(artifact['bytes'])
    if attachment['filename']!='invoice.pdf' or pdf!=fixtures.invoice_pdf(binding['tenant_id']):raise ContractError('ATTACHMENT_PROVENANCE_MISMATCH')
    if artifact['tenant_id']!=binding['tenant_id'] or artifact['document_id']!=invoice['document_id'] or artifact['version_id']!=fixtures.child_id(binding['tenant_id'],'pdf-version'):
        raise ContractError('ARTIFACT_PROVENANCE_MISMATCH')
    if artifact['bytes']['media_type']!='application/pdf' or message['subject']['media_type']!='text/plain' or message['body']['media_type']!='text/plain':raise ContractError('MEDIA_TYPE_MISMATCH')
    if artifact['label']['tenant_id']!=binding['tenant_id'] or artifact['label']['client_ids']!=[invoice['client_id']] or message['label']['client_ids']!=[invoice['client_id']]:raise ContractError('CLIENT_OUTSIDE_SCOPE')
    provenance=fixtures.child_id(binding['root_id'],'fixture-provenance')
    if artifact['provenance_evidence_ids']!=[provenance] or message['label']['provenance']!=[provenance] or provenance not in package['evidence_manifest']['evidence_ids']:
        raise ContractError('ARTIFACT_PROVENANCE_MISMATCH')
    frozen=package['evidence_manifest']
    expected_objects={
        ('client',invoice['client_id']):invoice,
        ('invoice_version',invoice['invoice_version_id']):invoice,
        ('operation',binding['operation_id']):{'root_id':binding['root_id'],'slot':binding['effect_slot']},
        ('message_manifest_ref',fixtures.child_id(binding['root_id'],'message')):message,
    }
    if len(frozen['object_universe'])!=len(expected_objects):raise ContractError('FROZEN_OBJECT_MISMATCH')
    for obj in frozen['object_universe']:
        expected_object=expected_objects.get((obj['type'],obj['object_id']))
        if expected_object is None or obj['binding_digest']!=semantic_digest('fixture-object',expected_object):raise ContractError('FROZEN_OBJECT_MISMATCH')
    records=[record for record in (evidence_records or []) if record.get('evidence_id')==provenance]
    if concrete and len(records)!=1:raise ContractError('PROVENANCE_EVIDENCE_REQUIRED')
    for record in records:
        validate_record(record,'Evidence')
        expected_receipt=fixtures.rendering_evidence(binding['tenant_id'],binding['root_id'],message,contract)
        for key in ('tenant_id','evidence_id','fact','truth','writer_id','source_version','source_scope','integrity_digest','verifier_digest','dependencies','invalidation_revision'):
            if record[key]!=expected_receipt[key]:raise ContractError('RENDERING_RECEIPT_MISMATCH',key)
        if not _time(record['observed_at'])<=_time(record['ingested_at'])<=_time(now)<_time(record['expires_at']):raise ContractError('EVIDENCE_EXPIRED')
    body=verified_bytes(binding['payload'])
    if len(body)!=uint63(str(operation['request_bytes'])):raise ContractError('REQUEST_BYTE_COUNT_MISMATCH')
    expected={'from':message['sender_mailbox'],'to':message['to'],'cc':[],'bcc':[],'subject':subject.decode('utf-8'),'text':text.decode('utf-8'),'attachments':[{'filename':attachment['filename'],'content':base64.b64encode(pdf).decode('ascii')}]}
    if strict_loads(body)!=expected or canonical(expected)!=body:raise ContractError('REVIEW_DISPATCH_BYTES_MISMATCH')
    commitment=request_commitment(body,binding['adapter_config_digest'],action['adapter'],message['sender_identity_id'])
    if commitment!=binding['request_digest']:raise ContractError('REQUEST_DIGEST_MISMATCH')
    configuration=operation['manifest'].get('_fixture_config',{})
    if set(configuration)-{'profile','fault'} or configuration.get('profile') not in ('qualified_fake','conservative_fake') or configuration.get('fault') not in ('accept','drop_response','delay_response'):
        raise ContractError('UNREGISTERED_ADAPTER_CONFIGURATION')
    if sha256(canonical({'provider':'fixture-v1','profile':configuration['profile']}))!=binding['adapter_config_digest']:raise ContractError('ADAPTER_CONFIG_MISMATCH')
    # Approval facts are read from durable records, and then restricted to one
    # exact operation. Database membership/policy/revocation gates run again.
    valid=[]
    for approval in approvals:
        if approval.get('operation_id')!=binding['operation_id'] or approval.get('decision')!='APPROVE':continue
        if approval.get('tenant_id')!=binding['tenant_id'] or approval.get('binding_digest')!=operation['binding_digest'] or str(approval.get('policy_epoch'))!=binding['policy_epoch']:
            raise ContractError('APPROVAL_BINDING_MISMATCH')
        if _time(now)>=_time(approval['retry_until']) or _time(now)>=_time(contract['deadline']):raise ContractError('APPROVAL_EXPIRED')
        if operation.get('state') in ('PROPOSED','RESERVED') and _time(now)>=_time(approval['commit_before']):raise ContractError('APPROVAL_EXPIRED')
        if uint63(str(approval['max_request_bytes']))<len(body) or uint63(str(approval['max_attempts']))<=uint63(str(operation.get('attempt_count','0'))):raise ContractError('APPROVAL_LIMIT_EXCEEDED')
        valid.append(approval)
    if concrete and len(valid)!=1:raise ContractError('APPROVAL_REQUIRED')
    facts={('exact_approval_valid',(('operation',binding['operation_id']),)):'TRUE'} if concrete else {}
    return validate_ir(package['ir'],domain,package['evidence_manifest'],[action],facts=facts,contract=contract,concrete=concrete,
        quantities={action['quantities_function']:lambda node,definition:{'send_ops':'1','attempt_calls':'1','app_egress_bytes':str(len(body))}},
        footprints={action['footprint_function']:lambda node,definition:[{'tenant_id':binding['tenant_id'],'client_id':invoice['client_id'],'destination':message['to'][0],'fields':['invoice_number','currency','total_amount_minor','client_name'],'channel':'email','document_id':invoice['document_id']}]})
