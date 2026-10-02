import json
from copy import deepcopy
from pathlib import Path
import pytest
from steerarco.contracts import ContractError, MAX_UINT63, canonical, checked_add, check_transition, digest, int64, normalize, strict_loads, uint63, validate_record

ROOT=Path(__file__).resolve().parents[2]

@pytest.mark.parametrize('raw',['{"a":"x","a":"y"}','{"a":"x","\\u0061":"y"}','{"x":1}','{"x":-0}','{"x":1e3}','{"x":NaN}','{"x":"\\ud800"}','{"é":"x"}'])
def test_strict_rejections(raw):
    with pytest.raises(ContractError):strict_loads(raw)

@pytest.mark.parametrize('value',['-0','+1','01','1e3','1.0','9223372036854775808',1,True,None])
def test_uint_rejections(value):
    with pytest.raises(ContractError):uint63(value)

def test_integer_boundaries():
    assert uint63(str(MAX_UINT63))==MAX_UINT63
    assert int64('-9223372036854775808')==-(1<<63)
    assert uint63('9007199254740993')==9007199254740993
    with pytest.raises(ContractError):int64('-9223372036854775809')
    with pytest.raises(ContractError):checked_add(MAX_UINT63,1)

def test_published_hash_vectors():
    for vector in json.loads((ROOT/'tests/hash_vectors.json').read_text()):
        assert digest(vector['kind'],vector['input'])==vector['expected']

def test_normalization_preserves_ordered_bytes():
    data={'to':['b@example.com','a@example.com','b@example.com'],'attachments':['b','a'],'args':['b','a'],'body':'e\u0301'}
    value=normalize(data)
    assert value['to']==['a@example.com','b@example.com']
    assert value['attachments']==['b','a'] and value['args']==['b','a']
    assert value['body']=='e\u0301' and data['to'][0]=='b@example.com'
    assert canonical({'10':'ten','2':'two'})==b'{"10":"ten","2":"two"}'

def test_schema_unknown_fields_and_type_mismatch():
    message=json.loads((ROOT/'examples/message.json').read_text())
    validate_record(message,'Message')
    message['trusted']=True
    with pytest.raises(ContractError):validate_record(message,'Message')
    with pytest.raises(ContractError):validate_record({'kind':'scalar','type':'boolean','value':'true'},'Term')

def test_examples_remain_wire_conformant():
    for file in (ROOT/'examples').glob('*.json'):
        value=json.loads(file.read_text())
        validate_record(value)

def test_operation_and_scheduler_guards():
    with pytest.raises(ContractError):check_transition('OPERATION','OUTCOME_UNKNOWN','CANCELLED_NO_ATTEMPT',{'no_durable_attempt','fenced'})
    with pytest.raises(ContractError):check_transition('NODE','UNKNOWN','READY',{'guard_true','concrete_validated'})
    with pytest.raises(ContractError):check_transition('NODE','CONDITIONAL','READY',{'guard_true'})
    check_transition('NODE','CONDITIONAL','READY',{'guard_true','inputs_bound','predecessors_succeeded','concrete_validated'})
    with pytest.raises(ContractError):check_transition('OPERATION','OUTCOME_UNKNOWN','ATTEMPT_STARTED',{'same_binding','current_gates','fenced','attempt_charged'})
    check_transition('OPERATION','OUTCOME_UNKNOWN','ATTEMPT_STARTED',{'qualified_replay','same_binding','current_gates','fenced','attempt_charged'})
    with pytest.raises(ContractError):check_transition('RUN','PAUSED_REVIEW','RUNNING',{'verified_input'})

def test_attempt_and_budget_shapes():
    uid='00000000-0000-4000-8000-000000000001';now='2026-10-02T00:00:00.000000Z'
    attempt=dict(schema_version='steerarco.attempt/1',tenant_id=uid,operation_id=uid,number='1',fence='0',request_digest='a'*64,started_at=now,ended_at=None,charged_bytes='100',outcome='STARTED')
    validate_record(attempt)
    attempt['number']='0'
    with pytest.raises(ContractError):validate_record(attempt)
    dims=dict(read_calls='0',write_ops='0',send_ops='0',attempt_calls='0',app_egress_bytes='0')
    scope=dict(schema_version='steerarco.budget_scope/1',tenant_id=uid,root_id=uid,scope_id=uid,parent_scope_id=None,revision='1',approved=dims,spent={**dims,'send_ops':'1'},held=dims)
    with pytest.raises(ContractError):validate_record(scope)

def test_scope_hierarchy_and_utf16_set_order():
    from steerarco.contracts import validate_budget_scopes
    uid='00000000-0000-4000-8000-000000000001'; childid='00000000-0000-4000-8000-000000000002'
    dims=dict(read_calls='2',write_ops='2',send_ops='1',attempt_calls='2',app_egress_bytes='200')
    zero={k:'0' for k in dims}
    root=dict(schema_version='steerarco.budget_scope/1',tenant_id=uid,root_id=uid,scope_id=uid,parent_scope_id=None,revision='1',approved=dims,spent=zero,held=zero)
    child={**root,'scope_id':childid,'parent_scope_id':uid}
    validate_budget_scopes([root,child])
    with pytest.raises(ContractError):validate_budget_scopes([{**root,'parent_scope_id':childid},child])
    with pytest.raises(ContractError):validate_budget_scopes([root,{**child,'root_id':childid}])
    assert normalize({'provenance':['\uE000','😀']})['provenance']==['😀','\uE000']
    with pytest.raises(ContractError):checked_add(MAX_UINT63+1,-1,signed=True)


@pytest.mark.parametrize('path,value',[
    (('client_id',),'00000000-0000-4000-8000-000000000001'),
    (('contact_id',),'00000000-0000-4000-8000-000000000002'),
    (('goal','args',0,'id'),'00000000-0000-4000-8000-000000000003'),
    (('goal','name'),'live.other_goal'),
    (('scope','to'),['other@example.com']),
    (('scope','source_fields'),['invoice_number','currency']),
    (('scope','allowed_actions',0,'digest'),'f'*64),
    (('budgets','send_ops'),'2'),
    (('limits','max_continuations'),'1'),
    (('deadline',),'2026-10-02T02:00:00.000000Z'),
    (('freshness','max_sync_age_seconds'),'120'),
    (('recovery','automatic_restore'),False),
])
def test_material_task_mutations_are_never_normalized_equivalent(path,value):
    from steerarco.contracts import semantic_digest
    original=json.loads((ROOT/'examples/task.json').read_text());changed=deepcopy(original)
    parent=changed
    for key in path[:-1]:parent=parent[key]
    parent[path[-1]]=value
    validate_record(changed,'Contract')
    assert semantic_digest('task',original)!=semantic_digest('task',changed)
