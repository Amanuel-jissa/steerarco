"""Isolated broker and separately durable deterministic fake provider.

The fake's qualified profile has persistent key equality and no expiry. These
capabilities never imply any guarantee from a live provider. Transport does one
request without redirects/retries. Database transactions end before HTTP.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import hmac
import http.client
import json
import os
import socket
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from uuid import uuid4
from .fixtures import fixture_id

MAX_BODY=2_000_000

def raw_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def one_request(url: str, method: str, path: str, body: bytes, headers: dict, timeout: float=5) -> tuple[int, bytes]:
    endpoint=urlsplit(url)
    if endpoint.scheme != 'http' or endpoint.hostname not in ('127.0.0.1','localhost','fake-provider','broker') or endpoint.username or endpoint.path not in ('','/'):
        raise ValueError('UNREGISTERED_BROKER_ROUTE')
    connection=http.client.HTTPConnection(endpoint.hostname, endpoint.port,timeout=timeout)
    try:
        connection.request(method,path,body,headers)
        response=connection.getresponse()
        data=response.read(MAX_BODY+1)
        if len(data)>MAX_BODY: raise ValueError('RESPONSE_TOO_LARGE')
        return response.status,data
    finally:
        connection.close()

class FakeProvider:
    def __init__(self,path: str):
        self.path=path
        os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
        with self.connect() as conn:
            conn.executescript('PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS effects(provider_key TEXT PRIMARY KEY, request_digest TEXT NOT NULL, body BLOB NOT NULL, message_id TEXT NOT NULL, calls INTEGER NOT NULL);')
    def connect(self):
        conn=sqlite3.connect(self.path,timeout=30); conn.execute('PRAGMA synchronous=FULL'); return conn
    def accept(self,key: str,body: bytes)->dict:
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            previous=conn.execute('SELECT request_digest,message_id,calls FROM effects WHERE provider_key=?',(key,)).fetchone()
            if previous:
                if previous[0]!=raw_digest(body): raise ValueError('OPERATION_HASH_MISMATCH')
                conn.execute('UPDATE effects SET calls=calls+1 WHERE provider_key=?',(key,))
                return {'id':previous[1],'request_digest':previous[0],'calls':str(previous[2]+1),'replayed':True,'effect_count':'1'}
            message=str(uuid4())
            conn.execute('INSERT INTO effects VALUES(?,?,?,?,1)',(key,raw_digest(body),body,message))
            return {'id':message,'request_digest':raw_digest(body),'calls':'1','replayed':False,'effect_count':'1'}
    def effects(self):
        with self.connect() as conn:
            rows=conn.execute('SELECT provider_key,request_digest,message_id,calls FROM effects ORDER BY provider_key').fetchall()
            return [dict(zip(('provider_key','request_digest','message_id','calls'),[row[0],row[1],row[2],str(row[3])])) for row in rows]

class JSONHandler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args): pass
    def respond(self,code,value):
        body=json.dumps(value,separators=(',',':')).encode()
        self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers()
        try:self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError):pass
    def read_body(self):
        length=int(self.headers.get('Content-Length','0'))
        if not 0<length<=MAX_BODY: raise ValueError('INVALID_BODY_SIZE')
        return self.rfile.read(length)

class FakeHandler(JSONHandler):
    def do_GET(self):
        if self.path=='/health':return self.respond(200,{'status':'ok','profile':'fake-only'})
        if self.path=='/effects':return self.respond(200,{'effects':self.server.provider.effects()})
        self.respond(404,{'code':'NOT_FOUND'})
    def do_POST(self):
        if self.path!='/emails':return self.respond(404,{'code':'NOT_FOUND'})
        try:
            body=self.read_body(); key=self.headers.get('Idempotency-Key','')
            if not key.startswith('sa1-') or len(key)>256:raise ValueError('INVALID_KEY')
            result=self.server.provider.accept(key,body)
            fault=self.headers.get('X-Fixture-Fault','accept')
            if fault=='drop_response' and result['calls']=='1':
                self.close_connection=True
                self.connection.shutdown(socket.SHUT_RDWR); self.connection.close(); return
            if fault=='delay_response' and result['calls']=='1':time.sleep(30)
            self.respond(200,result)
        except ValueError as exc:self.respond(409,{'code':str(exc)})
        except (BrokenPipeError,ConnectionResetError):pass

class Broker:
    def __init__(self,db,store,provider_url: str):
        self.db=db;self.db.startup_check();self.store=store;self.provider_url=provider_url;self.worker_id=str(uuid4())
    def dispatch(self,tenant: str,operation_id: str)->dict:
        name=next((n for n in ('a','b') if fixture_id(n,'tenant')==tenant),None)
        if name is None:raise ValueError('UNKNOWN_FIXTURE_TENANT')
        actor=fixture_id(name,'service')
        roots=self.db.read_index(tenant,actor,'operation',operation_id)
        if not roots:raise ValueError('NOT_FOUND')
        snap=self.db.snapshot(tenant,actor,roots[0]['root_id'])
        op=next((o for o in snap['operations'] if o['operation_id']==operation_id),None)
        if op is None:raise ValueError('NOT_FOUND')
        from .execution_validation import referenced_blobs,validate_operation_execution
        binding=op['binding'];config=op['manifest']['_fixture_config']
        root=next(r for r in snap['roots'] if r['root_id']==op['root_id'])
        bytes_by_id={blob:self.store.read(tenant,blob) for blob in referenced_blobs(op)}
        validate_operation_execution(op,root['contract'],snap['approvals'],blob_bytes=bytes_by_id,now=snap['server_time'],evidence_records=snap['evidence'])
        body=bytes_by_id[binding['payload']['blob_id']]
        if op['state']=='OUTCOME_UNKNOWN' and config.get('profile')!='qualified_fake':raise ValueError('REPLAY_NOT_QUALIFIED')
        attempt=self.db.command(tenant,actor,'attempt',str(uuid4()),{'operation_id':operation_id,'worker_id':self.worker_id,'expected_fence':str(op['fence'])})
        # start_attempt commits its ledger charge before any network request.
        number=attempt.get('attempt_number',attempt.get('number',attempt.get('attempt_count')))
        fence=attempt.get('fence')
        if 'attempt' in attempt:
            number=attempt['attempt'].get('number',attempt['attempt'].get('attempt_number'));fence=attempt['attempt']['fence']
        if number is None:
            state=self.db.snapshot(tenant,actor,op['root_id'])
            current=next(o for o in state['operations'] if o['operation_id']==operation_id)
            number=current['attempt_count'];fence=current['fence']
        outcome='UNKNOWN';receipt={};provider_id=None
        try:
            status,raw=one_request(self.provider_url,'POST','/emails',body,{'Content-Type':'application/json','Idempotency-Key':binding['provider_key'],'X-Fixture-Fault':config.get('fault','accept')},timeout=5)
            if status==200:
                receipt=json.loads(raw)
                if receipt.get('request_digest')==raw_digest(body) and isinstance(receipt.get('id'),str):outcome='ACCEPTED';provider_id=receipt['id']
            # Every unrecognized response is unknown, including mismatched 409.
        except (OSError,ValueError,http.client.HTTPException):pass
        pause=os.environ.get('STEERARCO_TEST_PAUSE_AFTER_PROVIDER')
        if pause:
            # Deterministic process-kill barrier enabled only in fixture mode.
            with open(pause,'w') as marker:marker.write(f'{operation_id}:{outcome}')
            while os.path.exists(pause):time.sleep(.05)
        return self.db.command(tenant,actor,'finish',str(uuid4()),{'operation_id':operation_id,'attempt_number':str(number),'fence':str(fence),'outcome':outcome,'evidence':{'request_digest':binding['request_digest'],'provider_receipt':receipt},'provider_message_id':provider_id})

class BrokerHandler(JSONHandler):
    def do_GET(self):self.respond(200,{'status':'ok'})
    def do_POST(self):
        token=self.headers.get('Authorization','').removeprefix('Bearer ')
        if not hmac.compare_digest(token,self.server.token):return self.respond(403,{'code':'FORBIDDEN'})
        if self.path!='/dispatch':return self.respond(404,{'code':'NOT_FOUND'})
        try:
            from .contracts import strict_loads
            p=strict_loads(self.read_body());result=self.server.broker.dispatch(p['tenant_id'],p['operation_id']);self.respond(200,result)
        except Exception as exc:self.respond(409,{'code':getattr(exc,'code',str(exc).split('\n')[0])})

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--fake-provider',action='store_true');parser.add_argument('--host',default=os.environ.get('BIND_HOST','127.0.0.1'));parser.add_argument('--port',type=int);args=parser.parse_args()
    if os.environ.get('STEERARCO_MODE')!='local-fixture':raise SystemExit('M1 fixture processes require STEERARCO_MODE=local-fixture; live sending is disabled')
    server=ThreadingHTTPServer((args.host,args.port or (8091 if args.fake_provider else 8093)),FakeHandler if args.fake_provider else BrokerHandler)
    if args.fake_provider:server.provider=FakeProvider(os.environ.get('FAKE_PROVIDER_DB','.runtime/provider.sqlite'))
    else:
        from .database import Database
        from .storage import HTTPStore
        server.broker=Broker(Database(os.environ['DATABASE_URL']),HTTPStore(),os.environ.get('FAKE_PROVIDER_URL','http://127.0.0.1:8091'));server.token=os.environ['STEERARCO_BROKER_TOKEN']
    server.serve_forever()

if __name__=='__main__':main()
