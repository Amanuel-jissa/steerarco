"""Mutation tests at the reviewed-byte / broker dispatch boundary."""
from copy import deepcopy
import hashlib
import pytest
from steerarco import fixtures
from steerarco.contracts import ContractError, canonical, semantic_digest
from steerarco.execution_validation import request_commitment, validate_operation_execution


def prepared():
    tenant=fixtures.fixture_id('a','tenant');actor=fixtures.fixture_id('a','human');root=fixtures.child_id(tenant,'validation-test')
    contract=fixtures.contract(tenant,actor,root)
    if 'client_name' not in contract['scope']['source_fields']:contract['scope']['source_fields'].append('client_name')
    blobs={}
    def ref(name,data,media):
        uid=fixtures.child_id(root,name);blobs[uid]=data
        return {'blob_id':uid,'storage_generation':fixtures.child_id(uid,'generation'),'sha256':hashlib.sha256(data).hexdigest(),'byte_length':str(len(data)),'media_type':media}
    content=fixtures.content(tenant)
    refs={'subject':ref('subject',content['subject'].encode(),'text/plain'),'body':ref('body',content['body'].encode(),'text/plain'),'attachment':ref('attachment',fixtures.invoice_pdf(tenant),'application/pdf')}
    message=fixtures.message(tenant,root,refs);package=fixtures.execution_package(tenant,root,contract,message)
    payload=ref('request',fixtures.request_bytes(tenant),'application/json');config={'profile':'qualified_fake','fault':'accept'}
    config_digest=hashlib.sha256(canonical({'provider':'fixture-v1','profile':config['profile']})).hexdigest()
    binding={'mode':'FORWARD','reconciles_operation_id':None,'tenant_id':tenant,'root_id':root,'scope_id':fixtures.child_id(root,'scope'),'operation_id':fixtures.child_id(root,'send'),'effect_slot':'invoice-send-primary','generation':'1','node_id':fixtures.child_id(root,'send-node'),'action':package['action']['action'],'contract_revision':'1','plan_revision':'1','policy_epoch':'1','manifest_digest':semantic_digest('message',message),'request_digest':request_commitment(blobs[payload['blob_id']],config_digest,package['action']['adapter'],message['sender_identity_id']),'payload':payload,'adapter_config_digest':config_digest,'provider_key':'sa1-'+root}
    op={k:binding[k] for k in ('tenant_id','root_id','scope_id','operation_id','node_id','contract_revision','plan_revision','policy_epoch','request_digest','adapter_config_digest','provider_key','generation')}
    op.update(binding=binding,binding_digest=semantic_digest('operation-binding',binding),manifest={**message,'_fixture_config':config},plan=package,request_bytes=payload['byte_length'],slot_name=binding['effect_slot'],action_digest=binding['action']['digest'],payload_resource_id=payload['blob_id'],state='PROPOSED',attempt_count='0')
    approval={'tenant_id':tenant,'operation_id':op['operation_id'],'decision':'APPROVE','binding_digest':op['binding_digest'],'policy_epoch':'1','retry_until':contract['deadline'],'commit_before':contract['deadline'],'max_attempts':'3','max_request_bytes':op['request_bytes']}
    evidence=fixtures.rendering_evidence(tenant,root,message,contract)
    return op,contract,[approval],{'blob_bytes':blobs,'now':fixtures.now_plus(2),'evidence_records':[evidence]}


def test_exact_runtime_fixture_package_is_concretely_validated():
    op,c,approvals,kwargs=prepared()
    report=validate_operation_execution(op,c,approvals,**kwargs)
    assert report.concrete and report.quantities['send_ops']=='1'
    assert report.cost[0]=='4'


@pytest.mark.parametrize('mutate',[
    lambda op,c,a,k:op['manifest']['to'].__setitem__(0,'other@example.test'),
    lambda op,c,a,k:op['manifest'].__setitem__('sender_identity_id',fixtures.child_id(op['tenant_id'],'evil-sender')),
    lambda op,c,a,k:op['manifest']['attachments'][0].__setitem__('filename','different.pdf'),
    lambda op,c,a,k:k['blob_bytes'].__setitem__(op['binding']['payload']['blob_id'],b'{}'),
    lambda op,c,a,k:op.__setitem__('scope_id',fixtures.child_id(op['root_id'],'other-scope')),
    lambda op,c,a,k:op['plan']['ir']['nodes'][0]['bindings']['operation'].__setitem__('object_id',fixtures.child_id(op['root_id'],'other-send')),
    lambda op,c,a,k:k['evidence_records'][0].__setitem__('writer_id','planner'),
    lambda op,c,a,k:k.__setitem__('evidence_records',[]),
    lambda op,c,a,k:a[0].__setitem__('binding_digest','0'*64),
    lambda op,c,a,k:op['plan']['action'].__setitem__('precondition',{'op':'and','args':[]}),
])
def test_review_dispatch_and_provenance_mutations_block(mutate):
    op,c,approvals,kwargs=prepared();mutate(op,c,approvals,kwargs)
    with pytest.raises(ContractError):validate_operation_execution(op,c,approvals,**kwargs)


def test_disclosure_fields_recomputed_instead_of_copying_permission_scope():
    op,c,approvals,kwargs=prepared();c['scope']['source_fields'].remove('client_name')
    op['plan']['ir']['contract_digest']=semantic_digest('task',c)
    with pytest.raises(ContractError,match='FIELD_OUTSIDE_SCOPE'):validate_operation_execution(op,c,approvals,**kwargs)


def test_request_digest_commits_adapter_sender_and_exact_bytes():
    op,c,approvals,kwargs=prepared();binding=op['binding'];body=kwargs['blob_bytes'][binding['payload']['blob_id']];adapter=op['plan']['action']['adapter'];sender=op['manifest']['sender_identity_id']
    original=request_commitment(body,binding['adapter_config_digest'],adapter,sender)
    assert original!=request_commitment(body+b' ',binding['adapter_config_digest'],adapter,sender)
    assert original!=request_commitment(body,binding['adapter_config_digest'],{**adapter,'version':'2'},sender)
    assert original!=request_commitment(body,binding['adapter_config_digest'],adapter,fixtures.child_id(sender,'other'))
