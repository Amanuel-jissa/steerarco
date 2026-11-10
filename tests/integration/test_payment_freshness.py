"""REQ-24: source time, queue delay, explicit policy and final admission."""
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.database import KernelError
from steerarco.domains.common import now_plus
from tests.integration.test_recovery import env,sqlrun,rows
from tests.integration.test_workflow_runtime import published_job,at_refund,request


def test_initial_policy_caps_source_validity_at_thirty_seconds(env,tmp_path):
    x=published_job(env,tmp_path)
    fact=rows(env,'SELECT observed_at,valid_until FROM steerarco.payment_eligibility WHERE tenant_id=%s',(x.h['tenant_id'],))[0]
    assert (fact['valid_until']-fact['observed_at']).total_seconds()==30
    history=rows(env,'SELECT body FROM steerarco.payment_eligibility_history WHERE tenant_id=%s ORDER BY recorded_at DESC LIMIT 1',(x.h['tenant_id'],))[0]['body']
    assert history['observed_at'] and history['effective_valid_until']


def test_queue_delay_blocks_actual_final_admission_even_with_long_source_expiry(env,tmp_path):
    x=published_job(env,tmp_path);at_refund(x)
    sqlrun(env,"UPDATE steerarco.payment_eligibility SET observed_at=now()-interval '31 seconds',valid_until=now()+interval '60 seconds' WHERE tenant_id=%s",(x.h['tenant_id'],))
    assert x.api.view(x.h,x.bundle)['payment_observation']['fresh'] is False
    with pytest.raises(KernelError,match='STALE_PAYMENT_EVIDENCE'):
        x.execution.admit(x.s,str(uuid4()),request(x),object())
    snap=x.api.snapshot(x.h,x.bundle)
    assert snap['entitlement']['consumed_at'] is None and x.provider.counts()['calls']==0
    before=snap['bundle']['digest'];x.broker.refresh_payment(x.s,x.bundle)
    assert x.api.view(x.h,x.bundle)['payment_observation']['fresh'] is True
    x.broker.dispatch(x.s,x.bundle,'refund')
    assert x.provider.counts()=={'calls':1,'effects':1} and x.api.snapshot(x.h,x.bundle)['bundle']['digest']==before


@pytest.mark.parametrize('kind',['missing','old','future'])
def test_missing_old_or_future_source_time_cannot_be_rebranded_as_fresh(env,tmp_path,kind):
    x=published_job(env,tmp_path)
    fact=x.provider.resolve(x.context['account'],x.context['charge'])
    if kind=='missing':fact['eligibility'].pop('observed_at')
    else:fact['eligibility']['observed_at']=now_plus(-31 if kind=='old' else 1)
    with pytest.raises(KernelError,match='INVALID_PAYMENT_EVIDENCE|STALE_PAYMENT_EVIDENCE'):
        x.execution.record_resolution(x.s,fact)
    assert x.provider.counts()['calls']==0


def test_explicit_policy_can_narrow_source_age_without_widening_old_authority(env,tmp_path):
    x=published_job(env,tmp_path);at_refund(x)
    with psycopg.connect(env['owner']) as conn:
        conn.execute("INSERT INTO steerarco.policy_versions SELECT tenant_id,2,body||%s,repeat('c',64),now() FROM steerarco.policy_versions WHERE tenant_id=%s AND epoch=1",(Jsonb({'evaluation_payment_max_age_seconds':'5'}),x.h['tenant_id']))
        conn.execute('UPDATE steerarco.tenants SET policy_epoch=2 WHERE tenant_id=%s',(x.h['tenant_id'],))
    fact=x.provider.resolve(x.context['account'],x.context['charge']);x.execution.record_resolution(x.s,fact)
    stored=rows(env,'SELECT observed_at,valid_until FROM steerarco.payment_eligibility WHERE tenant_id=%s AND canonical_charge=%s',(x.h['tenant_id'],x.context['charge']))[0]
    assert (stored['valid_until']-stored['observed_at']).total_seconds()==5
    with pytest.raises(KernelError,match='POLICY'):
        x.execution.admit(x.s,str(uuid4()),request(x),object())
    assert x.provider.counts()['calls']==0
