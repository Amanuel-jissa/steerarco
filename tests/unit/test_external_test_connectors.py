"""Offline candidate-protocol tests. These are NOT provider qualification."""
from copy import deepcopy
import json
from urllib.parse import parse_qs
from uuid import uuid4

import pytest

from steerarco.evaluation.external_test import AuthorizedTestTransport,StripeTestAdapter,RefundBinding,GmailTestConnector
from steerarco.services.adapters import HttpResponse,ProviderError

VERSION='2025-09-30.clover'  # explicit fixture pin, not a claim about current API
CREDENTIAL={'access_token':'sk_test_syntheticfixtureonly'}


def response(body,status=200):return HttpResponse(status,{},json.dumps(body).encode())
def binding():return RefundBinding('acct_synthetic','ch_synthetic','5000','USD',str(uuid4()))
def refund(b,**changes):
    return {'id':'re_synthetic','object':'refund','charge':b.charge,'amount':5000,'currency':'usd',
        'metadata':{'steerarco_operation':b.operation_id},'status':'pending',**changes}


def test_default_profile_cannot_contact_provider_or_consume_callback(monkeypatch):
    attempted=[];monkeypatch.setattr('urllib.request.build_opener',lambda *_:attempted.append('network'))
    adapter=StripeTestAdapter(VERSION);b=binding()
    with pytest.raises(ProviderError,match='EXTERNAL_CONTACT_NOT_AUTHORIZED'):
        adapter.create(CREDENTIAL,b,adapter.prepare(b),before_primary=lambda:attempted.append('permit'))
    assert attempted==[]


def test_exact_stripe_preparation_pins_version_account_bytes_and_one_call():
    b=binding();calls=[]
    def transport(method,url,headers,body,*_):
        calls.append((method,url,headers,body));return response(refund(b))
    adapter=StripeTestAdapter(VERSION,transport=transport);prepared=adapter.prepare(b);callbacks=[]
    changed=deepcopy(prepared);changed['headers']['Stripe-Account']='acct_other'
    with pytest.raises(ProviderError,match='EXACT_REQUEST_CHANGED'):
        adapter.create(CREDENTIAL,b,changed,before_primary=lambda:callbacks.append(1))
    assert not calls and not callbacks
    result=adapter.create(CREDENTIAL,b,prepared,before_primary=lambda:callbacks.append(1))
    assert [c[0] for c in calls]==['POST','GET'] and callbacks==[1]
    assert parse_qs(calls[0][3].decode())['amount']==['5000']
    assert calls[0][2]['Stripe-Version']==VERSION and calls[0][2]['Idempotency-Key']=='steerarco-'+b.operation_id
    assert result['record_created'] is True and result['financial_processing']=='PENDING' and result['bank_posting']=='UNOBSERVED'


@pytest.mark.parametrize('code',[400,401,403,404,409,422,429,500,503])
def test_any_unqualified_financial_http_error_after_post_is_unknown_without_retry(code):
    b=binding();calls=[]
    def transport(*args):calls.append(args[0]);return response({'error':'synthetic'},code)
    adapter=StripeTestAdapter(VERSION,transport=transport)
    result=adapter.create(CREDENTIAL,b,adapter.prepare(b),before_primary=lambda:None)
    assert calls==['POST'] and result['financial_processing']=='UNKNOWN' and result['retry_permitted'] is False


def test_accepted_then_lost_response_is_reconciled_by_original_identity_without_post():
    b=binding();calls=[]
    def transport(method,*args):
        calls.append(method)
        if method=='POST':raise TimeoutError('synthetic accepted reply lost')
        return response({'data':[refund(b,status='succeeded')],'has_more':False})
    adapter=StripeTestAdapter(VERSION,transport=transport)
    assert adapter.create(CREDENTIAL,b,adapter.prepare(b),before_primary=lambda:None)['financial_processing']=='UNKNOWN'
    result=adapter.reconcile(CREDENTIAL,b)
    assert calls==['POST','GET'] and result['financial_processing']=='ISSUED' and result['retry_permitted'] is False


@pytest.mark.parametrize('state,expected',[('succeeded','ISSUED'),('pending','PENDING'),('requires_action','PENDING'),('failed','FAILED'),('canceled','FAILED'),('new-provider-value','UNKNOWN')])
def test_record_creation_financial_processing_and_bank_posting_are_separate(state,expected):
    b=binding();result=StripeTestAdapter(VERSION).qualify_refund(refund(b,status=state),b)
    assert result['record_created'] is True and result['financial_processing']==expected and result['bank_posting']=='UNOBSERVED'


@pytest.mark.parametrize('changes',[{'amount':4000},{'amount':True},{'currency':'jpy'},{'charge':'ch_other'},
    {'metadata':{'steerarco_operation':str(uuid4())}},{'livemode':True}])
def test_wrong_identity_amount_or_live_mode_cannot_be_qualified(changes):
    b=binding()
    with pytest.raises(ProviderError):StripeTestAdapter(VERSION).qualify_refund(refund(b,**changes),b)


@pytest.mark.parametrize('kind',['empty','partial','duplicate','conflict','unavailable'])
def test_missing_incomplete_and_conflicting_reconciliation_never_proves_no_effect(kind):
    b=binding();calls=[]
    def transport(method,*_):
        calls.append(method)
        if kind=='unavailable':raise ConnectionError('unavailable')
        records=[] if kind=='empty' else [refund(b,id='re_page'+str(len(calls)))]
        if kind=='duplicate':records*=2
        if kind=='conflict':records.append(refund(b,id='re_other'))
        return response({'data':records,'has_more':kind=='partial'})
    result=StripeTestAdapter(VERSION,transport=transport).reconcile(CREDENTIAL,b)
    assert result['financial_processing']=='UNKNOWN' and result['retry_permitted'] is False
    assert 1<=len(calls)<=3 and set(calls)=={'GET'}


def test_alias_resolution_uses_account_payment_intent_and_charge_reads():
    calls=[]
    def transport(method,url,*_):
        calls.append(url)
        if url.endswith('/account'):return response({'id':'acct_synthetic'})
        if '/payment_intents/' in url:return response({'id':'pi_synthetic','livemode':False,'latest_charge':'ch_synthetic'})
        return response({'id':'ch_synthetic','livemode':False,'payment_intent':'pi_synthetic','paid':True,'captured':True,
            'disputed':False,'currency':'kwd','amount_captured':10000,'amount_refunded':5000})
    result=StripeTestAdapter(VERSION,transport=transport).inspect(CREDENTIAL,'acct_synthetic','pi_synthetic')
    assert len(calls)==3 and result['charge_aliases']==['ch_synthetic','pi_synthetic'] and result['refundable_minor']=='5000'
    assert result['currency']=='KWD' and result['complete'] and result['profile']=='EXTERNAL_TEST_UNQUALIFIED'


def test_live_key_refused_before_any_network_or_admission():
    calls=[];adapter=StripeTestAdapter(VERSION,transport=lambda *args:calls.append(args));b=binding()
    with pytest.raises(ProviderError,match='STRIPE_TEST_KEY_REQUIRED'):
        adapter.create({'access_token':'sk_live_notallowed'},b,adapter.prepare(b),before_primary=lambda:calls.append('admit'))
    assert not calls


def test_email_renewal_preserves_exact_mime_and_401_after_send_is_not_retried():
    calls=[];args={'recipients':['synthetic@example.invalid'],'subject':'Refund issued','body':'Synthetic receipt'};id_=str(uuid4())
    def transport(method,url,*rest):
        calls.append((method,url))
        if url.endswith('/token'):return response({'access_token':'renewed-synthetic-token'})
        if '/tokeninfo?' in url:return response({'aud':'synthetic-id','scope':'https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly'})
        if url.endswith('/profile'):return response({'emailAddress':'sender@example.invalid'})
        return response({},401)
    connector=GmailTestConnector(transport=transport);prepared=connector.prepare(args,id_)
    credential=connector.renew_before_admission({'access_token':'old','refresh_token':'synthetic-refresh','client_id':'synthetic-id','client_secret':'synthetic-secret'},'sender@example.invalid')
    assert connector.prepare(args,id_)==prepared and credential['access_token']=='renewed-synthetic-token'
    result=connector.send(args,id_,credential,prepared,before_primary=lambda:None)
    assert result.state=='UNKNOWN' and len(calls)==4 and calls[-1][1].endswith('/messages/send')
    assert result.evidence['retry_permitted'] is False


def test_email_modified_meaning_is_blocked_before_primary():
    calls=[];connector=GmailTestConnector(transport=lambda *a:calls.append(a));id_=str(uuid4())
    args={'recipients':['synthetic@example.invalid'],'subject':'Refund issued','body':'Original'}
    prepared=connector.prepare(args,id_)
    with pytest.raises(ProviderError,match='EXACT_REQUEST_CHANGED'):
        connector.send({**args,'body':'Changed'},id_,{'access_token':'synthetic'},prepared,before_primary=lambda:calls.append('admit'))
    assert not calls


@pytest.mark.parametrize('kind',['account','scope'])
def test_renewal_cannot_change_mailbox_or_broaden_missing_grant(kind):
    calls=[]
    def transport(method,url,*_):
        calls.append(url)
        if url.endswith('/token'):return response({'access_token':'synthetic-new'})
        if '/tokeninfo?' in url:return response({'aud':'client','scope':'https://www.googleapis.com/auth/gmail.readonly'+(' https://www.googleapis.com/auth/gmail.send' if kind=='account' else '')})
        return response({'emailAddress':'other@example.invalid' if kind=='account' else 'sender@example.invalid'})
    connector=GmailTestConnector(transport=transport)
    with pytest.raises(ProviderError,match='MAIL_ACCOUNT_OR_GRANT_CHANGED'):
        connector.renew_before_admission({'access_token':'old','refresh_token':'refresh','client_id':'client','client_secret':'secret'},'sender@example.invalid')
    assert len(calls)==3 and not any('/messages/send' in url for url in calls)
