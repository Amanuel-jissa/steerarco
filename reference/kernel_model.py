"""Small deterministic design laboratory. NOT a production broker or database.
No network, auth, cryptographic approval, real SQL, or object-store guarantee.
"""
from dataclasses import dataclass, asdict
from copy import deepcopy
import hashlib,json,re
MAX=2**63-1
class Rejected(Exception): pass

def uint63(x):
    if not isinstance(x,str) or not re.fullmatch(r'0|[1-9][0-9]*',x) or int(x)>MAX:
        raise Rejected('INVALID_INTEGER')
    return int(x)

def strict_loads(raw):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out: raise Rejected('DUPLICATE_KEY')
            out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(Rejected('NONFINITE')))

def canonical(value):
    """JCS-compatible restricted profile: ASCII keys; no JSON numeric values."""
    def check(x):
        if isinstance(x,dict):
            for k,v in x.items():
                if not isinstance(k,str) or not k.isascii(): raise Rejected('NON_ASCII_KEY')
                check(v)
        elif isinstance(x,list):
            for v in x: check(v)
        elif isinstance(x,str):
            if any(0xD800<=ord(c)<=0xDFFF for c in x):raise Rejected('LONE_SURROGATE')
        elif x is not None and not isinstance(x,bool):raise Rejected('NUMERIC_JSON_FORBIDDEN')
    check(value)
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')

def digest(kind,value):return hashlib.sha256(('steerarco:'+kind+':1\n').encode()+canonical(value)).hexdigest()

@dataclass
class Budget:
    approved:int
    spent:int=0
    held:int=0
    def invariant(self):
        assert 0<=self.approved<=MAX and 0<=self.spent<=self.approved
        assert 0<=self.held<=self.approved-self.spent

class Ledger:
    """A serial transition model. Atomicity below is MODEL atomicity, not SQL."""
    def __init__(self,caps):
        self.budgets={s:{d:Budget(v) for d,v in dims.items()} for s,dims in caps.items()}
        self.holds={};self.finished={};self.charges=set()
    def invariant(self):
        for s,ds in self.budgets.items():
            for d,b in ds.items():
                b.invariant()
                assert b.held==sum(q for (owner,ss,dd),q in self.holds.items() if ss==s and dd==d)
    def reserve(self,owner,scopes,dimension,q):
        if q<0 or q>MAX:raise Rejected('INVALID_QUANTITY')
        keys=[(owner,s,dimension) for s in scopes]
        if any(k in self.finished for k in keys):raise Rejected('ALREADY_TERMINAL')
        if any(k in self.holds for k in keys):
            if all(self.holds.get(k)==q for k in keys):return
            raise Rejected('OPERATION_HASH_MISMATCH')
        for s in scopes:
            b=self.budgets[s][dimension]
            if q>b.approved-b.spent-b.held:raise Rejected('BUDGET_EXCEEDED')
        for k in keys:
            _,s,d=k;self.budgets[s][d].held+=q;self.holds[k]=q
        self.invariant()
    def settle(self,owner,accepted):
        keys=[k for k in self.holds if k[0]==owner]
        old=[v for k,v in self.finished.items() if k[0]==owner]
        if not keys and old:
            if any(v!=accepted for v in old):raise Rejected('RECEIPT_CONFLICT')
            return
        for k in keys:
            _,s,d=k;q=self.holds.pop(k);b=self.budgets[s][d];b.held-=q
            if accepted:b.spent+=q
            self.finished[k]=accepted
        self.invariant()
    def charge_attempt(self,attempt,scopes,request_bytes):
        if attempt in self.charges:return
        for s in scopes:
            for d,q in [('attempt_calls',1),('app_egress_bytes',request_bytes)]:
                b=self.budgets[s][d]
                if q<0 or q>b.approved-b.spent-b.held:raise Rejected('BUDGET_EXCEEDED')
        for s in scopes:
            self.budgets[s]['attempt_calls'].spent+=1
            self.budgets[s]['app_egress_bytes'].spent+=request_bytes
        self.charges.add(attempt);self.invariant()
    def amend(self,scope,dim,new_cap):
        b=self.budgets[scope][dim]
        if new_cap<b.spent+b.held or new_cap>MAX:raise Rejected('CAP_BELOW_CONSUMPTION')
        b.approved=new_cap;self.invariant()

class FakeProvider:
    """Virtual-clock dedup with scripted loss. Test introspection is privileged."""
    def __init__(self,window=86400):self.now=0;self.window=window;self.keys={};self.effects=[]
    def advance(self,seconds):self.now+=seconds
    def send(self,key,payload,mode='accept'):
        if key in self.keys:
            t,h,receipt=self.keys[key]
            if self.now-t<self.window:
                if h!=payload:raise Rejected('invalid_idempotent_request')
                return receipt
        if mode=='reject':return {'kind':'PROVEN_NO_EFFECT'}
        receipt={'kind':'ACCEPTED','provider_id':'msg-'+str(len(self.effects)+1)}
        self.effects.append({'key':key,'payload':payload,'time':self.now})
        self.keys[key]=(self.now,payload,receipt)
        if mode=='accept_drop':raise TimeoutError('reply lost after acceptance')
        return receipt
    def lookup(self,provider_id):
        for _,_,r in self.keys.values():
            if r['provider_id']==provider_id:return r
        return {'kind':'UNKNOWN'}

class Operation:
    def __init__(self,oid,payload,ledger,scopes,provider,replay=False):
        self.id=oid;self.payload=payload;self.ledger=ledger;self.scopes=scopes;self.provider=provider
        self.state='PROPOSED';self.attempts=0;self.first=None;self.replay=replay;self.policy=True
    def reserve(self):self.ledger.reserve(self.id,self.scopes,'send_ops',1);self.state='RESERVED'
    def attempt(self,mode='accept',request_bytes=1200):
        if not self.policy:raise Rejected('POLICY_DENIED')
        if self.state=='OUTCOME_UNKNOWN':
            if not self.replay or self.provider.now-self.first>=23*3600:raise Rejected('RETRY_WINDOW_CLOSED')
        elif self.state!='RESERVED':raise Rejected('INVALID_STATE')
        n=self.attempts+1;self.ledger.charge_attempt((self.id,n),self.scopes,request_bytes)
        self.attempts=n
        if self.first is None:self.first=self.provider.now
        self.state='ATTEMPT_STARTED'
        try:r=self.provider.send(self.id,self.payload,mode)
        except TimeoutError:self.state='OUTCOME_UNKNOWN';return
        if r['kind']=='ACCEPTED':self.ledger.settle(self.id,True);self.state='SUCCEEDED'
        else:self.ledger.settle(self.id,False);self.state='FAILED_NO_EFFECT'
    def mutate(self,new_payload):
        if new_payload!=self.payload:raise Rejected('OPERATION_HASH_MISMATCH')

class Document:
    def __init__(self):self.head='v5';self.versions={'v5':'original'};self.forward=None;self.pin=False;self.obligation=None
    def prepare_and_write(self):
        self.pin=True;self.obligation='PREPARED';self.versions['v6']='task edit'
        self.head=self.forward='v6';self.obligation='ACTIVE'
    def human_edit(self):self.versions['v7']='human edit';self.head='v7'
    def restore(self):
        if self.head!=self.forward:self.obligation='CONFLICT';return False
        self.versions['v8']=self.versions['v5'];self.head='v8';self.obligation='RESTORED';self.pin=False;return True
    def cleanup(self):
        if self.pin:raise Rejected('PINNED_DEPENDENCY')

def truth_not(v):return {'TRUE':'FALSE','FALSE':'TRUE','UNKNOWN':'UNKNOWN','CONFLICT':'UNKNOWN'}[v]
def effect_diff(state,effects):
    adds=set();dels=set()
    def collect(e):
        kind,key,*rest=e
        if kind=='add':adds.add(key)
        elif kind=='del':dels.add(key)
        elif kind=='when' and state.get(key) is True:collect(rest[0])
    for e in effects:collect(e)
    if adds&dels:raise Rejected('CONFLICTING_EFFECTS')
    return {**state,**{k:False for k in dels},**{k:True for k in adds}}

def bounded_path(graph,start,goal,limit):
    from collections import deque
    q=deque([(start,0)]);seen={(start,0)};clipped=False
    while q:
        node,depth=q.popleft()
        if node==goal:return 'SOLVED'
        if depth==limit:
            if graph.get(node):clipped=True
            continue
        for nxt in graph.get(node,[]):
            if (nxt,depth+1) not in seen:seen.add((nxt,depth+1));q.append((nxt,depth+1))
    return 'SEARCH_LIMIT' if clipped else 'UNSAT_PROVEN_FOR_SCOPED_MODEL'
