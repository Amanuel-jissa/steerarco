"""Governed operator/agent API; fixture and verified tenant identities stay separate."""
from __future__ import annotations
import argparse
import base64
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4, uuid5
import jsonschema
from . import fixtures
from .broker import raw_digest, one_request
from .contracts import ContractError, FORMATS, strict_loads, canonical, digest, semantic_digest, validate_record, uint63
from .native_validator import validate_ir
from .execution_validation import request_commitment,referenced_blobs,validate_operation_execution

OPENAPI=json.loads((fixtures.REPO/'contracts/openapi.json').read_text())

def _session_setting(name,default,low,high):
    """Bounded operator-session lifetime from protected deployment configuration."""
    raw=os.environ.get(name,'')
    try:value=int(raw) if raw else default
    except ValueError:value=default
    return min(max(value,low),high)

# A browser session is the operator's sign-in, not the identity provider's ID
# token: Google ID tokens last one hour, which logged operators out mid-task.
# Membership is still re-resolved on every request, so a revoked operator loses
# access immediately; an idle session ends after SESSION_IDLE_SECONDS.
SESSION_SECONDS=_session_setting('STEERARCO_SESSION_HOURS',12,1,24)*3600
SESSION_IDLE_SECONDS=_session_setting('STEERARCO_SESSION_IDLE_MINUTES',240,15,1440)*60

def command_schema(name: str,payload: dict):
    schema={'$ref':'#/components/schemas/'+name+'Request','components':OPENAPI['components']}
    try:jsonschema.Draft202012Validator(schema,format_checker=FORMATS).validate(payload)
    except jsonschema.ValidationError as exc:raise ContractError('INVALID_SCHEMA',exc.message)
    uint63(payload['expected_revision'])

class Application:
    def __init__(self,db,store,operator_key: str,challenge_secret: str|None=None,recovery=None,*,mode=None,authentication=None):
        self.mode=mode or os.environ.get('STEERARCO_MODE','local-fixture')
        if self.mode not in ('local-fixture','live-tenant'):raise ValueError('UNSUPPORTED_MODE')
        if self.mode=='local-fixture' and not operator_key:raise ValueError('OPERATOR_BOOTSTRAP_KEY_REQUIRED')
        if self.mode=='live-tenant' and not challenge_secret:raise ValueError('CHALLENGE_SECRET_REQUIRED')
        self.authentication=authentication
        if self.mode=='live-tenant' and self.authentication is None:
            from .authentication import OIDCAuthentication
            self.authentication=OIDCAuthentication.from_environment(db)
        self.db=db;self.store=store;self.operator_key=operator_key;self.secret=(challenge_secret or operator_key).encode();self.recovery=recovery
        self.sessions={};self.session_lock=threading.Lock();self.command_locks=[threading.RLock() for _ in range(256)]
        from .google_oauth import GoogleOAuth, GoogleConfig
        self._google=GoogleOAuth(self,GoogleConfig.from_environment())
        from .governed import GovernedAPI
        self.governed=GovernedAPI(self)
        if os.environ.get('STEERARCO_CONNECTED_BROKER_URL'):
            from .connected_dispatch import ConnectorDispatch
            self.connected_dispatch=ConnectorDispatch(os.environ['STEERARCO_CONNECTED_BROKER_URL'],os.environ['STEERARCO_CONNECTED_BROKER_TOKEN'])
    @property
    def google(self):
        if not hasattr(self,'_google'):
            from .google_oauth import GoogleOAuth, GoogleConfig
            self._google=GoogleOAuth(self,GoogleConfig.from_environment())
        return self._google
    @property
    def services(self):
        if not hasattr(self,'_services'):
            from .services import ServiceConnections
            self._services=ServiceConnections(self)
        return self._services
    @property
    def enrollment(self):
        if not hasattr(self,'_enrollment'):
            from .enrollment import Enrollment
            self._enrollment=Enrollment(self)
        return self._enrollment
    @property
    def scope_rules(self):
        if not hasattr(self,'_scope_rules'):
            from .scope_rules import ScopeRules
            self._scope_rules=ScopeRules(self)
        return self._scope_rules
    def nonce(self,kind,identity,digest):
        return hmac.new(self.secret,f'{kind}:{identity}:{digest}'.encode(),hashlib.sha256).hexdigest()
    def authenticate(self,headers):
        bearer=headers.get('Authorization','')
        if bearer:
            if not bearer.startswith('Bearer '):raise ContractError('UNAUTHENTICATED')
            token=bearer[7:]
            if token.startswith('sa_agent_'):
                identity=self.enrollment.authenticate(token)
                if self.mode=='live-tenant' and identity.get('fixture_only',False):raise ContractError('UNAUTHENTICATED')
                return identity
            if self.mode=='local-fixture':
                for identity in fixtures.identities():
                    if identity['kind']=='AGENT' and hmac.compare_digest(bearer,'Bearer '+identity['token']):return identity
            elif self.mode=='live-tenant':
                return self.authentication.authenticate(token)
            raise ContractError('UNAUTHENTICATED')
        cookies=SimpleCookie();cookies.load(headers.get('Cookie',''))
        session=cookies.get('steerarco_session')
        now=datetime.now(timezone.utc).timestamp()
        with self.session_lock:
            key=session.value if session else ''
            record=self.sessions.get(key)
            if record is not None and (record['expires']<now or record.get('idle_until',record['expires'])<now):
                # Expired or idle: end it now rather than leaving it in memory.
                self.sessions.pop(key,None);record=None
        if record is None:raise ContractError('UNAUTHENTICATED')
        if self.mode=='live-tenant':self.authentication.current(record)
        with self.session_lock:
            if self.sessions.get(key) is record:record['idle_until']=min(record['expires'],now+SESSION_IDLE_SECONDS)
        return record
    def session_cookie(self,session):
        # Use validated deployment configuration, never Host/Origin/forwarded headers.
        # An absent Google configuration retains the secure production default.
        config=self.google.config
        secure="; Secure" if config is None or config.secure_cookies else ""
        return f"steerarco_session={session}{secure}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}"
    def login(self,p):
        if self.mode!='local-fixture':raise ContractError('UNAUTHENTICATED')
        if set(p)!= {'operator_key','tenant'} or p['tenant'] not in ('a','b') or not isinstance(p['operator_key'],str) or not hmac.compare_digest(p['operator_key'],self.operator_key):raise ContractError('UNAUTHENTICATED')
        identity=next(i for i in fixtures.identities() if i['token']==f'local-human-{p["tenant"]}');identity.pop('token')
        csrf=secrets.token_urlsafe(32)
        now=datetime.now(timezone.utc).timestamp()
        session=self._new_session({**identity,'csrf':csrf,'expires':now+SESSION_SECONDS,'idle_until':now+SESSION_IDLE_SECONDS})
        return {'identity':identity,'csrf':csrf},session
    def oidc_login(self,p):
        if self.mode!='live-tenant' or set(p)!={'token'}:raise ContractError('UNAUTHENTICATED')
        identity=self.authentication.authenticate(p['token'])
        csrf=secrets.token_urlsafe(32)
        # The verified ID token proves who signed in; it does not set how long the
        # operator stays signed in (Google ID tokens expire after one hour).
        now=datetime.now(timezone.utc).timestamp()
        session=self._new_session({**identity,'csrf':csrf,'expires':now+SESSION_SECONDS,'idle_until':now+SESSION_IDLE_SECONDS})
        return {'identity':{k:identity[k] for k in ('name','tenant_id','principal_id','kind')},'csrf':csrf,'mode':self.mode},session
    MAX_SESSIONS=10_000
    def _new_session(self,record):
        # Process-local sessions were never removed, so the map grew with every
        # login for the life of the process. Expired records are dropped here; at
        # the cap the sessions closest to expiry are evicted (they must re-login).
        session=secrets.token_urlsafe(32);now=datetime.now(timezone.utc).timestamp()
        with self.session_lock:
            for key in [k for k,v in self.sessions.items() if v['expires']<now or v.get('idle_until',v['expires'])<now]:del self.sessions[key]
            while len(self.sessions)>=self.MAX_SESSIONS:del self.sessions[min(self.sessions,key=lambda k:self.sessions[k]['expires'])]
            self.sessions[session]=record
        return session
    def logout(self,headers):
        """End the caller's browser session; requires the session's own CSRF token."""
        cookies=SimpleCookie();cookies.load(headers.get('Cookie',''))
        session=cookies.get('steerarco_session')
        with self.session_lock:record=self.sessions.get(session.value if session else '')
        if record is None or not hmac.compare_digest(headers.get('X-CSRF-Token',''),record['csrf']):raise ContractError('UNAUTHENTICATED')
        with self.session_lock:self.sessions.pop(session.value,None)
    def snapshot(self,identity,root=None):return self.db.snapshot(identity['tenant_id'],identity['principal_id'],root)
    def existing_root(self,identity,root):
        # A resumable create checks one deterministic root. This used to load a full
        # snapshot of every table for the whole tenant, so each new task cost grew
        # with the tenant's entire history.
        from .database import KernelError
        try:return self.root(identity,root)[0]
        except (ContractError,KernelError) as exc:
            if exc.code!='NOT_FOUND':raise
            return None
    def root(self,identity,root):
        state=self.snapshot(identity,root)
        item=next((r for r in state['roots'] if r['root_id']==root),None)
        if item is None:raise ContractError('NOT_FOUND')
        return item,state
    def operation(self,identity,operation_id):
        rows=self.db.read_index(identity['tenant_id'],identity['principal_id'],'operation',operation_id)
        if not rows:raise ContractError('NOT_FOUND')
        state=self.snapshot(identity,rows[0]['root_id'])
        op=next((o for o in state['operations'] if o['operation_id']==operation_id),None)
        if op is None:raise ContractError('NOT_FOUND')
        return op,state
    def review_operation(self,identity,review_id):
        rows=self.db.read_index(identity['tenant_id'],identity['principal_id'],'review',review_id)
        if not rows:raise ContractError('NOT_FOUND')
        state=self.snapshot(identity,rows[0]['root_id'])
        rv=next((r for r in state['reviews'] if r['review_id']==review_id),None)
        if rv is None:raise ContractError('NOT_FOUND')
        return next(o for o in state['operations'] if o['operation_id']==rv['operation_id']),rv,state
    def invoke(self,identity,route,key,p):return self.db.command(identity['tenant_id'],identity['principal_id'],route,key,p)
    def result(self,entity,status,path,revision='1'):
        return {'schema_version':'steerarco.command_result/1','request_id':str(uuid4()),'entity_id':entity,'revision':str(revision),'status':status,'reason_code':None,'resource_path':path}
    def details(self,identity,root):
        r,s=self.root(identity,root);op=next((o for o in s['operations'] if o['slot_name']=='invoice-send-primary'),None)
        c=r['contract'];cd=semantic_digest('task',c)
        return {'root_id':root,'revision':r['current_revision'],'contract':c,'draft_digest':cd,'confirmation_challenge':self.nonce('confirm',root,cd),'plan_digest':semantic_digest('ir',op['plan']['ir']) if op else None,'review_id':next((v['review_id'] for v in s['reviews'] if op and v['operation_id']==op['operation_id']),None),'operations':s['operations'],'approvals':s['approvals'],'budgets':s['budgets'],'events':self.events(s),'recovery':self.recovery.inspect(identity['tenant_id'],identity['principal_id'],root_id=root)['obligations'] if self.recovery else s['obligations'],'documents':s['documents'],'attempts':s['attempts'],'lifecycle':r['lifecycle'],'outcome':r['outcome']}
    def events(self,s):
        result=[]
        for event in s['events']:
            data=event.get('payload',event.get('body',{}));safe={k:v for k,v in data.items() if isinstance(v,(str,bool)) or v is None}
            result.append({'schema_version':'steerarco.event/1','tenant_id':event['tenant_id'],'root_id':event['root_id'],'event_id':event['event_id'],'sequence':str(event.get('sequence',event.get('seq','0'))),'kind':event['kind'],'occurred_at':event.get('occurred_at',event.get('created_at')),'actor_id':data.get('actor_id',fixtures.child_id(event['tenant_id'],'system')),'contract_revision':'1','plan_revision':None,'operation_id':data.get('operation_id'),'node_id':None,'obligation_id':data.get('obligation_id'),'reason_code':data.get('reason'),'safe_payload':safe})
        return result
    def run(self,identity,root):
        r,s=self.root(identity,root);ops=s['operations'];obligations=s['obligations']
        unknown=[o['operation_id'] for o in ops if o['state'] in ('ATTEMPT_STARTED','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT')]
        unresolved=[o['obligation_id'] for o in obligations if o['state'] not in ('RESTORED','CLOSED_NO_WRITE','CLOSED_SUCCESS','ABANDONED_BY_OWNER')]
        # Durable incidents can outlive an operation's terminal state (for
        # example contradictory receipts). Never hide them in a read projection.
        flags=list(r['health_flags'])
        if unknown:flags.append('UNCERTAIN_EFFECT')
        if unresolved:flags.append('RECOVERY_PENDING')
        if any(o['state']=='CONFLICT' for o in obligations):flags.append('RECOVERY_CONFLICT')
        if any(o['state']=='RETAINED' for o in obligations):flags.append('RETAINED_OBLIGATIONS')
        if any(o['state']=='ABANDONED_BY_OWNER' for o in obligations):flags.append('ABANDONED_RECOVERY')
        flags=list(dict.fromkeys(flags))
        op=next((o for o in ops if o['slot_name']=='invoice-send-primary'),None)
        return {'schema_version':'steerarco.run/1','tenant_id':identity['tenant_id'],'root_id':root,'run_id':fixtures.child_id(root,'run'),'semantic_digest':semantic_digest('ir',op['plan']['ir']) if op else '0'*64,'lifecycle':r['lifecycle'],'outcome':r['outcome'],'health_flags':flags,'as_of_sequence':str(int(r['next_event_seq'])-1),'ledger':[{k:b[k] for k in ('scope_id','dimension','approved','spent','held')} for b in s['budgets']],'unresolved_operation_ids':unknown,'unresolved_obligation_ids':unresolved}
    def read(self,identity,path):
        if path=='/services' or path=='/connections' or path.startswith('/connections/'):
            return self.services.read(identity,path)
        if path=='/agents' or path.startswith('/enrollment/'):
            return self.enrollment.read(identity,path)
        if path in ('/policies','/templates') or path.startswith('/policies/suggestion/'):
            return self.scope_rules.read(identity,path)
        if path.startswith('/agent/'):
            return self.governed.read(identity,path)
        if path=='/local/session':return {'identity':{k:v for k,v in identity.items() if k in ('name','tenant_id','principal_id','kind')},'csrf':identity.get('csrf'),'mode':self.mode}
        if self.mode=='live-tenant' and path.startswith('/local/'):raise ContractError('NOT_FOUND')
        if path=='/local/catalog':
            clients=self.db.read_index(identity['tenant_id'],identity['principal_id'],'clients');invoice=fixtures.catalog(identity['tenant_id'])
            if not any(c['client_id']==invoice['client_id'] for c in clients):raise ContractError('NOT_FOUND')
            return {'invoices':[invoice]}
        if path in ('/tasks','/local/tasks'):return {'tasks':self.db.read_index(identity['tenant_id'],identity['principal_id'],'roots')}
        m=re.fullmatch(r'/local/tasks/([0-9a-f-]+)',path)
        if m:return self.details(identity,m[1])
        m=re.fullmatch(r'/tasks/([0-9a-f-]+)(/(graph|events|recovery|nodes))?',path)
        if m:
            root=m[1]
            if not m[3]:return self.run(identity,root)
            r,s=self.root(identity,root)
            if m[3]=='events':return self.events(s)
            if m[3]=='recovery':
                result=[]
                for obligation in s['obligations']:
                    snapshot=next(v for v in s['resources'] if v['resource_id']==obligation['snapshot_resource_id'])
                    view={key:obligation[key] for key in ('tenant_id','root_id','scope_id','obligation_id','revision','target_document_id','original_version_id','original_digest','forward_operation_id','forward_result_version_id','authority_expires_at','ordinary_retention_until','state')}
                    view.update(schema_version='steerarco.obligation/1',snapshot={'blob_id':snapshot['resource_id'],'storage_generation':snapshot['storage_generation'],'sha256':snapshot['digest'],'byte_length':snapshot['byte_length'],'media_type':'text/plain;charset=utf-8'},key_version_id=obligation['key_resource_id'],restore_action=next(a for a in r['contract']['scope']['allowed_actions'] if a['name']=='docs.restore'),reservation_ids=[v['reservation_id'] for v in s['reservations'] if v.get('obligation_id')==obligation['obligation_id']],dependency_resource_ids=list(dict.fromkeys(v['resource_id'] for v in s['pins'] if v.get('obligation_id')==obligation['obligation_id'])),depends_on_obligation_ids=[])
                    validate_record(view,'Obligation');result.append(view)
                return result
            op=next((o for o in s['operations'] if o['slot_name']=='invoice-send-primary'),None)
            if op is None:raise ContractError('PLAN_REQUIRED')
            if m[3]=='graph':return op['plan']['ir']
            node=next((n for n in s['nodes'] if n['node_id']==op['node_id'] and n['operation_id']==op['operation_id']),None)
            if node is None:raise ContractError('MODEL_MISMATCH')
            return [{'schema_version':'steerarco.node_execution/1','tenant_id':identity['tenant_id'],'root_id':root,'plan_id':node['plan_id'],'node_id':node['node_id'],'revision':str(node['plan_revision']),'state':node['state'],'output_bindings':node['output_bindings'],'operation_id':op['operation_id'],'obligation_ids':[v['obligation_id'] for v in s['obligations']],'reason_code':node['reason_code'],'as_of_sequence':str(int(r['next_event_seq'])-1)}]
        m=re.fullmatch(r'/(local/)?reviews/([0-9a-f-]+)(/content)?',path)
        if m:
            op,rv,s=self.review_operation(identity,m[2]);msg={k:v for k,v in op['manifest'].items() if not k.startswith('_')}
            if m[3]:
                self.invoke(identity,'read',str(uuid4()),{'root_id':op['root_id'],'expected_revision':str(op['contract_revision'])})
                body=self.store.read(identity['tenant_id'],op['binding']['payload']['blob_id']);prepared=strict_loads(body)
                attachment=msg['attachments'][0];a=attachment['artifact']
                data=self.store.read(identity['tenant_id'],a['bytes']['blob_id'])
                if raw_digest(data)!=a['bytes']['sha256'] or len(data)!=int(a['bytes']['byte_length']):raise ContractError('OPERATION_HASH_MISMATCH')
                return {'sender':prepared['from'],'to':prepared['to'],'cc':prepared['cc'],'bcc':prepared['bcc'],'subject':prepared['subject'],'body':prepared['text'],'attachment':{'filename':attachment['filename'],'base64':base64.b64encode(data).decode(),'sha256':a['bytes']['sha256'],'byte_length':a['bytes']['byte_length'],'version_id':a['version_id']},'request_base64':base64.b64encode(body).decode(),'request_digest':raw_digest(body),'binding_request_digest':op['request_digest']}
            return {'schema_version':'steerarco.review_view/1','review_id':rv['review_id'],'revision':'1','message':msg,'operation_binding':op['binding'],'binding_digest':op['binding_digest'],'challenge':self.nonce('review',rv['review_id'],op['binding_digest']),'challenge_expires_at':rv['expires_at'],'current_policy_epoch':str(op['policy_epoch']),'source_evidence_ids':msg['label']['provenance'],'approval_max_attempts':'3','approval_max_request_bytes':op['request_bytes'],'commit_before':rv['expires_at'],'retry_until':op['retry_until'],'eligible':identity['kind']=='HUMAN' and op['state']=='PROPOSED','blocking_reason_codes':[] if identity['kind']=='HUMAN' else ['HUMAN_APPROVAL_REQUIRED']}
        raise ContractError('NOT_FOUND')
    def validate_package(self,op,c,approved=False):
        return fixtures.validate_execution(op,c,approved)
    def mutate(self,identity,path,key,p):
        if not isinstance(p,dict):raise ContractError('INVALID_SCHEMA')
        if not re.fullmatch(r'[!-~]{1,128}',key):raise ContractError('INVALID_IDEMPOTENCY_KEY')
        # Pairing and credential commands use their own durable hash-only identities.
        # Never persist credential/pairing responses in the generic API cache.
        if path=='/enrollment' or path.startswith('/enrollment/') or path.startswith('/agents/'):
            return self.enrollment.mutate(identity,path,key,p)
        if path=='/connections' or path.startswith('/connections/'):
            return self.services.mutate(identity,path,key,p)
        if path in ('/policies','/policies/preview','/templates'):
            return self.scope_rules.mutate(identity,path,key,p)
        if self.mode=='live-tenant' and (path.startswith('/local/') or path=='/tasks/drafts'):
            raise ContractError('UNSUPPORTED_TASK')
        # A replayed model admission is explicitly non-dispatchable. Returning a
        # cached ADMITTED API result would incorrectly grant a second network call.
        if re.fullmatch(r'/agent/tasks/[0-9a-f-]+/model-requests',path):
            return self.governed.mutate(identity,path,key,p)
        wire_digest=digest('api-command',p)
        # A bounded local lock avoids duplicate staging by concurrent HTTP threads;
        # the durable original-wire identity survives crashes and process restarts.
        stripe=int(raw_digest((identity['principal_id']+path+key).encode())[:4],16)%len(self.command_locks)
        with self.command_locks[stripe]:
            cached=self.db.check_api_command(identity['tenant_id'],identity['principal_id'],path,key,wire_digest)
            if cached is not None:return cached
            result=self._mutate(identity,path,key,p)
            return self.db.check_api_command(identity['tenant_id'],identity['principal_id'],path,key,wire_digest,result)
    def _mutate(self,identity,path,key,p,*,execution_scope_id=None):
        if not re.fullmatch(r'[!-~]{1,128}',key):raise ContractError('INVALID_IDEMPOTENCY_KEY')
        if path.startswith('/agent/'):
            return self.governed.mutate(identity,path,key,p)
        tenant=identity['tenant_id'];actor=identity['principal_id'];params=p.get('parameters',{})
        if path=='/tasks/drafts':
            command_schema('draft',p)
            if p['expected_revision']!='0':raise ContractError('VERSION_CHANGED')
            if params['template']!='invoice.send_current' or set(params['slots'])-{'fault','profile'}:raise ContractError('UNSUPPORTED_TASK')
            if params['slots'].get('fault','accept') not in ('accept','drop_response','delay_response') or params['slots'].get('profile','qualified_fake') not in ('qualified_fake','conservative_fake'):raise ContractError('INVALID_SCHEMA')
            root=str(uuid5(UUID(actor),'draft:'+key));c=fixtures.contract(tenant,actor,root)
            existing=self.existing_root(identity,root)
            if existing:c=existing['contract']
            # Local fixture fault/profile are stored as contract-independent draft metadata,
            # immutable and included in the command digest and later connector binding.
            cfg={'fault':params['slots'].get('fault','accept'),'profile':params['slots'].get('profile','qualified_fake')}
            result=self.invoke(identity,'draft',key,{'root_id':root,'scope_id':fixtures.child_id(root,'scope'),'contract':c,'contract_digest':semantic_digest('task',c),'deadline':c['deadline'],'budgets':c['budgets'],'allowed_slots':['invoice-send-primary','document-overwrite'],'fixture_config':cfg,'source_command_digest':semantic_digest('command',p)})
            return self.result(root,result.get('state','DRAFT'),'/v1/tasks/'+root)
        m=re.fullmatch(r'/tasks/([0-9a-f-]+)/(confirm|plans|start|cancel|pause|resume)',path)
        if m:
            root,verb=m[1],m[2];command_schema({'plans':'plan'}.get(verb,verb),p);r,s=self.root(identity,root);c=r['contract']
            if p['expected_revision']!=r['current_revision']:raise ContractError('VERSION_CHANGED')
            cd=semantic_digest('task',c)
            if verb=='confirm':
                if identity['kind']!='HUMAN':raise ContractError('POLICY_DENIED')
                if params['draft_digest']!=cd or p['challenge']!=self.nonce('confirm',root,cd):raise ContractError('APPROVAL_BINDING_MISMATCH')
                result=self.invoke(identity,'confirm',key,{'root_id':root,'expected_revision':p['expected_revision'],'contract_digest':cd,'challenge_digest':raw_digest(p['challenge'].encode())})
                return self.result(root,result.get('state','CONFIRMED'),'/v1/tasks/'+root)
            if verb=='plans':
                if params['route_preference']!='TEMPLATE':raise ContractError('UNSUPPORTED_MODEL')
                if params['contract_revision']!=r['current_revision']:raise ContractError('VERSION_CHANGED')
                existing=next((o for o in s['operations'] if o['slot_name']=='invoice-send-primary'),None)
                if existing:return self.result(root,existing['state'],'/v1/tasks/'+root)
                if execution_scope_id is not None:
                    context=self.governed.registry.check_active(tenant,actor,root)
                    if context['scope_id']!=execution_scope_id:raise ContractError('SCOPE_DENIED')
                    self.governed.registry.command(tenant,actor,'observe','projection-'+raw_digest(key.encode()),{'root_id':root})
                else:
                    self.invoke(identity,'read','projection-'+raw_digest(key.encode()),{'root_id':root,'expected_revision':p['expected_revision']})
                contents=fixtures.content(tenant);pdf=fixtures.invoice_pdf(tenant)
                folder=os.environ.get('STEERARCO_FIXTURE_DIR')
                if folder:
                    rendered=(Path(folder)/(tenant+'.pdf')).read_bytes()
                    if rendered!=pdf:raise ContractError('FIXTURE_RENDERER_MISMATCH')
                    pdf=rendered
                refs={name:self.store.register_bytes(tenant,data,media) for name,data,media in [('subject',contents['subject'].encode(),'text/plain'),('body',contents['body'].encode(),'text/plain'),('attachment',pdf,'application/pdf')]}
                msg=fixtures.message(tenant,root,refs);validate_record(msg,'Message');body=fixtures.request_bytes(tenant);payload=self.store.register_bytes(tenant,body,'application/json')
                config=r.get('fixture_config',{'profile':'qualified_fake','fault':'accept'});config_digest=raw_digest(canonical({'provider':'fixture-v1','profile':config['profile']}))
                rd=request_commitment(body,config_digest,fixtures.registry()[1]['adapter'],msg['sender_identity_id'])
                package=fixtures.execution_package(tenant,root,c,msg);opid=fixtures.child_id(root,'send');review=fixtures.child_id(root,'review')
                binding={'mode':'FORWARD','reconciles_operation_id':None,'tenant_id':tenant,'root_id':root,'scope_id':execution_scope_id or r['root_scope_id'],'operation_id':opid,'effect_slot':'invoice-send-primary','generation':'1','node_id':fixtures.child_id(root,'send-node'),'action':package['action']['action'],'contract_revision':'1','plan_revision':'1','policy_epoch':'1','manifest_digest':semantic_digest('message',msg),'request_digest':rd,'payload':payload,'adapter_config_digest':config_digest,'provider_key':f'sa1-{tenant}-{opid}'}
                bd=semantic_digest('operation-binding',binding);inv=fixtures.catalog(tenant)
                op={'operation_id':opid,'tenant_id':tenant,'plan':package,'manifest':msg,'request_bytes':str(len(body))}
                validation=self.validate_package(op,c).to_dict()
                msg['_fixture_config']=config
                result=self.invoke(identity,'propose',key,{'root_id':root,'scope_id':binding['scope_id'],'operation_id':opid,'node_id':binding['node_id'],'slot_name':'invoice-send-primary','generation':'1','contract_revision':'1','plan_revision':'1','policy_epoch':'1','action_digest':binding['action']['digest'],'request_digest':rd,'binding_digest':bd,'payload_resource_id':payload['blob_id'],'adapter_config_digest':config_digest,'provider_key':binding['provider_key'],'retry_until':c['deadline'],'request_bytes':str(len(body)),'binding':binding,'manifest':msg,'plan':package,'review_id':review,'nonce_digest':raw_digest(self.nonce('review',review,bd).encode()),'run_id':fixtures.child_id(root,'run'),'validation_report':validation,'evidence_records':[fixtures.rendering_evidence(tenant,root,msg,c)],'source_versions':{'client_id':inv['client_id'],'contact_id':inv['contact_id'],'contact_revision':'1','invoice_version_id':inv['invoice_version_id'],'catalog_revision':'1'}})
                return self.result(root,result.get('state','PROPOSED'),'/v1/tasks/'+root)
            if verb in ('cancel','pause'):
                result=self.invoke(identity,verb,key,{'root_id':root,'expected_revision':p['expected_revision'],**(params if verb=='cancel' else {})});return self.result(root,result.get('state',verb.upper()),'/v1/tasks/'+root)
            op=next((o for o in s['operations'] if o['slot_name']=='invoice-send-primary'),None)
            if op is None:raise ContractError('PLAN_REQUIRED')
            if params['plan_digest']!=semantic_digest('ir',op['plan']['ir']):raise ContractError('OPERATION_HASH_MISMATCH')
            if verb=='resume':
                result=self.invoke(identity,'resume',key,{'root_id':root,'expected_revision':p['expected_revision']})
                return self.result(root,'CONFIRMED','/v1/tasks/'+root)
            approved=any(a['operation_id']==op['operation_id'] and a['decision']=='APPROVE' and a['binding_digest']==op['binding_digest'] for a in s['approvals'])
            if not approved:raise ContractError('APPROVAL_REQUIRED')
            validation=validate_operation_execution(op,c,s['approvals'],blob_bytes={blob:self.store.read(tenant,blob) for blob in referenced_blobs(op)},now=s['server_time'],evidence_records=s['evidence']).to_dict()
            reserve=self.invoke(identity,'reserve','reserve-'+raw_digest(key.encode()),{'operation_id':op['operation_id'],'binding_digest':op['binding_digest'],'validation_report':validation})
            result=self.invoke(identity,'commit',key,{'operation_id':op['operation_id'],'binding_digest':op['binding_digest'],'ticket_id':reserve['ticket_id']})
            return self.result(root,result['state'],'/v1/tasks/'+root)
        m=re.fullmatch(r'/reviews/([0-9a-f-]+)/decide',path)
        if m:
            command_schema('decide',p)
            if identity['kind']!='HUMAN':raise ContractError('POLICY_DENIED')
            if p['expected_revision']!='1':raise ContractError('VERSION_CHANGED')
            op,rv,s=self.review_operation(identity,m[1])
            if p['binding_digest']!=op['binding_digest'] or p['challenge']!=self.nonce('review',m[1],op['binding_digest']):raise ContractError('APPROVAL_BINDING_MISMATCH')
            # Re-read and verify frozen bytes at approval; a preview cannot grant an
            # approval if any immutable bytes have become unavailable/corrupt.
            preview=self.read(identity,f'/local/reviews/{m[1]}/content')
            if preview['request_digest']!=op['binding']['payload']['sha256']:raise ContractError('OPERATION_HASH_MISMATCH')
            result=self.invoke(identity,'approve',key,{'operation_id':op['operation_id'],'binding_digest':op['binding_digest'],'review_id':m[1],'nonce_digest':raw_digest(p['challenge'].encode()),'max_attempts':'3','max_request_bytes':op['request_bytes'],'commit_before':rv['expires_at'],'retry_until':op['retry_until'],'decision':params['decision']})
            return self.result(op['root_id'],params['decision'],'/v1/tasks/'+op['root_id'])
        m=re.fullmatch(r'/local/operations/([0-9a-f-]+)/replay',path)
        if m:
            command_schema('pause',p);op,s=self.operation(identity,m[1])
            if p['expected_revision']!=str(op['contract_revision']):raise ContractError('VERSION_CHANGED')
            if op['manifest'].get('_fixture_config',{}).get('profile')!='qualified_fake':raise ContractError('REPLAY_NOT_QUALIFIED')
            if op['state']!='OUTCOME_UNKNOWN':raise ContractError('INVALID_TRANSITION')
            result=self.invoke(identity,'replay',key,{'operation_id':op['operation_id'],'binding_digest':op['binding_digest']})
            return self.result(op['root_id'],result['state'],'/v1/tasks/'+op['root_id'])
        if self.recovery:
            m=re.fullmatch(r'/local/tasks/([0-9a-f-]+)/snapshot',path)
            if m:
                command_schema('pause',p);self.root(identity,m[1]);self.recovery.prepare_fixture(tenant,actor,m[1],key);return self.result(m[1],'PREPARED','/v1/tasks/'+m[1])
            m=re.fullmatch(r'/local/obligations/([0-9a-f-]+)/overwrite',path)
            if m:
                check=copy.deepcopy(p);check['parameters']={};command_schema('pause',check)
                if set(params)!= {'approval_digest'} or not re.fullmatch('[a-f0-9]{64}',params['approval_digest']):raise ContractError('INVALID_SCHEMA')
                result=self.recovery.overwrite_fixture(tenant,actor,m[1],key,params['approval_digest']);return self.result(m[1],result.get('state','ACTIVE'),'/v1/obligations/'+m[1])
            m=re.fullmatch(r'/local/documents/([0-9a-f-]+)/human-edit',path)
            if m:
                command_schema('pause',p);result=self.recovery.human_edit_fixture(tenant,actor,m[1],key);return self.result(m[1],'HUMAN_EDITED','/v1/local/documents/'+m[1])
            m=re.fullmatch(r'/obligations/([0-9a-f-]+)/restore',path)
            if m:
                command_schema('restore',p);result=self.recovery.restore(tenant,actor,m[1],p['expected_revision'],params['expected_head'],key);return self.result(m[1],result.get('state','RESTORED'),'/v1/obligations/'+m[1],result.get('revision','1'))
        raise ContractError('UNSUPPORTED_COMMAND')

DETAILED_CODES=frozenset(('SCOPE_RULES_DENIED','INVALID_RULE_LIST','INVALID_RULE_ID'))

class Handler(BaseHTTPRequestHandler):
    # Bound how long one connection may take to send its request. Without it a
    # client that opens a connection and trickles (or never sends) its body ties
    # up a server thread indefinitely.
    timeout=30
    def log_message(self,fmt,*args):pass
    def respond(self,status,value,headers=None):
        body=canonical(value);self.send_response(status)
        self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.end_headers();self.wfile.write(body)
    def error(self,exc):
        # Some exceptions carry a non-string `code` (e.g. urllib's HTTPError.code is
        # an int); never let the error handler itself fail and drop the response.
        code=getattr(exc,'code',None)
        if not isinstance(code,str):code=str(exc).split('\n')[0]
        code=code if re.fullmatch('[A-Z_]{2,100}',code) else 'AUTHORITY_UNAVAILABLE'
        status=401 if code=='UNAUTHENTICATED' else 403 if code in ('POLICY_DENIED','CSRF_REQUIRED') else 404 if code=='NOT_FOUND' else 422 if code in ('INVALID_SCHEMA','UNSUPPORTED_COMMAND','UNSUPPORTED_TASK') else 409
        message=code.replace('_',' ').lower()
        # Which rule refused a request helps the operator fix the rules. Only these
        # codes' fixed reason lists are exposed, never free text or values.
        text=str(exc)
        if isinstance(exc,ContractError) and code in DETAILED_CODES and text.startswith(code+': '):
            detail=text[len(code)+2:]
            if re.fullmatch(r'[A-Za-z0-9_:,]{1,600}',detail):message+=': '+detail
        self.respond(status,{'schema_version':'steerarco.error/1','request_id':str(uuid4()),'code':code,'message':message,'retryable':False,'entity_id':None,'current_revision':None})
    def do_GET(self):
        try:
            if self.path=='/health':return self.respond(200,{'status':'ok','mode':self.server.app.mode})
            if self.path=='/v1/auth/options':return self.respond(200,self.server.app.google.options())
            if self.path.startswith('/v1/auth/google/callback?'):
                location,session=self.server.app.google.callback(self.path.split('?',1)[1],self.headers.get('Cookie',''))
                self.send_response(303);self.send_header('Location',location);self.send_header('Content-Length','0')
                self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Set-Cookie','steerarco_google_flow=; HttpOnly; SameSite=Lax; Path=/v1/auth/google/callback; Max-Age=0')
                if session:self.send_header('Set-Cookie',self.server.app.session_cookie(session))
                self.end_headers();return
            if self.path=='/v1/local/identities':
                if self.server.app.mode!='local-fixture':raise ContractError('NOT_FOUND')
                return self.respond(200,{'identities':[i for i in fixtures.identities() if i['kind']=='AGENT'],'tenants':['a','b']})
            if self.path=='/v1/enrollment/artifact':
                body=self.server.app.enrollment.artifact_bytes()
                self.send_response(200);self.send_header('Content-Type','application/octet-stream');self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body);return
            if not self.path.startswith('/v1/'):
                root=fixtures.REPO/'client/dist';path=root/self.path.lstrip('/')
                if self.path=='/' or not path.is_file():path=root/'index.html'
                if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():raise ContractError('NOT_FOUND')
                import mimetypes
                body=path.read_bytes();self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(path.name)[0] or 'application/octet-stream');self.send_header('Content-Length',str(len(body)))
                # The operator UI approves irreversible effects: never allow framing.
                self.send_header('X-Frame-Options','DENY');self.send_header('Content-Security-Policy',"frame-ancestors 'none'")
                self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
                self.end_headers();self.wfile.write(body);return
            identity=self.server.app.authenticate(self.headers);self.respond(200,self.server.app.read(identity,self.path[3:]))
        except Exception as exc:self.error(exc)
    def do_POST(self):
        try:
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ContractError('INVALID_SCHEMA')
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=1_000_000:raise ContractError('INVALID_SCHEMA')
            p=strict_loads(self.rfile.read(length))
            if not isinstance(p,dict):raise ContractError('INVALID_SCHEMA')
            if self.path=='/v1/auth/google/start':
                result,cookie=self.server.app.google.login_start(p,self.headers.get('Origin',''))
                return self.respond(200,result,{'Set-Cookie':cookie})
            if self.path=='/v1/local/login':
                result,session=self.server.app.login(p);return self.respond(200,result,{'Set-Cookie':f'steerarco_session={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}'})
            if self.path=='/v1/auth/login':
                result,session=self.server.app.oidc_login(p);return self.respond(200,result,{'Set-Cookie':self.server.app.session_cookie(session)})
            if self.path=='/v1/auth/logout':
                if p!={}:raise ContractError('INVALID_SCHEMA')
                self.server.app.logout(self.headers)
                return self.respond(200,{'status':'SIGNED_OUT'},{'Set-Cookie':'steerarco_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
            if self.path in ('/v1/enrollment/device','/v1/enrollment/redeem'):
                return self.respond(200,self.server.app.enrollment.public(self.path[3:],p))
            identity=self.server.app.authenticate(self.headers)
            if identity['kind']=='HUMAN' and 'csrf' in identity and not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),identity['csrf']):raise ContractError('CSRF_REQUIRED')
            if self.path=='/v1/connections/google/start':
                result,cookie=self.server.app.google.connection_start(identity,self.headers.get('Idempotency-Key',''),p,self.headers.get('Origin',''))
                return self.respond(200,result,{'Set-Cookie':cookie})
            if not self.path.startswith('/v1/'):raise ContractError('NOT_FOUND')
            result=self.server.app.mutate(identity,self.path[3:],self.headers.get('Idempotency-Key',''),p);self.respond(202,result)
        except Exception as exc:self.error(exc)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--host',default=os.environ.get('BIND_HOST','127.0.0.1'));parser.add_argument('--port',type=int,default=8000);args=parser.parse_args()
    mode=os.environ.get('STEERARCO_MODE')
    if mode not in ('local-fixture','live-tenant'):raise SystemExit('Explicit local-fixture or live-tenant mode required')
    from .database import Database
    from .storage import HTTPStore
    from .recovery import RecoveryService
    key=os.environ.get('STEERARCO_OPERATOR_KEY')
    if not key and mode=='local-fixture':key=Path(os.environ['STEERARCO_OPERATOR_KEY_FILE']).read_text().strip()
    db=Database(os.environ['DATABASE_URL']);db.startup_check();db.require_process_role('api');store=HTTPStore();recovery=RecoveryService(os.environ['DATABASE_URL'],store)
    server=ThreadingHTTPServer((args.host,args.port),Handler);server.app=Application(db,store,key,os.environ.get('STEERARCO_CHALLENGE_SECRET'),recovery,mode=mode);server.serve_forever()

if __name__=='__main__':main()
