"""REQ-27: the same durable status and current policy reach every caller."""
from copy import deepcopy
import json
import os
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb
import pytest

from steerarco.contracts import ContractError
from steerarco.database import KernelError
from steerarco.evaluation.api_contracts import validate
from steerarco.evaluation.bundles import Bundles
from tests.integration.test_recovery import env, sqlrun, rows
from tests.integration.test_workflow_runtime import published_job, at_refund, resume
from tests.integration.test_exact_bundles import approve_reserve
from tests.integration.test_qualified_recovery import unknown_notice, close_notice


def decision(view, action):
    return next(d for d in view['action_decisions'] if d['action'] == action)


def approval(x, view):
    return {'bundle_id':x.bundle, 'digest':view['bundle_digest'],
            'challenge_digest':x.snapshot['bundle']['challenge_digest'], 'expected_view_revision':view['view_revision']}


def test_projection_revision_is_shared_stable_and_does_not_grant_authority_to_api_or_broker(env, tmp_path):
    x = published_job(env, tmp_path); x.runner.run(x.s, x.bundle)
    human = x.api.view(x.h, x.bundle)
    api = Bundles(env['runtime_db']).view(x.h, x.bundle)
    broker = x.execution.view(x.s, x.bundle)
    assert human['view_revision'] == api['view_revision'] == broker['view_revision']
    assert human == x.api.view(x.h, x.bundle)
    assert decision(human,'approve_bundle') == {'action':'approve_bundle','allowed':True,'reason':'ALLOWED'}
    assert decision(api,'approve_bundle')['reason'] == decision(broker,'approve_bundle')['reason'] == 'AUTHORITY_SERVICE_REQUIRED'
    for view in (human, api, broker):
        assert view['allowed_next_actions'] == [d['action'] for d in view['action_decisions'] if d['allowed']]
        assert validate(view,'JobView') == view
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        Bundles(env['runtime_db']).approve_view(x.h, approval(x,human), str(uuid4()))


def test_read_only_human_scope_exposes_status_without_action_permissions(env,tmp_path):
    x=published_job(env,tmp_path); at_refund(x)
    viewer={**x.h,'principal_id':str(uuid4())}
    contract=rows(env,'SELECT body FROM steerarco.contract_revisions WHERE tenant_id=%s AND root_id=%s',
                  (x.h['tenant_id'],x.root))[0]['body']
    x.authority.command(x.h,'control','membership',str(uuid4()),{'principal_id':viewer['principal_id'],
        'kind':'HUMAN','role':'viewer','expected_revision':'0',
        'entitlement':{'evaluation':True,'client_ids':[contract['client_id']]}})
    x.authority.command(x.h,'kernel','delegate',str(uuid4()),{'root_id':x.root,'scope_id':str(uuid4()),
        'parent_scope_id':x.scope,'principal_id':viewer['principal_id'],'scope':contract['scope'],'budgets':contract['budgets']})
    view=Bundles(env['runtime_db']).view(viewer,x.bundle)
    assert view['allowed_next_actions']==['inspect_evidence']
    assert decision(view,'run_workflow')['reason']=='READ_ONLY_ROLE'


def test_stale_human_view_cannot_approve_and_same_receipt_returns_current_view(env, tmp_path):
    x = published_job(env, tmp_path); x.runner.run(x.s, x.bundle)
    first = x.api.view(x.h, x.bundle)
    x.broker.refresh_payment(x.s, x.bundle)
    with pytest.raises(KernelError, match='VIEW_REVISION_CHANGED'):
        x.authority.command(x.h,'evaluation','approve',str(uuid4()),approval(x,first))
    current = x.api.view(x.h, x.bundle); assert int(current['view_revision']) > int(first['view_revision'])
    key = str(uuid4()); payload = approval(x,current)
    approved = x.authority.command(x.h,'evaluation','approve',key,payload)
    assert int(approved['view_revision']) > int(current['view_revision'])
    assert decision(approved,'reserve_branch')['allowed']
    assert x.authority.command(x.h,'evaluation','approve',key,payload) == approved
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        x.authority.command(x.h,'evaluation','approve',key,{**payload,'expected_view_revision':approved['view_revision']})
    assert x.provider.counts()['calls'] == 0


def test_current_revocation_and_expiration_change_action_reasons_and_view_revision(env, tmp_path):
    x = published_job(env, tmp_path); at_refund(x)
    before = x.api.view(x.h,x.bundle)
    assert decision(before,'run_workflow')['allowed']
    with env['runtime_db'].connection(x.h['tenant_id'],x.h['principal_id']) as conn:
        conn.execute("SELECT steerarco.operator_narrow('workflow_role_revoke',%s)",
                     (Jsonb({'principal_id':x.h['principal_id'],'capability':'job_approver'}),))
    revoked = x.api.view(x.h,x.bundle)
    assert int(revoked['view_revision']) > int(before['view_revision'])
    assert decision(revoked,'run_workflow')['reason'] == 'JOB_APPROVER_REQUIRED'
    y = published_job(env,tmp_path); at_refund(y)
    sqlrun(env,"UPDATE steerarco.payment_eligibility SET valid_until=now()-interval '1 second' WHERE tenant_id=%s",(y.h['tenant_id'],))
    stale = y.api.view(y.h,y.bundle)
    assert stale['payment_observation']['fresh'] is False
    assert decision(stale,'run_workflow')['reason'] == 'STALE_PAYMENT_EVIDENCE'
    assert decision(stale,'refresh_payment')['allowed']


def test_projection_and_reservation_share_real_financial_and_ancestor_capacity_checks(env, tmp_path):
    x = published_job(env,tmp_path); x.runner.run(x.s,x.bundle)
    view = x.api.view(x.h,x.bundle)
    x.authority.command(x.h,'evaluation','approve',str(uuid4()),approval(x,view))
    sqlrun(env,"UPDATE steerarco.financial_windows SET approved=1000 WHERE tenant_id=%s AND dimension_key='tenant'",(x.h['tenant_id'],))
    blocked = x.api.view(x.h,x.bundle)
    assert decision(blocked,'reserve_branch')['reason'] == 'MONEY_BUDGET_EXCEEDED'
    with pytest.raises(KernelError, match='MONEY_BUDGET_EXCEEDED'):
        x.api.command(x.h,'reserve',str(uuid4()),{'bundle_id':x.bundle})
    sqlrun(env,"UPDATE steerarco.financial_windows SET approved=100000 WHERE tenant_id=%s AND dimension_key='tenant'",(x.h['tenant_id'],))
    sqlrun(env,"UPDATE steerarco.tenant_quotas SET approved=0 WHERE tenant_id=%s AND dimension='send_ops'",(x.h['tenant_id'],))
    assert decision(x.api.view(x.h,x.bundle),'reserve_branch')['reason'] == 'BUDGET_EXCEEDED'
    with pytest.raises(KernelError, match='BUDGET_EXCEEDED'):
        x.api.command(x.h,'reserve',str(uuid4()),{'bundle_id':x.bundle})


def test_stop_blocks_future_work_but_keeps_bounded_historical_actions(env,tmp_path):
    x=published_job(env,tmp_path); at_refund(x); x.runner.run(x.s,x.bundle)
    env['db'].command(x.h['tenant_id'],x.h['principal_id'],'cancel',str(uuid4()),{'root_id':x.root})
    view=x.api.view(x.h,x.bundle)
    assert view['disposition']=='STOPPED'
    assert not decision(view,'run_workflow')['allowed']
    assert decision(view,'observe_refund')['allowed']
    with env['runtime_db'].connection(x.h['tenant_id'],x.h['principal_id']) as conn:
        conn.execute("SELECT steerarco.operator_narrow('tenant_stop','{}')")
    global_stop=x.api.view(x.h,x.bundle)
    assert global_stop['tenant_stopped'] and decision(global_stop,'observe_refund')['allowed']
    assert decision(global_stop,'stop_tenant')['reason']=='ALREADY_STOPPED'


def test_schema_and_shared_projection_preserve_pending_closed_and_late_facts(env,tmp_path):
    x=published_job(env,tmp_path); x.runner.run(x.s,x.bundle)
    views=[x.api.view(x.h,x.bundle)]
    approve_reserve(x); x.runner.run(x.s,x.bundle); views.append(x.api.view(x.h,x.bundle))
    assert views[-1]['financial_processing']=='PENDING' and views[-1]['goal']=='PENDING'
    x.provider.processing(x.refund,'ISSUED'); resume(x); x.runner.run(x.s,x.bundle); views.append(x.api.view(x.h,x.bundle))
    y=unknown_notice(env,tmp_path); close_notice(y); views.append(y.api.view(y.h,y.bundle))
    y.broker.observe_notice(y.s,y.bundle); views.append(y.api.view(y.h,y.bundle))
    for v in views: validate(v,'JobView')
    assert views[-2]['goal']=='UNKNOWN' and views[-2]['disposition']=='CLOSED_UNCERTAIN'
    assert views[-1]['goal']=='SATISFIED' and views[-1]['disposition']=='CLOSED_UNCERTAIN'
    assert views[-1]['execution']['notice']=='CONSERVATIVE_SPENT'
    bad=deepcopy(views[0]);bad['view_revision']=1
    with pytest.raises(ContractError,match='NUMERIC_JSON_FORBIDDEN'): validate(bad,'JobView')
    bad=deepcopy(views[0]);bad['allowed_permission']=True
    with pytest.raises(ContractError,match='INVALID_EVALUATION_SCHEMA'): validate(bad,'JobView')
    output=Path(os.environ.get('STEERARCO_EVALUATION_EVIDENCE_DIR',str(tmp_path)))
    output.mkdir(parents=True,exist_ok=True)
    (output/'job-views.json').write_text(json.dumps(views,indent=2)+'\n')
