"""Signed synthetic events over real loopback HTTP and deployed PostgreSQL roles."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen

import psycopg
import pytest
from psycopg.types.json import Jsonb
from jsonschema import Draft202012Validator

from steerarco.evaluation.external_webhooks import StripeTestWebhook,webhook_server
from steerarco.services.adapters import ProviderError
from tests.integration.test_recovery import env,rows
from tests.integration.test_exact_bundles import setup

SECRET='whsec_synthetic_qualification_only'


def event(id_='evt_synthetic',type_='refund.updated',**changes):
    return {'id':id_,'object':'event','type':type_,'account':'acct_synthetic','livemode':False,
        'created':1700000000,'data':{'object':{'id':'re_synthetic','object':'refund','status':'succeeded'}},**changes}


def signed(value,when=None):
    raw=json.dumps(value,separators=(',',':')).encode();when=int(time.time()) if when is None else when
    mac=hmac.new(SECRET.encode(),str(when).encode()+b'.'+raw,hashlib.sha256).hexdigest()
    return raw,'t='+str(when)+',v1='+mac


def listener(x,**kw):return StripeTestWebhook(x.execution,x.s,'acct_synthetic',SECRET,**kw)


def test_two_connections_deduplicate_signed_events_and_conflicts_do_not_change_facts(env,tmp_path):
    x=setup(env,tmp_path);ingress=listener(x);raw,sig=signed(event())
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(lambda _:ingress.accept(raw,sig),range(2)))
    assert sorted(r['status'] for r in results)==['DUPLICATE','RECORDED']
    assert all(r['dispatch_permit'] is False and r['authoritative_fact'] is False for r in results)
    changed=event();changed['data']['object']['status']='failed';body,signature=signed(changed)
    assert ingress.accept(body,signature)['status']=='CONFLICT'
    assert ingress.accept(raw,sig)['status']=='CONFLICT'
    stored=rows(env,'SELECT raw_digest,conflicted FROM steerarco.external_test_events WHERE tenant_id=%s',(x.h['tenant_id'],))[0]
    assert stored['raw_digest']==hashlib.sha256(raw).hexdigest() and stored['conflicted']
    assert x.api.view(x.h,x.bundle)['financial_processing']=='UNOBSERVED' and x.provider.counts()=={'calls':0,'effects':0}


@pytest.mark.parametrize('kind',['bad_signature','expired','future','duplicate_timestamp','wrong_account','live_mode','legacy','wrong_object'])
def test_signature_freshness_account_mode_and_event_policy_are_required(env,tmp_path,kind):
    x=setup(env,tmp_path);value=event()
    if kind=='wrong_account':value['account']='acct_other'
    if kind=='live_mode':value['livemode']=True
    if kind=='legacy':value['type']='charge.refund.updated'
    if kind=='wrong_object':value['data']['object']['object']='charge'
    when=int(time.time())+(-301 if kind=='expired' else 301 if kind=='future' else 0)
    raw,sig=signed(value,when)
    if kind=='bad_signature':sig=sig[:-1]+('0' if sig[-1]!='0' else '1')
    if kind=='duplicate_timestamp':sig+=',t='+str(when)
    with pytest.raises(ProviderError):listener(x).accept(raw,sig)
    assert rows(env,'SELECT * FROM steerarco.external_test_events WHERE tenant_id=%s',(x.h['tenant_id'],))==[]


def test_refund_failed_and_explicit_legacy_are_hints_only_and_runtime_api_cannot_ingest(env,tmp_path):
    x=setup(env,tmp_path);ingress=listener(x,allow_legacy=True)
    for n,kind in enumerate(('refund.failed','charge.refund.updated')):
        raw,sig=signed(event('evt_synthetic'+str(n),kind,created=1600000000-n))
        assert ingress.accept(raw,sig)['status']=='RECORDED'
    with env['runtime_db'].connection(x.h['tenant_id'],x.h['principal_id']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):conn.execute("SELECT steerarco.external_test_event_record('{}')")
    assert x.api.view(x.h,x.bundle)['financial_processing']=='UNOBSERVED'
    assert x.provider.read_counts().get('refund',0)==0


def test_actual_http_signature_delivery_replay_and_changed_event_conflict(env,tmp_path):
    x=setup(env,tmp_path);server=webhook_server(listener(x));thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    def deliver(value,signature=None):
        raw,sig=signed(value);request=Request('http://127.0.0.1:'+str(server.server_port)+'/external-test/stripe/events',
            data=raw,headers={'Content-Type':'application/json','Stripe-Signature':signature or sig})
        try:
            with urlopen(request,timeout=5) as response:status,result=response.status,json.loads(response.read())
        except HTTPError as exc:status,result=exc.code,json.loads(exc.read())
        spec=json.loads((Path(__file__).resolve().parents[2]/'contracts/external-test-openapi.json').read_text())
        schema=spec['paths']['/external-test/stripe/events']['post']['responses'][str(status)]['content']['application/json']['schema']
        Draft202012Validator({**schema,'components':spec['components']}).validate(result)
        return status,result
    try:
        assert deliver(event())[1]['status']=='RECORDED'
        assert deliver(event())[1]['status']=='DUPLICATE'
        assert deliver(event(),signature='t=0,v1='+'0'*64)[0]==403
        changed=event();changed['data']['object']['status']='failed'
        assert deliver(changed)[0]==409
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
    assert x.provider.counts()['calls']==0
