from copy import deepcopy
import json
from pathlib import Path
import random
import pytest
from steerarco.contracts import ContractError, semantic_digest
from steerarco.semantics import Model, State, Limits, TRUE, FALSE, UNKNOWN, CONFLICT, evaluate, verified_evidence_state
from steerarco.native_validator import NativeEvaluator, validate_ir

ROOT=Path(__file__).resolve().parents[2]
def fixture():
    load=lambda name:json.loads((ROOT/'examples'/name).read_text())
    return load('domain_concrete_send_fixture.json'),load('evidence_manifest.json'),load('ir_concrete_send_segment.json'),load('action_mail_send.json')

def simple_model():
    domain,manifest,_,_=fixture()
    domain['predicates']=[{'name':'modeled.p','argument_types':[],'category':'MODELED','trusted_writer_ids':[],'closed_world_eligible':True}, {'name':'modeled.q','argument_types':[],'category':'MODELED','trusted_writer_ids':[],'closed_world_eligible':False}, {'name':'approved','argument_types':[],'category':'AUTHORITY','trusted_writer_ids':['review_service'],'closed_world_eligible':False}]
    domain['fluents']=[{'name':'count','argument_types':[],'type':'int64','minimum':'-10','maximum':'100','commutative_increments':True}]
    return Model(domain,manifest)

def atom(name='modeled.p'):return {'op':'atom','name':name,'args':[]}
def scalar(value,typ='int64'):return {'kind':'scalar','type':typ,'value':str(value)}

def test_kleene_absence_conflict_and_typed_quantifiers():
    model=simple_model();state=State()
    assert evaluate(atom(),model,state)==UNKNOWN
    assert evaluate(atom(),model,State(complete_keys=frozenset({('modeled.p',())})))==FALSE
    assert evaluate(atom('approved'),model,State(complete_keys=frozenset({('approved',())})))==UNKNOWN
    assert evaluate({'op':'not','arg':atom()},model,State(facts={('modeled.p',()):CONFLICT}))==UNKNOWN
    for op,expected in [('forall',TRUE),('exists',FALSE)]:
        domain=deepcopy(model.domain);domain['types'].append({'name':'empty','parent':None,'refinement_checker':None})
        empty=Model(domain,model.manifest)
        assert evaluate({'op':op,'type':'empty','variable':'x','body':atom()},empty,state)==expected
    formula={'op':'forall','type':'operation','variable':'x','body':{'op':'equal','left':{'kind':'var','name':'x','type':'operation'},'right':{'kind':'var','name':'x','type':'operation'}}}
    assert evaluate(formula,model,state)==TRUE
    with pytest.raises(ContractError):model.term({'kind':'var','name':'x','type':'operation'},state)

def test_nominal_anchor_tenant_and_cycles():
    domain,manifest,_,_=fixture()
    obj=manifest['object_universe'][0]
    with pytest.raises(ContractError):Model(domain,manifest).term({'kind':'object','type':'operation','id':obj['object_id']},State())
    broken=deepcopy(manifest);broken['object_universe'][0]['tenant_id']='00000000-0000-4000-8000-000000000001'
    with pytest.raises(ContractError):Model(domain,broken)
    domain['types'][0]['parent']=domain['types'][0]['name']
    with pytest.raises(ContractError):Model(domain,manifest)

def test_effect_prestate_atomicity_and_authority():
    model=simple_model();state=State(facts={('modeled.p',()):FALSE},fluents={('count',()):1})
    effects=[{'op':'add_fact','name':'modeled.p','args':[]},{'op':'when','guard':atom(),'effects':[{'op':'assign','fluent':'count','value':scalar(10)}]},{'op':'increment','fluent':'count','value':scalar(2)}]
    result=model.predict_success(effects,state)
    assert result.fluents[('count',())]==3 and state.facts[('modeled.p',())]==FALSE
    assert NativeEvaluator(model).apply(effects,state)==result
    for invalid in [
        [{'op':'add_fact','name':'approved','args':[]}],
        [{'op':'add_fact','name':'modeled.p','args':[]},{'op':'remove_fact','name':'modeled.p','args':[]}],
        [{'op':'assign','fluent':'count','value':scalar(2)},{'op':'increment','fluent':'count','value':scalar(1)}],
        [{'op':'when','guard':atom('modeled.q'),'effects':[]}],
        [{'op':'increment','fluent':'count','value':scalar(100)}]
    ]:
        with pytest.raises(ContractError):model.predict_success(invalid,state)
        with pytest.raises(ContractError):NativeEvaluator(model).apply(invalid,state)
    assert state.fluents[('count',())]==1

def test_bounds_and_empty_grounding():
    model=simple_model();formula=atom()
    for _ in range(34):formula={'op':'not','arg':formula}
    with pytest.raises(ContractError):model.evaluate(formula,State())
    with pytest.raises(ContractError):NativeEvaluator(model).evaluate(formula,State())
    with pytest.raises(ContractError):model.ground({'x':'string'})
    assert len(model.ground({'x':'operation'}))==1

def test_differential_bounded_formulas():
    randomizer=random.Random(104729);model=simple_model();native=NativeEvaluator(model)
    def make(depth):
        if depth==0 or randomizer.randrange(3)==0:return atom(randomizer.choice(['modeled.p','modeled.q']))
        op=randomizer.choice(['and','or','not'])
        return {'op':'not','arg':make(depth-1)} if op=='not' else {'op':op,'args':[make(depth-1) for _ in range(randomizer.randrange(4))]}
    for _ in range(200):
        state=State(facts={(p,()):randomizer.choice([TRUE,FALSE,UNKNOWN,CONFLICT]) for p in ['modeled.p','modeled.q']})
        formula=make(5)
        assert model.evaluate(formula,state)==native.evaluate(formula,state)

def concrete_fixture():
    domain,manifest,ir,action=fixture()
    ir['domain_digest']=semantic_digest('domain',domain);ir['evidence_digest']=semantic_digest('evidence-manifest',manifest)
    oid=next(o['object_id'] for o in manifest['object_universe'] if o['type']=='operation')
    ir['nodes'][0]['bindings']['operation']={'kind':'object','type':'operation','object_id':oid}
    facts={('exact_approval_valid',(('operation',oid),)):TRUE}
    quantities={action['quantities_function']:lambda n,a:{'send_ops':'1','attempt_calls':'1','app_egress_bytes':'1000'}}
    footprints={action['footprint_function']:lambda n,a:[{'tenant_id':ir['tenant_id'],'client_id':manifest['object_universe'][0]['client_id'],'destination':'billing@example.com','fields':['invoice.total'],'channel':'email'}]}
    return domain,manifest,ir,action,dict(facts=facts,quantities=quantities,footprints=footprints)

def test_native_independently_recomputes_cost_and_rejects_mutants():
    domain,manifest,ir,action,kwargs=concrete_fixture()
    report=validate_ir(ir,domain,manifest,[action],**kwargs)
    assert report.quantities['send_ops']=='1' and report.cost==('1','1','1','0','1')
    for mutate in [lambda v:v['nodes'][0]['action'].update(digest='0'*64),lambda v:v['nodes'][0]['bindings']['message'].update(object_id='00000000-0000-4000-8000-000000000001'),lambda v:v['edges'].append({'from_node':v['nodes'][0]['node_id'],'to_node':v['nodes'][0]['node_id'],'from_port':None,'to_port':None,'kind':'CONTROL','condition':'SUCCEEDED'})]:
        bad=deepcopy(ir);mutate(bad)
        with pytest.raises(ContractError):validate_ir(bad,domain,manifest,[action],**kwargs)
    with pytest.raises(ContractError):validate_ir(ir,domain,manifest,[action],facts={})
    bad_action=deepcopy(action);bad_action['modeled_effects'][0]['name']='exact_approval_valid'
    with pytest.raises(ContractError):validate_ir(ir,domain,manifest,[bad_action],**kwargs)

def test_evidence_writer_dependencies_conflict():
    model=simple_model();_,manifest,_,_=fixture();eid=manifest['evidence_ids'][0]
    record={'schema_version':'steerarco.evidence/1','tenant_id':manifest['tenant_id'],'evidence_id':eid,'fact':{'name':'approved','args':[]},'truth':'TRUE','writer_id':'review_service','source_version':'1','source_scope':'fixture','observed_at':'2026-10-02T00:00:00.000000Z','ingested_at':'2026-10-02T00:00:01.000000Z','expires_at':'2026-10-03T00:00:00.000000Z','integrity_digest':'a'*64,'verifier_digest':'b'*64,'dependencies':[],'invalidation_revision':'0'}
    kwargs={'now':'2026-10-02T01:00:00.000000Z','verifiers':{'b'*64:lambda record:True},'dependency_versions':{eid:'1'}}
    assert verified_evidence_state(model,[record],**kwargs).facts[('approved',())]==TRUE
    for change in [{'writer_id':'planner'},{'expires_at':'2026-10-02T00:00:00.000000Z'},{'source_version':'2'},{'dependencies':[eid]}]:
        with pytest.raises(ContractError):verified_evidence_state(model,[{**record,**change}],**kwargs)

def test_unreachable_effects_are_still_typed_and_authority_checked():
    model=simple_model();state=State(facts={('modeled.p',()):FALSE})
    for child in [{'op':'add_fact','name':'approved','args':[]},{'op':'add_fact','name':'modeled.p','args':[{'kind':'var','type':'operation','name':'unbound'}]}]:
        effects=[{'op':'when','guard':atom(),'effects':[child]}]
        with pytest.raises(ContractError):model.predict_success(effects,state)
        with pytest.raises(ContractError):NativeEvaluator(model).apply(effects,state)

def test_future_outputs_are_explanatory_until_frozen():
    domain,manifest,ir,action,kwargs=concrete_fixture()
    from steerarco.contracts import semantic_digest
    pure=deepcopy(action);pure['action']={'name':'mail.prepare','version':'1','digest':'f'*64};pure['inputs']=[];pure['outputs']=deepcopy(action['inputs']);pure['parameter_types']={};pure['precondition']={'op':'and','args':[]};pure['modeled_effects']=[];pure['effect_class']='PURE'
    domain['actions'].append(pure['action']);ir['domain_digest']=semantic_digest('domain',domain)
    source=deepcopy(ir['nodes'][0]);source.update(node_id='00000000-0000-4000-8000-000000000001',action=pure['action'],inputs=[],outputs=pure['outputs'],bindings={},guard={'op':'and','args':[]},effect_slot=None)
    send=ir['nodes'][0];send['bindings']['message']={'kind':'output','node_id':source['node_id'],'port':'message'}
    ir['nodes'].insert(0,source);ir['edges']=[{'from_node':source['node_id'],'from_port':'message','to_node':send['node_id'],'to_port':'message','kind':'DATA','condition':'SUCCEEDED'}]
    assert validate_ir(ir,domain,manifest,[action,pure],concrete=False).valid
    with pytest.raises(ContractError):validate_ir(ir,domain,manifest,[action,pure],**kwargs)

def test_quantifier_instantiation_cap_and_effect_overflow():
    model=simple_model();domain=deepcopy(model.domain);domain['types'].append({'name':'entity','parent':None,'refinement_checker':None})
    for typ in domain['types']:
        if typ['name']!='entity':typ['parent']='entity'
    model=Model(domain,model.manifest);formula={'op':'and','args':[]}
    for index in range(7):formula={'op':'forall','type':'entity','variable':'x'+str(index),'body':formula}
    with pytest.raises(ContractError,match='QUANTIFIER_LIMIT'):model.evaluate(formula,State(),limits=Limits(max_nodes=50000))
    state=State(fluents={('count',()):1})
    effects=[{'op':'increment','fluent':'count','value':scalar(9223372036854775807)}]
    with pytest.raises(ContractError,match='INTEGER_OVERFLOW'):model.predict_success(effects,state)
    with pytest.raises(ContractError,match='INTEGER_OVERFLOW'):NativeEvaluator(model).apply(effects,state)


def test_layout_revision_cannot_change_execution_or_hide_semantic_mutation():
    from steerarco.contracts import canonical,validate_record
    domain,manifest,ir,action,kwargs=concrete_fixture()
    report=validate_ir(ir,domain,manifest,[action],**kwargs);original=canonical(ir)
    layout=json.loads((ROOT/'examples/layout.json').read_text())
    layout['semantic_digest']=report.semantic_digest
    layout['revision']='2';layout['nodes'][0].update(x=-500.5,y=1234,collapsed=True)
    validate_record(layout,'Layout')
    assert canonical(ir)==original
    assert validate_ir(ir,domain,manifest,[action],**kwargs)==report
    with pytest.raises(ContractError):validate_record({**ir,'layout':layout},'IR')
    changed=deepcopy(ir);changed['nodes'][0]['guard']={'op':'not','arg':changed['nodes'][0]['guard']}
    assert semantic_digest('ir',changed)!=layout['semantic_digest']
    with pytest.raises(ContractError,match='PRECONDITION_NOT_TRUE'):
        validate_ir(changed,domain,manifest,[action],**kwargs)


def test_conditional_effects_read_prestate_in_both_orders():
    model=simple_model();state=State(facts={('modeled.p',()):FALSE,('modeled.q',()):FALSE})
    effects=[{'op':'add_fact','name':'modeled.p','args':[]},
             {'op':'when','guard':atom(),'effects':[{'op':'add_fact','name':'modeled.q','args':[]}]}]
    for ordered in (effects,list(reversed(effects))):
        for apply in (model.predict_success,NativeEvaluator(model).apply):
            result=apply(ordered,state)
            assert result.facts=={('modeled.p',()):TRUE,('modeled.q',()):FALSE}
    assert state.facts=={('modeled.p',()):FALSE,('modeled.q',()):FALSE}


def test_conflicting_trusted_observations_retain_conflict_in_any_order():
    base=simple_model();manifest=deepcopy(base.manifest)
    eid=manifest['evidence_ids'][0];other='00000000-0000-4000-8000-000000000001'
    manifest['evidence_ids'].append(other);model=Model(base.domain,manifest)
    record={'schema_version':'steerarco.evidence/1','tenant_id':manifest['tenant_id'],'evidence_id':eid,'fact':{'name':'approved','args':[]},'truth':'TRUE','writer_id':'review_service','source_version':'1','source_scope':'fixture','observed_at':'2026-10-02T00:00:00.000000Z','ingested_at':'2026-10-02T00:00:01.000000Z','expires_at':'2026-10-03T00:00:00.000000Z','integrity_digest':'a'*64,'verifier_digest':'b'*64,'dependencies':[],'invalidation_revision':'0'}
    opposing={**record,'evidence_id':other,'truth':'FALSE'}
    for records in ([record,opposing],[opposing,record]):
        state=verified_evidence_state(model,records,now='2026-10-02T01:00:00.000000Z',verifiers={'b'*64:lambda record:True})
        assert state.facts[('approved',())]==CONFLICT
        assert evaluate(atom('approved'),model,state)==UNKNOWN
