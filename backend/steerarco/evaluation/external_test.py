"""Candidate external-test connectors; never enabled by simulator acceptance.

No default network transport. Official API/version verification and designated
account qualification are outstanding release gates. The evaluation HTTP server
continues to reject external profiles; these connectors are for that separate
qualification harness, not a bypass around the admitted simulator runtime.
"""
from dataclasses import dataclass
import base64
import hashlib
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from ..contracts import canonical,digest,strict_loads,uint63,ContractError
from ..domains.common import now_plus
from ..services.adapters import GmailAdapter,HttpResponse,Outcome,ProviderError,UncertainTransport

MAX_RESPONSE_BYTES=1_048_576
STRIPE_BASE='https://api.stripe.com/v1'
REFERENCES=(
    'https://docs.stripe.com/api/refunds/create',
    'https://docs.stripe.com/api/refunds/retrieve',
    'https://docs.stripe.com/api/refunds/list',
    'https://docs.stripe.com/api/events/types',
    'https://docs.stripe.com/webhooks/signature',
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None


class AuthorizedTestTransport:
    """Explicit human qualification harness switch, not a product release gate.

    Constructing this with False cannot contact a provider. It does not confer
    any SQL/job authority. Credentials and response/error bodies are never logged.
    """
    def __init__(self,*,provider_contact_authorized=False):
        self.authorized=provider_contact_authorized is True

    def require_authorized(self):
        if not self.authorized:raise ProviderError('EXTERNAL_CONTACT_NOT_AUTHORIZED')

    def __call__(self,method,url,headers,body,timeout=15,max_bytes=MAX_RESPONSE_BYTES):
        self.require_authorized()
        p=urllib.parse.urlsplit(url)
        if p.scheme!='https' or p.hostname not in ('api.stripe.com','gmail.googleapis.com','oauth2.googleapis.com') or p.port not in (None,443) or p.username or p.password or p.fragment:
            raise ProviderError('UNSUPPORTED_PROVIDER_ENDPOINT')
        if method not in ('GET','POST') or not 0<max_bytes<=MAX_RESPONSE_BYTES or not 0<timeout<=15:
            raise ProviderError('INVALID_PROVIDER_BOUND')
        try: response=urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url,data=body,headers=headers,method=method),timeout=timeout)
        except urllib.error.HTTPError as exc:
            result=HttpResponse(exc.code,{},b'{}');exc.close();return result
        except (urllib.error.URLError,OSError,socket.timeout): raise UncertainTransport() from None
        try:
            with response:
                raw=response.read(max_bytes+1)
                if len(raw)>max_bytes:raise ProviderError('PROVIDER_RESPONSE_TOO_LARGE')
                return HttpResponse(response.status,{},raw)
        except (OSError,socket.timeout): raise UncertainTransport() from None


def identifier(value,prefix):
    if not isinstance(value,str) or not re.fullmatch(prefix+r'_[A-Za-z0-9]{1,128}',value):
        raise ProviderError('INVALID_PROVIDER_IDENTITY')
    return value


def data(response):
    if not isinstance(response,HttpResponse) or response.status!=200 or len(response.body)>MAX_RESPONSE_BYTES:
        raise ProviderError('PROVIDER_RESPONSE_UNQUALIFIED')
    try: result=strict_loads(response.body,allow_numbers=True)
    except ContractError:raise ProviderError('INVALID_PROVIDER_RESPONSE') from None
    if not isinstance(result,dict):raise ProviderError('INVALID_PROVIDER_RESPONSE')
    return result


def provider_amount(value):
    if type(value) is not int or not 0<=value<=9223372036854775807:raise ProviderError('INVALID_PROVIDER_AMOUNT')
    return value


@dataclass(frozen=True)
class RefundBinding:
    account:str
    charge:str
    amount_minor:str
    currency:str
    operation_id:str

    def validate(self):
        identifier(self.account,'acct');identifier(self.charge,'ch')
        if uint63(self.amount_minor)<1 or self.currency not in ('USD','JPY','KWD'):
            raise ProviderError('UNSUPPORTED_FINANCIAL_AMOUNT')
        if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',self.operation_id):
            raise ProviderError('INVALID_OPERATION_IDENTITY')
        return self


class StripeTestAdapter:
    """One POST, matched readback, finite reconciliation, no HTTP-error refunds.

    API version is an explicit candidate pin. No version here is labeled current
    or qualified until the external harness verifies the official API and cases.
    """
    def __init__(self,api_version,*,transport=None):
        if not re.fullmatch(r'20\d{2}-\d{2}-\d{2}(?:\.[a-z]+)?',api_version):raise ProviderError('API_VERSION_REQUIRED')
        self.api_version=api_version;self.transport=transport or AuthorizedTestTransport()

    def headers(self,credential,account):
        key=credential.get('access_token') if isinstance(credential,dict) else None
        if not isinstance(key,str) or not re.fullmatch(r'(?:sk|rk)_test_[A-Za-z0-9]{8,8192}',key):
            raise ProviderError('STRIPE_TEST_KEY_REQUIRED')
        return {'Authorization':'Bearer '+key,'Accept':'application/json','Stripe-Version':self.api_version,
                'Stripe-Account':identifier(account,'acct')}

    def get(self,credential,account,path):
        return data(self.transport('GET',STRIPE_BASE+path,self.headers(credential,account),None,15,MAX_RESPONSE_BYTES))

    def verify_test_key(self,credential,account):
        """Explicit test-key rotation check before admission; no automatic retry."""
        account=identifier(account,'acct');record=self.get(credential,account,'/account')
        if record.get('id')!=account:raise ProviderError('ACCOUNT_IDENTITY_MISMATCH')
        return {'account':account,'environment':'stripe_test','profile':'EXTERNAL_TEST_UNQUALIFIED'}

    def inspect(self,credential,account,charge_or_intent):
        """Resolve aliases from authoritative reads; no agent supplied mapping."""
        account=identifier(account,'acct');self.verify_test_key(credential,account)
        intent=None;charge=charge_or_intent
        if isinstance(charge,str) and charge.startswith('pi_'):
            intent=identifier(charge,'pi');payment=self.get(credential,account,'/payment_intents/'+intent)
            if payment.get('id')!=intent or payment.get('livemode') is not False:raise ProviderError('PAYMENT_IDENTITY_MISMATCH')
            charge=payment.get('latest_charge');charge=charge.get('id') if isinstance(charge,dict) else charge
        charge=identifier(charge,'ch');record=self.get(credential,account,'/charges/'+charge)
        if record.get('id')!=charge or record.get('livemode') is not False or (intent and record.get('payment_intent')!=intent):
            raise ProviderError('PAYMENT_IDENTITY_MISMATCH')
        if record.get('paid') is not True or record.get('captured') is not True or record.get('disputed') is not False:
            raise ProviderError('PAYMENT_NOT_ELIGIBLE')
        currency=str(record.get('currency','')).upper()
        if currency not in ('USD','JPY','KWD'):raise ProviderError('UNSUPPORTED_CURRENCY')
        captured=provider_amount(record.get('amount_captured'));refunded=provider_amount(record.get('amount_refunded'))
        if refunded>captured:raise ProviderError('INCOMPLETE_PAYMENT_EVIDENCE')
        return {'profile':'EXTERNAL_TEST_UNQUALIFIED','environment':'stripe_test','account':account,'charge':charge,
            'charge_aliases':[charge]+([intent] if intent else []),'currency':currency,'refundable_minor':str(captured-refunded),
            'observed_at':now_plus(0),'valid_until':now_plus(30),'complete':True,'pagination':'SINGLE_RESOURCE',
            'api_version':self.api_version,'source_digest':hashlib.sha256(canonical({k:str(v) if type(v) is int else v for k,v in record.items() if k in ('id','currency','amount_captured','amount_refunded','paid','captured','disputed','livemode','payment_intent')})).hexdigest()}

    def prepare(self,binding):
        b=binding.validate()
        fields={'charge':b.charge,'amount':b.amount_minor,'metadata[steerarco_operation]':b.operation_id}
        raw=urllib.parse.urlencode(sorted(fields.items())).encode()
        body={'schema_version':'steerarco.stripe_test_request/1','profile':'EXTERNAL_TEST_UNQUALIFIED','method':'POST',
            'destination':STRIPE_BASE+'/refunds','headers':{'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded',
                'Stripe-Version':self.api_version,'Stripe-Account':b.account,'Idempotency-Key':'steerarco-'+b.operation_id},
            'body_base64':base64.b64encode(raw).decode(),'account':b.account,'charge':b.charge,'amount_minor':b.amount_minor,
            'currency':b.currency,'operation_id':b.operation_id,'primary_calls':'1','readback_calls':'1',
            'request_bytes_ceiling':str(len(raw)+12288),'qualified_mutation_replay':False}
        return {**body,'digest':digest('stripe-test-request',body)}

    def qualify_refund(self,record,binding,expected_id=None):
        b=binding.validate();provider_id=identifier(record.get('id'),'re')
        if (record.get('object')!='refund' or ('livemode' in record and record.get('livemode') is not False)
            or record.get('charge')!=b.charge or provider_amount(record.get('amount'))!=uint63(b.amount_minor)
            or record.get('currency')!=b.currency.lower() or record.get('metadata',{}).get('steerarco_operation')!=b.operation_id
            or (expected_id and provider_id!=expected_id)):
            raise ProviderError('REFUND_BINDING_MISMATCH')
        processing={'succeeded':'ISSUED','pending':'PENDING','requires_action':'PENDING','failed':'FAILED','canceled':'FAILED'}.get(record.get('status'),'UNKNOWN')
        return {'record_created':True,'provider_id':provider_id,'financial_processing':processing,
            'bank_posting':'UNOBSERVED','profile':'EXTERNAL_TEST_UNQUALIFIED','api_version':self.api_version,
            'operation_id':b.operation_id,'observed_at':now_plus(0),'retry_permitted':False}

    def create(self,credential,binding,prepared,*,before_primary):
        if prepared!=self.prepare(binding):raise ProviderError('EXACT_REQUEST_CHANGED')
        if isinstance(self.transport,AuthorizedTestTransport):self.transport.require_authorized()
        headers={**prepared['headers'],**self.headers(credential,binding.account)}
        if not callable(before_primary):raise ProviderError('TRUSTED_ADMISSION_CALLBACK_REQUIRED')
        # Called once at the final physical mutation boundary. This callback is
        # never accepted over HTTP/MCP. The connector itself cannot mint it.
        before_primary()
        try:
            response=self.transport('POST',prepared['destination'],headers,base64.b64decode(prepared['body_base64']),15,MAX_RESPONSE_BYTES)
            record=data(response);created=self.qualify_refund(record,binding)
            return self.qualify_refund(self.get(credential,binding.account,'/refunds/'+created['provider_id']),binding,created['provider_id'])
        except Exception:
            # Deliberately action-specific: even a 4xx after transmission does
            # not prove no financial effect. Never retry or renew-and-resend.
            return {'record_created':None,'financial_processing':'UNKNOWN','bank_posting':'UNOBSERVED',
                'operation_id':binding.operation_id,'retry_permitted':False,'profile':'EXTERNAL_TEST_UNQUALIFIED'}

    def reconcile(self,credential,binding,provider_id=None,*,max_pages=3):
        binding.validate()
        if type(max_pages) is not int or not 1<=max_pages<=3:raise ProviderError('INVALID_READ_BOUND')
        try:
            if provider_id:
                provider_id=identifier(provider_id,'re')
                return self.qualify_refund(self.get(credential,binding.account,'/refunds/'+provider_id),binding,provider_id)
            matches=[];after=None;seen=set()
            for _ in range(max_pages):
                query={'charge':binding.charge,'limit':'100'}
                if after:query['starting_after']=after
                page=self.get(credential,binding.account,'/refunds?'+urllib.parse.urlencode(query))
                items=page.get('data')
                if not isinstance(items,list) or len(items)>100 or type(page.get('has_more')) is not bool:raise ProviderError('INCOMPLETE_READBACK')
                for item in items:
                    id_=identifier(item.get('id'),'re')
                    if id_ in seen:raise ProviderError('READBACK_CONFLICT')
                    seen.add(id_)
                    if item.get('metadata',{}).get('steerarco_operation')==binding.operation_id:matches.append(self.qualify_refund(item,binding))
                if not page['has_more']:
                    if len(matches)==1:return matches[0]
                    break
                if not items:break
                after=items[-1]['id']
        except Exception:pass
        return {'record_created':None,'financial_processing':'UNKNOWN','bank_posting':'UNOBSERVED',
            'operation_id':binding.operation_id,'retry_permitted':False,'profile':'EXTERNAL_TEST_UNQUALIFIED'}


class GmailTestConnector:
    """Reuse exact MIME preparation, renewal and bounded readback from Gmail.

    Sending requires a separately verified designated test mailbox/recipient;
    this module never labels an external account qualified or delivery verified.
    """
    def __init__(self,*,transport=None):self.adapter=GmailAdapter(transport or AuthorizedTestTransport())

    def prepare(self,args,operation_id):return self.adapter.prepare_request('gmail.messages.send',args,operation_id)

    def verify_connection(self,credential,expected_account):
        record=self.adapter.connect(credential)
        required=set(self.adapter.action_scopes['gmail.messages.send'])
        if record['account']['id']!=expected_account or not required.issubset(record['scopes']):
            raise ProviderError('MAIL_ACCOUNT_OR_GRANT_CHANGED')
        return record

    def renew_before_admission(self,credential,expected_account):
        # A distinct, explicitly authorized credential operation. Never invoked
        # automatically after an ambiguous primary result.
        refreshed=self.adapter.refresh(credential)
        self.verify_connection(refreshed,expected_account)
        return refreshed

    def send(self,args,operation_id,credential,prepared,*,before_primary):
        if prepared!=self.prepare(args,operation_id):raise ProviderError('EXACT_REQUEST_CHANGED')
        if isinstance(self.adapter.transport,AuthorizedTestTransport):self.adapter.transport.require_authorized()
        if not callable(before_primary):raise ProviderError('TRUSTED_ADMISSION_CALLBACK_REQUIRED')
        result=self.adapter.execute('gmail.messages.send',args,credential,operation_id,before_primary=before_primary)
        if result.state=='NO_EFFECT' and result.evidence.get('primary_request_sent'):
            return Outcome('UNKNOWN',result.provider_id,{**result.evidence,'retry_permitted':False,'email_delivery':'UNOBSERVED'})
        return Outcome(result.state,result.provider_id,{**result.evidence,'email_delivery':'UNOBSERVED','profile':'EXTERNAL_TEST_UNQUALIFIED'},result.receipt)

    def reconcile(self,args,operation_id,credential,provider_id=None):
        result=self.adapter.reconcile('gmail.messages.send',args,credential,operation_id,provider_id)
        return Outcome(result.state,result.provider_id,{**result.evidence,'email_delivery':'UNOBSERVED','profile':'EXTERNAL_TEST_UNQUALIFIED'},result.receipt)
