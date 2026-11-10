"""Stripe-test signature verification and durable ingress; never dispatches.

Events are readback hints only. Signed contents cannot replace pinned,
action-specific authoritative readback or create a dispatch permit.
"""
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import re
import time

from psycopg.types.json import Jsonb
from ..contracts import canonical,strict_loads,ContractError
from ..services.adapters import ProviderError
from .external_test import identifier,provider_amount


class StripeTestWebhook:
    def __init__(self,execution,identity,account,secret,*,allow_legacy=False,now=time.time):
        self.execution,self.identity,self.account=execution,identity,identifier(account,'acct')
        if not isinstance(secret,str) or not secret.startswith('whsec_') or not 16<=len(secret)<=1024:raise ProviderError('INVALID_WEBHOOK_SECRET')
        self.secret,self.allow_legacy,self.now=secret,allow_legacy,now

    def accept(self,raw,signature):
        if not isinstance(raw,bytes) or len(raw)>524288 or not isinstance(signature,str) or len(signature)>2048:raise ProviderError('INVALID_WEBHOOK')
        pieces=[part.split('=',1) for part in signature.split(',')]
        timestamps=[v for k,v in pieces if k=='t'] if all(len(p)==2 for p in pieces) else []
        signatures=[v for k,v in pieces if k=='v1'] if timestamps else []
        if len(timestamps)!=1 or not re.fullmatch(r'[0-9]{1,12}',timestamps[0]) or not signatures:raise ProviderError('INVALID_WEBHOOK_SIGNATURE')
        when=int(timestamps[0])
        if abs(self.now()-when)>300:raise ProviderError('STALE_WEBHOOK_SIGNATURE')
        expected=hmac.new(self.secret.encode(),timestamps[0].encode()+b'.'+raw,hashlib.sha256).hexdigest()
        if not any(re.fullmatch(r'[0-9a-f]{64}',s) and hmac.compare_digest(s,expected) for s in signatures):raise ProviderError('INVALID_WEBHOOK_SIGNATURE')
        try:event=strict_loads(raw,allow_numbers=True)
        except ContractError:raise ProviderError('INVALID_WEBHOOK') from None
        if not isinstance(event,dict) or event.get('object')!='event' or event.get('livemode') is not False or event.get('account',self.account)!=self.account:
            raise ProviderError('WEBHOOK_ACCOUNT_OR_MODE_MISMATCH')
        type_=event.get('type')
        if type_ not in ('refund.updated','refund.failed') and not (self.allow_legacy and type_=='charge.refund.updated'):
            raise ProviderError('UNSUPPORTED_WEBHOOK_EVENT')
        contents=event.get('data')
        obj=contents.get('object') if isinstance(contents,dict) else None
        if not isinstance(obj,dict) or obj.get('object')!='refund':raise ProviderError('INVALID_WEBHOOK_OBJECT')
        payload={'account':self.account,'event_id':identifier(event.get('id'),'evt'),'event_type':type_,
            'refund_id':identifier(obj.get('id'),'re'),'provider_created':str(provider_amount(event.get('created'))),
            'raw_digest':hashlib.sha256(raw).hexdigest()}
        return self.execution._query(self.identity,'SELECT steerarco.external_test_event_record(%s) AS result',(Jsonb(payload),))


def webhook_server(listener,port=0):
    """Loopback ingress for qualification; no forwarding/deployment is automatic."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            try:
                if self.path!='/external-test/stripe/events' or self.headers.get('Content-Type')!='application/json' or self.headers.get('Transfer-Encoding'):
                    raise ProviderError('INVALID_WEBHOOK')
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=524288:raise ProviderError('INVALID_WEBHOOK')
                result=listener.accept(self.rfile.read(length),self.headers.get('Stripe-Signature'))
                status=409 if result['status']=='CONFLICT' else 200
            except ProviderError as exc:status,result=403,{'code':exc.code}
            except Exception:status,result=503,{'code':'WEBHOOK_INGRESS_UNAVAILABLE'}
            body=canonical(result);self.send_response(status);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)
