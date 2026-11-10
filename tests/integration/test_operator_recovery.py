"""Normal operator recovery commands; no caller SQL or invented evidence."""
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError
from steerarco.database import KernelError
from tests.integration.test_recovery import env,rows,sqlrun
from tests.integration.test_evaluation_application import application,create,action,review


def fixtures(env,x):
    # Synthetic fixture policy, installed by the disposable setup operator.
    with psycopg.connect(env['owner']) as conn:
        conn.execute("INSERT INTO steerarco.policy_versions SELECT tenant_id,2,body||'{\"evaluation_profile\":\"SIMULATOR\"}',repeat('b',64),now() FROM steerarco.policy_versions WHERE tenant_id=%s AND epoch=1",(x.h['tenant_id'],))
        conn.execute('UPDATE steerarco.tenants SET policy_epoch=2 WHERE tenant_id=%s',(x.h['tenant_id'],))


def simulate(x,name,payload,key=None):
    return x.human.mutate(x.h,'/v2/evaluation/simulator/'+name,key or str(uuid4()),payload)


def test_fixture_controls_require_protected_role_and_explicit_simulator_policy(env,tmp_path):
    x=application(env,tmp_path)
    with pytest.raises(KernelError,match='SIMULATOR_OPERATOR_REQUIRED'): simulate(x,'refresh_cases',{})
    fixtures(env,x)
    with pytest.raises(ContractError,match='AUTHORITY_SERVICE_REQUIRED'):
        x.agent_api.mutate(x.h,'/v2/evaluation/simulator/refresh_cases',str(uuid4()),{})
    with x.agent_api.db.connection(x.h['tenant_id'],x.h['principal_id']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT steerarco.evaluation_fixture_request('forged','refresh_cases','{}')")
    sqlrun(env,"UPDATE steerarco.trusted_case_heads SET valid_until=now()-interval '1 second' WHERE tenant_id=%s",(x.h['tenant_id'],))
    key=str(uuid4()); simulate(x,'refresh_cases',{},key)
    before=x.provider.read_counts(); result=simulate(x,'refresh_cases',{},key)
    assert result['status_only'] is True and before==x.provider.read_counts()
    assert x.human.read(x.h,'/v2/evaluation/cases')['items'][0]['fresh'] is True


def test_normal_recovery_unknown_notice_close_stop_and_late_receipt(env,tmp_path):
    x=application(env,tmp_path); fixtures(env,x); job=review(x,create(x)); root=job['job']['root_id']
    simulate(x,'fault',{'root_id':root,'role':'notice','mode':'lose_reply'})
    job=action(x,job,'run_workflow'); simulate(x,'processing',{'root_id':root,'state':'ISSUED'})
    job=action(x,job,'resume_workflow'); assert job['view']['acceptance']['email']=='OUTCOME_UNKNOWN'
    view=job['view']; job=action(x,job,'close_notice_unknown',{'expected_view_revision':view['view_revision'],
        'exposure_digest':view['liabilities']['exposure_digest'],'reason':'Synthetic supervised closure; no resend'})
    assert job['view']['disposition']=='CLOSED_UNCERTAIN'
    job=action(x,job,'observe_notice'); assert job['view']['acceptance']['email']=='SUCCEEDED'
    assert job['view']['goal']=='SATISFIED' and job['view']['disposition']=='CLOSED_UNCERTAIN'
    assert x.provider.counts()=={'calls':2,'effects':2}


def test_stop_account_before_first_reservation_and_owner_release(env,tmp_path):
    x=application(env,tmp_path); job=action(x,create(x),'prepare')
    assert 'stop_account' in job['view']['allowed_next_actions']
    stopped=action(x,job,'stop_account',{'expected_view_revision':job['view']['view_revision']})
    account=stopped['view']['liabilities']['account']; assert account['stopped'] is True
    x.human.mutate(x.h,'/v2/evaluation/authority/control/account_stop_release',str(uuid4()),{
        'account':x.context['account'],'environment':'simulator','expected_revision':account['revision']})
    assert x.human.status(x.h,job['job']['root_id'])['view']['liabilities']['account']['stopped'] is False


def test_unstarted_reprepare_preserves_identity_requires_fresh_approval_and_cannot_replace_started(env,tmp_path):
    x=application(env,tmp_path); job=action(x,create(x),'prepare'); root=job['job']['root_id']
    original=x.execution.snapshot(x.s,job['view']['bundle_id'])
    request={'expected_view_revision':job['view']['view_revision'],'job':x.create}
    key=str(uuid4()); replacement=x.human.mutate(x.h,'/v2/evaluation/jobs/'+root+'/reprepare',key,request)
    assert replacement['job']['root_id']!=root and replacement['view'] is None
    replacement=action(x,replacement,'prepare')
    snap=x.execution.snapshot(x.s,replacement['view']['bundle_id'])
    assert snap['entitlement']['intent_id']==original['entitlement']['intent_id'] and snap['approval'] is None
    assert x.human.mutate(x.h,'/v2/evaluation/jobs/'+root+'/reprepare',key,request)['job']['root_id']==replacement['job']['root_id']
    replacement=review(x,replacement); replacement=action(x,replacement,'run_workflow')
    with pytest.raises(KernelError,match='CONSUMED_INTENT_CANNOT_REPREPARE'):
        x.human.mutate(x.h,'/v2/evaluation/jobs/'+replacement['job']['root_id']+'/reprepare',str(uuid4()),
            {'expected_view_revision':replacement['view']['view_revision'],'job':x.create})
    assert x.provider.counts()['calls']==1


def test_payment_predicate_change_visible_and_cannot_change_approved_bytes(env,tmp_path):
    x=application(env,tmp_path); fixtures(env,x); job=review(x,create(x)); original=job['view']['bundle_digest']; root=job['job']['root_id']
    simulate(x,'payment_balance',{'root_id':root,'refundable_minor':'4000'})
    job=action(x,job,'refresh_payment')
    assert job['view']['payment_observation']['refundable_minor']=='4000'
    assert job['view']['bundle_digest']==original
    with pytest.raises(KernelError,match='PAYMENT_PREDICATE_FALSE'): action(x,job,'run_workflow')
    assert x.provider.counts()['calls']==0


def test_financial_configuration_checks_current_exposure_and_replay_is_status_only(env,tmp_path):
    x=application(env,tmp_path); first=x.human.read(x.h,'/v2/evaluation/admin')['items']
    job=create(x); window=next(w for w in first['windows'] if w['dimension_key']=='tenant')
    limit={k:window[k] for k in ('dimension_key','currency','window_id','starts_at','ends_at','timezone','recurrence')}
    p={'expected_configuration_digest':first['configuration_digest'],'limits':[{**limit,'approved':'90000','liability_ceiling':'90000'}]}
    with pytest.raises(KernelError,match='EXPOSURE_CHANGED'):
        x.human.mutate(x.h,'/v2/evaluation/authority/finance',str(uuid4()),p)
    p['expected_configuration_digest']=x.human.read(x.h,'/v2/evaluation/admin')['items']['configuration_digest']
    key=str(uuid4()); result=x.human.mutate(x.h,'/v2/evaluation/authority/finance',key,p)
    assert any(w['dimension_key']=='tenant' and w['approved']=='90000' for w in result['items']['windows'])
    assert x.human.mutate(x.h,'/v2/evaluation/authority/finance',key,p)==result
    with x.agent_api.db.connection(x.h['tenant_id'],x.h['principal_id']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute('SELECT steerarco.evaluation_configure_finance(%s,%s)',(str(uuid4()),Jsonb(p)))


def test_fixture_http_endpoints_use_authority_receipts_and_report_independent_counters(env,tmp_path):
    from tests.integration.test_evaluation_http import servers
    x=application(env,tmp_path); fixtures(env,x)
    with servers(env,x) as (h,api,broker,configs):
        status,receipt=h.request('/v2/evaluation/simulator/refresh_cases',{},key='refresh')
        assert status==200 and receipt['status_only'] is False
        assert h.request('/v2/evaluation/simulator/refresh_cases',{},key='refresh')[1]['status_only'] is True
        status,stats=h.request('/v2/evaluation/simulator')
        assert status==200 and stats['physical_mutations']=={'calls':'0','effects':'0'}
        assert stats['external_test']=='NOT_QUALIFIED'


def test_unavailable_readback_retains_unknown_refund_through_closure_and_late_fact(env,tmp_path):
    x=application(env,tmp_path,'refund_only'); fixtures(env,x); job=review(x,create(x)); root=job['job']['root_id']
    simulate(x,'read_availability',{'root_id':root,'role':'refund','available':False})
    job=action(x,job,'run_workflow')
    assert job['view']['execution']['refund']=='OUTCOME_UNKNOWN' and job['view']['goal']=='UNKNOWN'
    view=job['view']; assert any(l['liability']=='5000' for l in view['liabilities']['limits'])
    job=action(x,job,'close_unknown',{'expected_view_revision':view['view_revision'],'exposure_digest':view['liabilities']['exposure_digest'],
        'reason':'Synthetic owner closure while readback is unavailable'})
    assert job['view']['disposition']=='CLOSED_UNCERTAIN' and job['view']['goal']=='UNKNOWN'
    simulate(x,'read_availability',{'root_id':root,'role':'refund','available':True})
    simulate(x,'processing',{'root_id':root,'state':'ISSUED'})
    job=action(x,job,'observe_refund')
    assert job['view']['financial_processing']=='ISSUED' and job['view']['disposition']=='CLOSED_UNCERTAIN'
    assert job['view']['goal']=='INCIDENT' and x.provider.counts()=={'calls':1,'effects':1}


def test_http_simulation_uses_explicit_synthetic_scenario_without_provider_io(env,tmp_path):
    from tests.integration.test_evaluation_http import servers
    x=application(env,tmp_path)
    draft=rows(env,'SELECT draft_id FROM steerarco.workflow_drafts WHERE tenant_id=%s',(x.h['tenant_id'],))[0]
    counts=x.provider.counts();reads=x.provider.read_counts()
    with servers(env,x) as (human,*_):
        status,result=human.request('/v2/evaluation/workflows/simulate',{
            'draft_id':str(draft['draft_id']),'scenario':'notice_unknown','amount_minor':'5000'})
        assert status==200,result
        assert result['simulation']['trace'][-1]['node_id']=='notice_unknown'
        assert result['simulation']['creates_authority'] is False
        assert result['simulation']['provider_calls']=='0'
        status,_=human.request('/v2/evaluation/workflows/simulate',{'draft_id':str(draft['draft_id'])})
        assert status==422
    assert x.provider.counts()==counts and x.provider.read_counts()==reads
