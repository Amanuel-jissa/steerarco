"""Curated, synthetic M1 inputs. No production identity provider is implemented here."""
from __future__ import annotations
import base64
import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, NAMESPACE_DNS, uuid5

REPO = Path(__file__).resolve().parents[2]

def fixture_id(tenant: str, kind: str) -> str:
    return str(uuid5(NAMESPACE_DNS, f'steerarco.fixture:{tenant}:{kind}'))

def child_id(parent: str, kind: str) -> str:
    return str(uuid5(UUID(parent), kind))

def now_plus(seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')

def identities() -> list[dict]:
    return [dict(name=f'Tenant {name.upper()} {kind}', token=f'local-{kind}-{name}',
                 tenant_id=fixture_id(name, 'tenant'), principal_id=fixture_id(name, kind),
                 kind='HUMAN' if kind == 'human' else 'AGENT')
            for name in ('a', 'b') for kind in ('human', 'agent')]

def catalog(tenant: str) -> dict:
    letter = next((n for n in ('a', 'b') if fixture_id(n, 'tenant') == tenant), None)
    if letter is None:
        raise ValueError('UNKNOWN_FIXTURE_TENANT')
    return dict(client_id=child_id(tenant, 'client'), client_name=f'Example Client {letter.upper()}',
                contact_id=child_id(tenant, 'contact'), mailbox=f'billing-{letter}@example.test',
                invoice_number=f'INV-{letter.upper()}-001', currency='USD', total_amount_minor='12500',
                invoice_version_id=child_id(tenant, 'invoice-version'), document_id=child_id(tenant, 'document'))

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

def contract(tenant: str, actor: str, root: str) -> dict:
    c = json.loads((REPO / 'examples/task.json').read_text())
    inv = catalog(tenant)
    c.update(tenant_id=tenant, root_id=root, owner_id=actor, client_id=inv['client_id'], contact_id=inv['contact_id'], deadline=now_plus(3600))
    c['goal']['args'][0]['id'] = child_id(root, 'send')
    c['scope'].update(client_ids=[inv['client_id']], document_ids=[inv['document_id']], to=[inv['mailbox']],source_fields=['invoice_number','currency','total_amount_minor','client_name'])
    c['budgets'].update(read_calls='20', write_ops='2', send_ops='1', attempt_calls='6', app_egress_bytes='20000')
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
    p=json.loads((REPO / 'examples/ir_concrete_send_segment.json').read_text())
    p.update(tenant_id=tenant,root_id=root,plan_id=child_id(root,'plan'),contract_digest=contract_digest,policy_epoch=policy_epoch,compiler_version='m1-fixed-fixture/1')
    p['nodes'][0].update(node_id=child_id(root,'send-node'),barrier='HUMAN_REVIEW',conditional=True)
    p['nodes'][0]['inputs'][0]['client_id']=catalog(tenant)['client_id']
    p['nodes'][0]['bindings']['message']['object_id']=child_id(root,'message')
    p['nodes'][0]['guard']['args'][0]['id']=child_id(root,'send')
    p['segment_goal']['args'][0]['id']=child_id(root,'send')
    return p

def registry() -> tuple[dict,dict]:
    """Pinned local action; derive its digest from its full reviewed definition."""
    from .contracts import semantic_digest
    action=json.loads((REPO/'examples/action_mail_send.json').read_text())
    action['inputs'][0]['client_id']=None
    action['adapter']={'name':'fixture.http','version':'1','digest':hashlib.sha256(b'fixture-provider-v1-persistent-key-equality').hexdigest()}
    action['retry_profile']='CONSERVATIVE_EXTERNAL'
    definition=copy.deepcopy(action);definition['action'].pop('digest')
    action['action']['digest']=semantic_digest('action',definition)
    domain=json.loads((REPO/'examples/domain_concrete_send_fixture.json').read_text())
    domain['name']='invoice.m1_fixed_fixture';domain['actions']=[action['action']]
    domain['predicates'].append({'name':'fixture.rendered_invoice','argument_types':['invoice_version'],'category':'OBSERVED','trusted_writer_ids':['fixture.renderer'],'closed_world_eligible':False})
    domain['package_code_digest']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return domain,action

def execution_package(tenant: str,root: str,c: dict,msg: dict) -> dict:
    from .contracts import semantic_digest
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
    from .contracts import semantic_digest, ContractError
    from .native_validator import validate_ir
    p=op['plan'];inv=catalog(op['tenant_id']);domain,action=registry()
    if p['domain']!=domain or p['action']!=action:raise ContractError('UNREVIEWED_ACTION')
    facts={('exact_approval_valid',(('operation',op['operation_id']),)):'TRUE'} if approved else {}
    return validate_ir(p['ir'],p['domain'],p['evidence_manifest'],[p['action']],facts=facts,contract=c,concrete=approved,quantities={'mail.logical_send_quantities':lambda n,a:{'send_ops':'1','attempt_calls':'1','app_egress_bytes':op['request_bytes']}},footprints={'mail.exact_footprint':lambda n,a:[{'tenant_id':op['tenant_id'],'client_id':inv['client_id'],'destination':op['manifest']['to'][0],'fields':c['scope']['source_fields'],'channel':'email','document_id':inv['document_id']}]})

def rendering_evidence(tenant: str,root: str,msg: dict,c: dict) -> dict:
    from .contracts import semantic_digest
    artifact=msg['attachments'][0]['artifact']
    recipe={'invoice':catalog(tenant),'output_sha256':artifact['bytes']['sha256'],'output_byte_length':artifact['bytes']['byte_length'],'renderer_code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'fixture_only':True}
    return {'schema_version':'steerarco.evidence/1','tenant_id':tenant,'evidence_id':child_id(root,'fixture-provenance'),'fact':{'name':'fixture.rendered_invoice','args':[{'kind':'object','type':'invoice_version','id':catalog(tenant)['invoice_version_id']}]},'truth':'TRUE','writer_id':'fixture.renderer','source_version':catalog(tenant)['invoice_version_id'],'source_scope':'synthetic local invoice; '+semantic_digest('rendering-receipt',recipe),'observed_at':now_plus(),'ingested_at':now_plus(),'expires_at':c['deadline'],'integrity_digest':artifact['bytes']['sha256'],'verifier_digest':recipe['renderer_code_sha256'],'dependencies':[],'invalidation_revision':'1'}
