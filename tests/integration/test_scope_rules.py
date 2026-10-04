"""Real PostgreSQL policy revisions, tenant isolation and durable root accounting."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError, semantic_digest
from steerarco.database import Database, fixture_ids, KernelError
from steerarco.fixtures import contract
from steerarco.domains import resolve
from steerarco.package_registry import PackageRegistry
from steerarco.scope_rules import ScopeRules, narrow_contract
from tests.integration.test_recovery import env, rows, sqlrun, ledger
from tests.unit.test_scope_policy import policy, proposal
from tests.integration.test_package_registry import envelope, MODEL_ENDPOINT


def service(env, *, agent=False, other=False):
    ids = fixture_ids('b') if other else env['ids']
    identity = {'tenant_id': ids['tenant'], 'principal_id': ids['agent' if agent else 'human'],
                'kind': 'AGENT' if agent else 'HUMAN'}
    return ScopeRules(SimpleNamespace(db=env['db'])), identity


def publish(rules, identity, value, key=None):
    return rules.mutate(identity, '/policies', key or str(uuid4()),
        {'expected_revision': rules.current(identity)['revision'], 'policy': value})


def bound_task(env, *, allow_model=False):
    rules, identity = service(env); ids = env['ids']; root, scope = str(uuid4()), str(uuid4())
    c = contract(ids['tenant'], ids['human'], root); value = policy(c)
    value['actions'] += ['task.observe', 'model.request']
    if allow_model:value['destinations'].append(MODEL_ENDPOINT)
    value['budgets'] = c['budgets']; value['budgets']['read_calls'] = '5'
    publish(rules, identity, value)
    footprint = proposal(action='mail.send', permission='send', package='invoice',
        recipients=c['scope']['to'], document_ids=c['scope']['document_ids'])
    if allow_model:footprint['destinations'].append(MODEL_ENDPOINT)
    c = rules.compile_contract(identity, c, footprint)
    env['db'].command(ids['tenant'], ids['human'], 'draft', str(uuid4()), {
        'root_id': root, 'scope_id': scope, 'contract': c,
        'contract_digest': semantic_digest('task', c), 'budgets': c['budgets'], 'deadline': c['deadline']})
    binding = rules.bind_task(identity, root, footprint, str(uuid4()))
    env['db'].command(ids['tenant'], ids['human'], 'confirm', str(uuid4()), {
        'root_id': root, 'expected_revision': '1', 'contract_digest': semantic_digest('task', c),
        'challenge_digest': semantic_digest('test-challenge', root)})
    return rules, identity, root, scope, c, footprint, binding, value


def attached_agent(env, root, scope, c):
    ids=env['ids'];registry=PackageRegistry(env['db'])
    registry.install(ids['tenant'],ids['human'],resolve('invoice').manifest(),str(uuid4()))
    proposed=registry.propose(ids['tenant'],ids['agent'],envelope(model_policy=True),str(uuid4()))
    env['db'].command(ids['tenant'],ids['human'],'delegate',str(uuid4()),{
        'root_id':root,'parent_scope_id':scope,'scope_id':str(uuid4()),'principal_id':ids['agent'],
        'scope':c['scope'],'budgets':c['budgets']})
    registry.bind(ids['tenant'],ids['human'],proposed['proposal_id'],root,semantic_digest('task',c),str(uuid4()))
    return registry


def test_publish_uses_existing_immutable_policy_history_and_current_entitlements(env):
    rules, identity = service(env); value = policy(); key = str(uuid4())
    before = rules.current(identity); payload = {'expected_revision': before['revision'], 'policy': value}
    result = rules.mutate(identity, '/policies', key, payload)
    assert rules.mutate(identity, '/policies', key, payload) == result
    assert int(result['revision']) == int(before['revision']) + 1
    history = rows(env, 'select body,digest from steerarco.policy_versions where tenant_id=%s order by epoch', (identity['tenant_id'],))
    assert len(history) >= 2 and history[-1]['body']['send'] is True
    assert history[-1]['body']['docs'] is True
    assert history[-1]['digest'] == result['digest']
    with pytest.raises(KernelError, match='VERSION_CHANGED'):
        rules.mutate(identity, '/policies', str(uuid4()), payload)
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        rules.mutate(identity, '/policies', key, {**payload, 'policy': {**value, 'name': 'changed'}})
    _, agent = service(env, agent=True)
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        publish(rules, agent, value)
    with pytest.raises(psycopg.errors.RaiseException, match='IMMUTABLE_RECORD'):
        sqlrun(env, "update steerarco.policy_versions set body='{}' where tenant_id=%s", (identity['tenant_id'],))


def test_wrong_tenant_cannot_read_binding_or_templates(env):
    rules, identity, root, _, _, _, _, _ = bound_task(env)
    rules.mutate(identity, '/templates', str(uuid4()), {'name': 'Private preset', 'expected_revision': '0', 'policy': policy()})
    _, other = service(env, other=True)
    with pytest.raises(KernelError, match='NOT_FOUND'):
        rules.configuration_binding(other, root)
    assert rules.read(other, '/templates') == {'templates': []}
    assert rules.current(other)['policy'] is None


def test_template_revision_race_is_atomic_and_does_not_change_policy_or_budgets(env):
    rules, identity = service(env); name = 'Race-'+uuid4().hex; value = policy()
    before = rules.current(identity)['revision']
    def attempt(_):
        try:
            return rules.mutate(identity, '/templates', str(uuid4()),
                {'name': name, 'expected_revision': '0', 'policy': value})
        except KernelError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(attempt, range(2)))
    assert sum(isinstance(item, dict) for item in results) == 1
    assert 'VERSION_CHANGED' in results
    assert rules.current(identity)['revision'] == before
    assert len(rows(env, 'select * from steerarco.scope_rule_templates where tenant_id=%s and name=%s', (identity['tenant_id'], name))) == 1
    with pytest.raises(psycopg.errors.RaiseException, match='IMMUTABLE_RECORD'):
        sqlrun(env, 'update steerarco.scope_rule_templates set name=%s where tenant_id=%s and name=%s', ('forged',identity['tenant_id'],name))


def test_preview_creates_no_authority_effects_or_ledger_entries(env):
    rules, identity, root, scope, c, footprint, binding, _ = bound_task(env)
    before = ledger(env, scope, 'read_calls')
    attempts_before = rows(env, 'select count(*) as n from steerarco.attempts')[0]['n']
    for _ in range(4):
        result = rules.mutate(identity, '/policies/preview', str(uuid4()), {'proposal': footprint, 'root_id': root})
        assert result['decision'] == 'REVIEW_REQUIRED' and result['authorization'] is False
    assert ledger(env, scope, 'read_calls') == before
    assert rows(env, 'select count(*) as n from steerarco.attempts')[0]['n'] == attempts_before
    assert rules.configuration_binding(identity, root) == {k: binding[k] for k in ('revision','digest','policy_epoch')}
    with pytest.raises(ContractError, match='APPROVAL_REQUIRED'):
        rules.check(identity, footprint, root_id=root, require_approval=True)
    with pytest.raises(ContractError, match='UNSUPPORTED_SCOPE_PROPOSAL'):
        rules.preview(identity, {**footprint, 'approval': {'trusted': True}}, root)


def test_policy_change_invalidates_binding_and_never_resets_original_root_budget(env):
    rules, identity, root, scope, c, footprint, binding, value = bound_task(env)
    ids = env['ids']
    assert ledger(env, scope, 'read_calls')['approved'] == 5
    env['db'].command(ids['tenant'], ids['human'], 'read', str(uuid4()), {'root_id': root, 'expected_revision': '1'})
    assert ledger(env, scope, 'read_calls')['spent'] == 1
    rules.check(identity, footprint, root_id=root, binding={k: binding[k] for k in ('revision','digest','policy_epoch')})
    broadened = deepcopy(value); broadened['budgets']['read_calls'] = '100'; broadened['repositories'].append('production/repository')
    publish(rules, identity, broadened)
    with pytest.raises(ContractError, match='SCOPE_RULES_DENIED.*POLICY_REVISION_CHANGED'):
        rules.check(identity, footprint, root_id=root, binding=binding)
    result = rules.preview(identity, {**footprint, 'repository': 'production/repository'}, root)
    assert result['decision'] == 'DENIED' and 'CONFIRMED_REPOSITORY_OUTSIDE_POLICY' in result['reason_codes']
    assert ledger(env, scope, 'read_calls') == {'approved': 5, 'spent': 1, 'held': 0}
    with pytest.raises(psycopg.errors.RaiseException, match='IMMUTABLE_RECORD'):
        sqlrun(env, "update steerarco.root_scope_rule_bindings set proposal='{}' where root_id=%s", (root,))


def test_direct_database_commands_cannot_publish_unenforceable_rules(env):
    rules, identity = service(env); bad = policy(); bad['allow_shell'] = True
    with env['db'].connection(identity['tenant_id'],identity['principal_id']) as conn:
        with pytest.raises(psycopg.errors.RaiseException, match='UNSUPPORTED_SCOPE_RULE'):
            conn.execute('select steerarco.scope_rules_command(%s,%s,%s)',
                ('publish', str(uuid4()), Jsonb({'expected_revision': rules.current(identity)['revision'], 'policy': bad})))


def test_forged_unbound_forward_operation_rolls_back_effect_slot_and_preserves_holds(env):
    rules, identity, _, _, _, _, _, value = bound_task(env)
    ids=env['ids']; root,scope=str(uuid4()),str(uuid4())
    c=narrow_contract(contract(ids['tenant'],ids['human'],root),value)
    env['db'].command(ids['tenant'],ids['human'],'draft',str(uuid4()),{
        'root_id':root,'scope_id':scope,'contract':c,'contract_digest':semantic_digest('task',c),
        'budgets':c['budgets'],'deadline':c['deadline']})
    payload = env['store'].register_bytes(identity['tenant_id'], b'{}', 'application/json')
    before = ledger(env, scope, 'send_ops'); operation = str(uuid4())
    with psycopg.connect(env['owner']) as conn:
        conn.execute("select set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)", (identity['tenant_id'],identity['principal_id']))
        with pytest.raises(psycopg.errors.RaiseException, match='MISSING_POLICY_BINDING'):
            conn.execute('select steerarco.local_operation(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (identity['tenant_id'],root,scope,operation,'forged-forward','FORWARD',payload['blob_id'],Jsonb({'action':{'name':'mail.send'}}),'mail.send/1',c['deadline']))
    assert rows(env, 'select operation_id from steerarco.operations where operation_id=%s', (operation,)) == []
    assert rows(env, "select slot_name from steerarco.effect_slots where root_id=%s and slot_name='forged-forward'", (root,)) == []
    assert rows(env, 'select * from steerarco.attempts where operation_id=%s', (operation,)) == []
    assert ledger(env, scope, 'send_ops') == before


def test_current_policy_blocks_reserved_operation_without_resetting_durable_accounting(env):
    rules,identity,root,scope,c,footprint,binding,value=bound_task(env)
    payload=env['store'].register_bytes(identity['tenant_id'],b'{}','application/json')
    operation=str(uuid4())
    with psycopg.connect(env['owner']) as conn:
        conn.execute("select set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",(identity['tenant_id'],identity['principal_id']))
        conn.execute('select steerarco.lock_chain(%s,%s,%s)',(identity['tenant_id'],root,scope))
        conn.execute('select steerarco.local_operation(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            (identity['tenant_id'],root,scope,operation,'frozen-forward','FORWARD',payload['blob_id'],Jsonb({'action':{'name':'mail.send'}}),'mail.send/1',c['deadline']))
        conn.execute("select steerarco.ledger_hold(%s,%s,%s,%s,NULL,'send_ops',1)",(identity['tenant_id'],root,scope,operation))
        conn.execute("update steerarco.operations set state='RESERVED' where operation_id=%s",(operation,))
    assert ledger(env,scope,'send_ops')['held']==1
    publish(rules,identity,value)
    with psycopg.connect(env['owner']) as conn:
        conn.execute("select set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",(identity['tenant_id'],identity['principal_id']))
        with pytest.raises(psycopg.errors.RaiseException,match='POLICY_REVISION_CHANGED'):
            conn.execute("update steerarco.operations set state='DISPATCH_COMMITTED' where operation_id=%s",(operation,))
    assert rows(env,'select state from steerarco.operations where operation_id=%s',(operation,))==[{'state':'RESERVED'}]
    assert rows(env,'select * from steerarco.attempts where operation_id=%s',(operation,))==[]
    assert ledger(env,scope,'send_ops')['held']==1 and ledger(env,scope,'send_ops')['spent']==0


def test_revoked_owner_cannot_reuse_ui_identity_to_change_policy(env):
    rules, identity = service(env)
    sqlrun(env, 'update steerarco.memberships set revoked_at=now() where tenant_id=%s and principal_id=%s', (identity['tenant_id'],identity['principal_id']))
    try:
        with pytest.raises(KernelError, match='POLICY_DENIED'):
            rules.current(identity)
    finally:
        sqlrun(env, 'update steerarco.memberships set revoked_at=null where tenant_id=%s and principal_id=%s', (identity['tenant_id'],identity['principal_id']))


def test_model_destination_denial_rolls_back_admission_and_original_root_charges(env):
    rules,identity,root,scope,c,_,_,_=bound_task(env)
    registry=attached_agent(env,root,scope,c);ids=env['ids']
    before=ledger(env,scope,'attempt_calls');bytes_before=ledger(env,scope,'app_egress_bytes')
    request={'schema_version':'steerarco.model_request/1','endpoint':MODEL_ENDPOINT,'model':'local-test',
        'request_digest':'a'*64,'request_bytes':'256','output_max_bytes':'1024'}
    with pytest.raises(KernelError,match='SCOPE_RULES_DENIED'):
        registry.command(ids['tenant'],ids['agent'],'model_charge',str(uuid4()),{'root_id':root,'request':request})
    assert rows(env,'select * from steerarco.agent_model_requests where root_id=%s',(root,))==[]
    assert ledger(env,scope,'attempt_calls')==before and ledger(env,scope,'app_egress_bytes')==bytes_before


def test_model_admission_and_observation_use_same_original_ledger_and_dedup(env):
    rules,identity,root,scope,c,_,_,_=bound_task(env,allow_model=True)
    registry=attached_agent(env,root,scope,c);ids=env['ids']
    observed=registry.command(ids['tenant'],ids['agent'],'observe',str(uuid4()),{'root_id':root})
    assert observed['charged_read_calls']=='1' and ledger(env,scope,'read_calls')['spent']==1
    request={'schema_version':'steerarco.model_request/1','endpoint':MODEL_ENDPOINT,'model':'local-test',
        'request_digest':'b'*64,'request_bytes':'256','output_max_bytes':'1024'}
    key=str(uuid4());admitted=registry.command(ids['tenant'],ids['agent'],'model_charge',key,{'root_id':root,'request':request})
    assert admitted['admitted'] is True
    assert registry.command(ids['tenant'],ids['agent'],'model_charge',key,{'root_id':root,'request':request})['admitted'] is False
    assert ledger(env,scope,'attempt_calls')['spent']==1 and ledger(env,scope,'app_egress_bytes')['spent']==1280
    assert len(rows(env,'select * from steerarco.agent_model_requests where root_id=%s',(root,)))==1


def test_observation_rule_revocation_blocks_direct_registry_read_without_charge(env):
    rules,identity,root,scope,c,_,_,value=bound_task(env)
    registry=attached_agent(env,root,scope,c);ids=env['ids']
    restricted=deepcopy(value);restricted['prohibited_actions']=['task.observe']
    # Freeze the selected denial into a fresh task, rather than bypassing the
    # independent policy-epoch rejection tested above.
    publish(rules,identity,restricted)
    before=ledger(env,scope,'read_calls')
    with pytest.raises(KernelError,match='POLICY_REVISION_CHANGED'):
        registry.command(ids['tenant'],ids['agent'],'observe',str(uuid4()),{'root_id':root})
    assert ledger(env,scope,'read_calls')==before
    assert rows(env,"select * from steerarco.events where root_id=%s and kind='agent.observation_permitted'",(root,))==[]


def test_restricted_service_broker_reads_only_dispatch_policy_and_cannot_publish(env):
    rules,identity,root,_,_,footprint,binding,_=bound_task(env)
    login='scope_broker_'+uuid4().hex[:12];password=uuid4().hex
    with psycopg.connect(env['owner'],autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login),sql.Literal(password)))
        conn.execute(sql.SQL('GRANT steerarco_broker TO {}').format(sql.Identifier(login)))
    broker_dsn=make_conninfo(**{**conninfo_to_dict(env['owner']),'user':login,'password':password})
    broker_rules=ScopeRules(SimpleNamespace(db=Database(broker_dsn)))
    service_identity={'tenant_id':identity['tenant_id'],'principal_id':env['ids']['service'],'kind':'SERVICE'}
    expected={k:binding[k] for k in ('revision','digest','policy_epoch')}
    assert broker_rules.current(service_identity)['policy_epoch']==binding['policy_epoch']
    assert broker_rules.configuration_binding(service_identity,root)==expected
    assert broker_rules.check(service_identity,footprint,root_id=root,binding=expected)['decision']=='REVIEW_REQUIRED'
    with pytest.raises(KernelError,match='POLICY_DENIED'):
        broker_rules.read(service_identity,'/templates')
    with pytest.raises(KernelError,match='POLICY_DENIED'):
        broker_rules.current(identity)
    with pytest.raises(KernelError,match='POLICY_DENIED'):
        broker_rules.mutate(service_identity,'/policies',str(uuid4()),{
            'expected_revision':binding['revision'],'policy':policy()})
