"""Outbox scheduler: no provider credential and no direct provider transport."""
from __future__ import annotations
import json
import os
import time
from uuid import uuid4
from .broker import one_request
from .fixtures import fixture_id

def tick(db,broker_url,token):
    for name in ('a','b'):
        tenant=fixture_id(name,'tenant');actor=fixture_id(name,'service')
        # Publishing a durable audit event never triggers a provider call. A crash
        # before acknowledgement may publish the same event_id again.
        for event in db.pending_outbox(tenant,actor):
            print(json.dumps({'channel':'outbox','event_id':event['event_id'],'root_id':event['root_id'],'sequence':event['sequence'],'kind':event['kind']},separators=(',',':')),flush=True)
            db.acknowledge_outbox(tenant,actor,event['event_id'])
        state=db.snapshot(tenant,actor)
        for operation in state['operations']:
            if operation['state']=='ATTEMPT_STARTED':
                try:db.command(tenant,actor,'recover',str(uuid4()),{'operation_id':operation['operation_id']})
                except Exception:pass  # live lease remains live; never resend on error
            if operation['state']!='DISPATCH_COMMITTED' and not (operation['state']=='OUTCOME_UNKNOWN' and operation.get('replay_requested')):continue
            try:
                one_request(broker_url,'POST','/dispatch',json.dumps({'tenant_id':tenant,'operation_id':operation['operation_id']}).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+token},timeout=45)
            except (OSError,ValueError):pass

def main():
    if os.environ.get('STEERARCO_MODE')!='local-fixture':raise SystemExit('M1 requires local-fixture mode')
    from .database import Database
    db=Database(os.environ['DATABASE_URL']);db.startup_check()
    while True:
        try:tick(db,os.environ.get('STEERARCO_BROKER_URL','http://127.0.0.1:8093'),os.environ['STEERARCO_BROKER_TOKEN'])
        except Exception as exc:print('worker blocked:',getattr(exc,'code',type(exc).__name__),flush=True)
        time.sleep(.25)

if __name__=='__main__':main()
