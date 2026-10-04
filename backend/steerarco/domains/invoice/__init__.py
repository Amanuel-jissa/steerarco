"""Versioned synthetic invoice domain; compatibility imports remain in fixtures.py."""
from __future__ import annotations
import base64
import copy
import hashlib
import json
from pathlib import Path
from ..common import child_id, fixture_id, identities, now_plus

REPO = Path(__file__).resolve().parents[4]
TEMPLATES = Path(__file__).parent / 'templates'

# Protocol identity of the unchanged Phase-1 fixture algorithm. Moving its
# source must not invalidate durable execution packages or rendering receipts.
# Verified against SHA-256 of the checkpoint's backend/steerarco/fixtures.py.
# The enclosing approved package separately pins every current implementation
# file, including this compatibility declaration and the execution verifier.
LEGACY_FIXTURE_IMPLEMENTATION_DIGEST = '6dea360a257614715d94a31310be798f03fa33a602474338dedd11039966f7b7'

def catalog(tenant: str) -> dict:
    letter = next((n for n in ('a', 'b') if fixture_id(n, 'tenant') == tenant), None)
    if letter is None:
        raise ValueError('UNKNOWN_FIXTURE_TENANT')
    return dict(client_id=child_id(tenant, 'client'), client_name=f'Example Client {letter.upper()}',
                contact_id=child_id(tenant, 'contact'), mailbox=f'billing-{letter}@example.test',
                invoice_number=f'INV-{letter.upper()}-001', currency='USD', total_amount_minor='12500',
                invoice_version_id=child_id(tenant, 'invoice-version'), document_id=child_id(tenant, 'document'))


def seed_resources(conn, tenant: str, ids: dict, name: str) -> dict:
    """Unchanged Phase-1 synthetic catalog seed, invoked only by admin setup."""
    from psycopg.types.json import Jsonb
    conn.execute('INSERT INTO steerarco.clients VALUES(%s,%s,%s,1) ON CONFLICT DO NOTHING',
                 (tenant, ids['client'], 'Example Client ' + name.upper()))
    conn.execute('INSERT INTO steerarco.contacts VALUES(%s,%s,%s,%s,1) ON CONFLICT DO NOTHING',
                 (tenant, ids['client'], ids['contact'], f'billing-{name}@example.test'))
    conn.execute('INSERT INTO steerarco.invoice_versions VALUES(%s,%s,%s,%s,%s,%s,now(),true) ON CONFLICT DO NOTHING',
                 (tenant, ids['client'], ids['invoice'], ids['invoice'],
                  Jsonb({'invoice_number': f'INV-{name.upper()}-001', 'currency': 'USD', 'amount_minor': '12500',
                         'client_name': 'Example Client ' + name.upper(), 'description': 'Synthetic October consulting'}),
                  'fixture-v1'))
    conn.execute('INSERT INTO steerarco.current_invoice_pointer VALUES(%s,%s,%s,1,%s,true) ON CONFLICT DO NOTHING',
                 (tenant, ids['client'], ids['invoice'], Jsonb({'client_id': ids['client'], 'source': 'synthetic-v1'})))
    return catalog(tenant)


def read_projection_queries() -> dict[str, str]:
    """Legacy invoice projection declarations; caller retains RLS/read gates."""
    return {'invoices': 'SELECT * FROM steerarco.invoice_versions',
            'invoice_pointers': 'SELECT * FROM steerarco.current_invoice_pointer'}

def invoice_pdf(tenant: str) -> bytes:
    """Small deterministic valid PDF; fixed fixture, no network/fonts/volatile metadata."""
    inv = catalog(tenant)
    content = f'BT /F1 18 Tf 50 740 Td ({inv["invoice_number"]}) Tj 0 -32 Td ({inv["client_name"]}) Tj 0 -32 Td (USD 125.00) Tj ET'.encode('ascii')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length '+str(len(content)).encode()+b' >>\nstream\n'+content+b'\nendstream']
    pdf = bytearray(b'%PDF-1.4\n%SteerArco synthetic fixture\n'); offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf)); pdf.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    xref = len(pdf); pdf.extend(f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode())
    for offset in offsets:
        pdf.extend(f'{offset:010} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(pdf)

def contract(tenant: str, actor: str, root: str, payload: dict | None = None) -> dict:
    if payload is not None: validate_payload(payload)
    c = json.loads((TEMPLATES / 'task.json').read_text())
    inv = catalog(tenant)
    c.update(tenant_id=tenant, root_id=root, owner_id=actor, client_id=inv['client_id'], contact_id=inv['contact_id'], deadline=now_plus(3600))
    c['goal']['args'][0]['id'] = child_id(root, 'send')
    c['scope'].update(client_ids=[inv['client_id']], document_ids=[inv['document_id']], to=[inv['mailbox']],source_fields=['invoice_number','currency','total_amount_minor','client_name'])
    c['budgets'].update(read_calls='20', write_ops='2', send_ops='1', attempt_calls='6', app_egress_bytes='20000')
    if payload is not None:
        # New envelope tasks reserve explicit, human-confirmed capacity for
        # bounded governed model requests under the same root account.
        c['budgets'].update(attempt_calls='12', app_egress_bytes='262144')
    c['freshness'].update(mode='SNAPSHOT', snapshot_invoice_version=inv['invoice_version_id'])
    c['scope']['allowed_actions']=[registry()[1]['action']]+[a for a in c['scope']['allowed_actions'] if a['name']!='mail.send']
    return c

def message(tenant: str, root: str, refs: dict) -> dict:
    inv = catalog(tenant)
    label = dict(tenant_id=tenant, sensitivity='CONFIDENTIAL',client_ids=[inv['client_id']],restrictions=['single_client','review_required'],provenance=[child_id(root,'fixture-provenance')])
    artifact = dict(schema_version='steerarco.artifact/1',tenant_id=tenant,document_id=inv['document_id'],version_id=child_id(tenant,'pdf-version'),bytes=refs['attachment'],label=label,provenance_evidence_ids=[child_id(root,'fixture-provenance')])
    return dict(schema_version='steerarco.message/1',tenant_id=tenant,root_id=root,sender_identity_id=child_id(tenant,'sender'),sender_mailbox='accounts@example.test',to=[inv['mailbox']],cc=[],bcc=[],subject=refs['subject'],body=refs['body'],attachments=[dict(artifact=artifact,filename='invoice.pdf')],headers={},invoice_version_id=inv['invoice_version_id'],catalog_revision='1',label=label)

def content(tenant: str) -> dict:
    inv=catalog(tenant)
    return dict(sender='accounts@example.test',to=[inv['mailbox']],cc=[],bcc=[],subject=f'Invoice {inv["invoice_number"]}',body=f'Hello {inv["client_name"]},\n\nPlease find your approved invoice attached. Total: USD 125.00.\n\nAccounts team\n')

def request_bytes(tenant: str) -> bytes:
    c=content(tenant)
    value={'from':c['sender'],'to':c['to'],'cc':[],'bcc':[],'subject':c['subject'],'text':c['body'],'attachments':[{'filename':'invoice.pdf','content':base64.b64encode(invoice_pdf(tenant)).decode('ascii')} ]}
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')

def plan(tenant: str, root: str, contract_digest: str, policy_epoch: str='1') -> dict:
    p=json.loads((TEMPLATES / 'ir_concrete_send_segment.json').read_text())
    p.update(tenant_id=tenant,root_id=root,plan_id=child_id(root,'plan'),contract_digest=contract_digest,policy_epoch=policy_epoch,compiler_version='m1-fixed-fixture/1')
    p['nodes'][0].update(node_id=child_id(root,'send-node'),barrier='HUMAN_REVIEW',conditional=True)
    p['nodes'][0]['inputs'][0]['client_id']=catalog(tenant)['client_id']
    p['nodes'][0]['bindings']['message']['object_id']=child_id(root,'message')
    p['nodes'][0]['guard']['args'][0]['id']=child_id(root,'send')
    p['segment_goal']['args'][0]['id']=child_id(root,'send')
    return p

def registry() -> tuple[dict,dict]:
    """Pinned local action; derive its digest from its full reviewed definition."""
    from ...contracts import semantic_digest
    action=json.loads((TEMPLATES/'action_mail_send.json').read_text())
    action['inputs'][0]['client_id']=None
    action['adapter']={'name':'fixture.http','version':'1','digest':hashlib.sha256(b'fixture-provider-v1-persistent-key-equality').hexdigest()}
    action['retry_profile']='CONSERVATIVE_EXTERNAL'
    definition=copy.deepcopy(action);definition['action'].pop('digest')
    action['action']['digest']=semantic_digest('action',definition)
    domain=json.loads((TEMPLATES/'domain_concrete_send_fixture.json').read_text())
    domain['name']='invoice.m1_fixed_fixture';domain['actions']=[action['action']]
    domain['predicates'].append({'name':'fixture.rendered_invoice','argument_types':['invoice_version'],'category':'OBSERVED','trusted_writer_ids':['fixture.renderer'],'closed_world_eligible':False})
    domain['package_code_digest']=LEGACY_FIXTURE_IMPLEMENTATION_DIGEST
    return domain,action

def execution_package(tenant: str,root: str,c: dict,msg: dict) -> dict:
    from ...contracts import semantic_digest
    domain,action=registry();p=plan(tenant,root,semantic_digest('task',c))
    node=p['nodes'][0];node.update(action=action['action'],inputs=action['inputs'],barrier='NONE',conditional=False)
    node['bindings']['operation']={'kind':'object','type':'operation','object_id':child_id(root,'send')}
    inv=catalog(tenant); evidence_id=child_id(root,'fixture-provenance')
    manifest={'schema_version':'steerarco.evidence_manifest/1','tenant_id':tenant,'root_id':root,'object_universe':[], 'evidence_ids':[evidence_id],'closed_world_scopes':[],'captured_at':now_plus(),'policy_epoch':'1','contract_revision':'1'}
    for typ,oid,body in [('client',inv['client_id'],inv),('invoice_version',inv['invoice_version_id'],inv),('operation',child_id(root,'send'),{'root_id':root,'slot':'invoice-send-primary'}),('message_manifest_ref',child_id(root,'message'),msg)]:
        manifest['object_universe'].append({'object_id':oid,'type':typ,'tenant_id':tenant,'client_id':inv['client_id'],'resource_version_id':None,'label':msg['label'],'binding_digest':semantic_digest('fixture-object',body)})
    p['domain_digest']=semantic_digest('domain',domain);p['evidence_digest']=semantic_digest('evidence-manifest',manifest)
    return {'ir':p,'domain':domain,'action':action,'evidence_manifest':manifest}


def validate_execution(op: dict,c: dict,approved: bool=False):
    from ...contracts import semantic_digest, ContractError
    from ...native_validator import validate_ir
    p=op['plan'];inv=catalog(op['tenant_id']);domain,action=registry()
    if p['domain']!=domain or p['action']!=action:raise ContractError('UNREVIEWED_ACTION')
    facts={('exact_approval_valid',(('operation',op['operation_id']),)):'TRUE'} if approved else {}
    return validate_ir(p['ir'],p['domain'],p['evidence_manifest'],[p['action']],facts=facts,contract=c,concrete=approved,quantities={'mail.logical_send_quantities':lambda n,a:{'send_ops':'1','attempt_calls':'1','app_egress_bytes':op['request_bytes']}},footprints={'mail.exact_footprint':lambda n,a:[{'tenant_id':op['tenant_id'],'client_id':inv['client_id'],'destination':op['manifest']['to'][0],'fields':c['scope']['source_fields'],'channel':'email','document_id':inv['document_id']}]})

def rendering_evidence(tenant: str,root: str,msg: dict,c: dict) -> dict:
    from ...contracts import semantic_digest
    artifact=msg['attachments'][0]['artifact']
    recipe={'invoice':catalog(tenant),'output_sha256':artifact['bytes']['sha256'],'output_byte_length':artifact['bytes']['byte_length'],'renderer_code_sha256':LEGACY_FIXTURE_IMPLEMENTATION_DIGEST,'fixture_only':True}
    return {'schema_version':'steerarco.evidence/1','tenant_id':tenant,'evidence_id':child_id(root,'fixture-provenance'),'fact':{'name':'fixture.rendered_invoice','args':[{'kind':'object','type':'invoice_version','id':catalog(tenant)['invoice_version_id']}]},'truth':'TRUE','writer_id':'fixture.renderer','source_version':catalog(tenant)['invoice_version_id'],'source_scope':'synthetic local invoice; '+semantic_digest('rendering-receipt',recipe),'observed_at':now_plus(),'ingested_at':now_plus(),'expires_at':c['deadline'],'integrity_digest':artifact['bytes']['sha256'],'verifier_digest':recipe['renderer_code_sha256'],'dependencies':[],'invalidation_revision':'1'}


def validate_payload(payload: dict) -> dict:
    from ...contracts import ContractError, canonical
    if not isinstance(payload, dict) or set(payload) - {'schema_version', 'profile', 'fault'}:
        raise ContractError('INVALID_DOMAIN_PAYLOAD')
    if payload.get('schema_version') != 'steerarco.invoice.task/1':
        raise ContractError('UNSUPPORTED_DOMAIN_PAYLOAD_VERSION')
    if payload.get('profile', 'qualified_fake') not in ('qualified_fake', 'conservative_fake'):
        raise ContractError('UNREGISTERED_ADAPTER_CONFIGURATION')
    if payload.get('fault', 'accept') not in ('accept', 'drop_response', 'delay_response'):
        raise ContractError('UNREGISTERED_ADAPTER_CONFIGURATION')
    canonical(payload)
    return copy.deepcopy(payload)


def domain() -> dict:
    return registry()[0]


def actions() -> list[dict]:
    return [registry()[1]]


def pddl() -> dict:
    here = Path(__file__).parent
    return {'domain': (here / 'domain.pddl').read_text(),
            'problem_template': (here / 'problem.pddl').read_text(),
            'object_parameters': {'send': 'operation', 'message': 'message'},
            'calls': [['mail.send', ['send', 'message']]]}


def manifest() -> dict:
    from .. import source_digest
    model, action = registry()
    return {
        'schema_version': 'steerarco.domain_package/1', 'name': 'invoice', 'version': '1',
        'payload_schema': 'steerarco.invoice.task/1',
        'implementation': {'name': 'steerarco.domains.invoice', 'version': '1',
                           'digest': source_digest(Path(__file__).parent)},
        'domain': model, 'actions': [action], 'pddl': pddl(),
        'types': ['client', 'invoice_version', 'operation', 'message_manifest_ref'],
        'constraints': ['one approved tenant invoice', 'exact current permission and immutable approval',
                        'renderer and complete request bytes verified at both execution boundaries'],
        'resource_scopes': ['catalog client/contact/invoice', 'controlled PDF blob', 'one invoice mailbox'],
        'evidence_requirements': ['fixture.rendered_invoice', 'exact_approval_valid', 'live.mail_accepted'],
        'tools': [{
            'name': 'mail.send', 'version': '1', 'action': action['action'],
            'implementation': action['adapter'],
            'arguments': {'operation': 'anchored operation', 'message': 'anchored message_manifest_ref'},
            'footprint': 'exact mailbox, client, invoice fields, PDF document and immutable request payload',
            'permissions': ['current root owner approval', 'SEND', 'READ_SOURCE', 'recipient permission'],
            'approval': 'one exact immutable operation binding with reviewed bytes and bounded attempts',
            'deadline': 'root deadline and approval commit_before/retry_until',
            'charges': {'send_ops': '1', 'attempt_calls': '1', 'app_egress_bytes': 'actual request bytes'},
            'observer': 'fixture.renderer', 'outcome_verifier': 'mail.acceptance_verifier',
            'failure_classes': ['verified accepted', 'verified no effect', 'outcome unknown'],
            'reconciliation': 'durable provider key and request equality; unknown holds remain',
            'retry': 'qualified same operation replay only; current gates and original root budgets',
            'recovery': 'IRREVERSIBLE: accepted email cannot be restored',
        }],
        'recovery_limitations': ['mail acceptance is not delivery', 'no rollback of accepted email',
                                 'controlled document restore requires unchanged head and unexpired authority'],
    }


def build_gateway(application):
    from .gateway import InvoiceAdapter
    return InvoiceAdapter(application)


def effect_slots():
    return ['invoice-send-primary', 'document-overwrite']


def configuration(payload):
    validate_payload(payload)
    return {'profile': payload.get('profile', 'qualified_fake'), 'fault': payload.get('fault', 'accept')}
