"""Create a NEW disposable simulator database and private service configurations.

Never resets an existing database. No external provider calls. The admin DSN is
used only here; it is absent from all generated runtime configuration files.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb

from ..authority import Authority, password_hash
from ..database import Database, DIMENSIONS
from ..domains.common import now_plus
from ..storage import FileStore
from .blocks import template
from .bundles import Bundles
from .simulator import Simulator
from .workflow_catalog import WorkflowCatalog

ROOT = Path(__file__).resolve().parents[3]


def private_json(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(json.dumps(value, indent=2)+'\n')


def bootstrap(admin, output, *, api_port=8900, authority_port=8901, broker_port=8902, cases=24, payment_max_age_seconds=30):
    output=Path(output).resolve()
    if output.exists(): raise ValueError('Choose a NEW output directory; existing evaluation state is preserved')
    if not 2 <= cases <= 100: raise ValueError('Case fixture count must be 2..100')
    if not 1 <= payment_max_age_seconds <= 120: raise ValueError('Payment evidence maximum age must be 1..120 seconds')
    options=conninfo_to_dict(admin)
    if options.get('host') not in ('localhost','127.0.0.1','::1'): raise ValueError('Disposable loopback PostgreSQL required')
    suffix=uuid4().hex[:12]; name='evaluation_'+suffix
    output.mkdir(mode=0o700,parents=True)
    with psycopg.connect(admin,autocommit=True) as conn:
        if int(conn.execute('SHOW server_version_num').fetchone()[0])//10000 != 18: raise ValueError('PostgreSQL 18 required')
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    owner=make_conninfo(**{**options,'dbname':name}); dsns={}
    with psycopg.connect(owner,autocommit=True) as conn:
        for path in sorted((ROOT/'db').glob('[0-9]*.sql')): conn.execute(path.read_text(),prepare=False)
        for role in ('api','authority','broker','writer'):
            login='eval_'+role+'_'+suffix; password=secrets.token_urlsafe(32)
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(sql.Identifier(login),sql.Literal(password)))
            conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier('steerarco_'+role),sql.Identifier(login)))
            dsns[role]=make_conninfo(**{**options,'dbname':name,'user':login,'password':password})
    tenant,client,human,author,service=[str(uuid4()) for _ in range(5)]
    identities={name:{'tenant_id':tenant,'principal_id':id_,'kind':'SERVICE' if name=='service' else 'HUMAN'}
                for name,id_ in (('owner',human),('author',author),('service',service))}
    with psycopg.connect(owner) as conn:
        conn.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)',(tenant,))
        policy={'evaluation':True,'evaluation_policy_slots':['customer-refund'],'evaluation_profile':'SIMULATOR',
                'evaluation_payment_max_age_seconds':str(payment_max_age_seconds)}
        conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,now())',(tenant,Jsonb(policy),'a'*64))
        for name_,role in (('owner','owner'),('author','reviewer'),('service','service')):
            i=identities[name_]
            conn.execute('INSERT INTO steerarco.memberships VALUES(%s,%s,%s,%s,%s,1,NULL)',
                (tenant,i['principal_id'],i['kind'],role,Jsonb({'evaluation':True,'client_ids':[client]})))
        for dimension in DIMENSIONS:
            conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,10000000)',(tenant,dimension))
    authority_origin=f'http://localhost:{authority_port}'; api_origin=f'http://127.0.0.1:{api_port}'; broker_origin=f'http://127.0.0.1:{broker_port}'
    db=Database(dsns['authority']); authority=Authority(db,[],authority_origin,api_origin)
    for identity,capability in ((identities['owner'],'publisher'),(identities['owner'],'job_approver'),(identities['author'],'author')):
        authority.command(identities['owner'],'control','workflow_role',str(uuid4()),{'principal_id':identity['principal_id'],'capability':capability})
    store=FileStore(output/'objects',dsns['writer']); provider=Simulator(output/'provider.sqlite')
    execution=Bundles(dsns['broker'],store); api=Bundles(db); catalog=WorkflowCatalog(db)
    api.configure_runtime(identities['owner'],api.runtime); catalog.configure(identities['owner'],str(uuid4()),{'expected_revision':'0'})
    versions={}
    for name_ in ('refund_only','refund_then_notice'):
        draft=catalog.draft(identities['author'],str(uuid4()),{'draft_id':str(uuid4()),'expected_revision':'0','program':template(name_),'layout':{}})
        report=catalog.validate_draft(identities['owner'],draft['draft_id'])
        versions[name_]=catalog.publish(identities['owner'],str(uuid4()),{'draft_id':draft['draft_id'],'expected_revision':draft['revision'],'digest':report['compiled']['digest']})['digest']
    for number in range(cases):
        workflow='refund_only' if number%2==0 else 'refund_then_notice'
        currency=('USD','JPY','KWD')[(number//2)%3]
        context={'case_id':f'evaluation-{number+1:02d}','eligibility_revision':'1','account':'sim-account','environment':'simulator',
            'charge':f'sim-charge-{number+1:02d}','policy_slot':'customer-refund','amount_minor':'5000','currency':currency,
            'fee_ceiling_minor':'0','contact':f'customer-{number+1:02d}@example.invalid','contact_revision':'1','notification_account':'sim-mail-account'}
        provider.seed_payment(context['account'],context['charge'],currency=currency,refundable_minor='10000')
        provider.seed_case(context,workflow)
        execution.record_resolution(identities['service'],provider.resolve(context['account'],context['charge']))
        execution.record_case(identities['service'],provider.inspect_case(context['case_id'],'1'))
        with psycopg.connect(owner) as conn:
            conn.execute('INSERT INTO steerarco.evaluation_case_access VALUES(%s,%s,%s)',(tenant,context['case_id'],client))
    starts,ends=now_plus(-60),now_plus(7*86400)
    api.configure_finance(identities['owner'],[{'dimension_key':dimension,'currency':currency,'window_id':'evaluation-week',
        'approved':'1000000','liability_ceiling':'1000000','starts_at':starts,'ends_at':ends,'timezone':'UTC','recurrence':'FIXED'}
        for dimension in ('tenant','account:simulator:sim-account') for currency in ('USD','JPY','KWD')])
    users=[]; logins=[]
    for name_ in ('owner','author'):
        password=secrets.token_urlsafe(24); identity=identities[name_]
        users.append({'username':name_,'name':name_.capitalize(),'password_hash':password_hash(password),
                      'tenant_id':tenant,'principal_id':identity['principal_id']})
        logins.append({'username':name_,'password':password,'principal_id':identity['principal_id']})
    token=secrets.token_urlsafe(48)
    shared={'profile':'SIMULATOR','broker_origin':broker_origin,'rpc_token':token}
    configs={
        'api':{**shared,'role':'api','origin':api_origin,'database_url':dsns['api']},
        'authority':{**shared,'role':'authority','origin':authority_origin,'runtime_origin':api_origin,
            'database_url':dsns['authority'],'users':users,'static_dir':str(ROOT/'client/dist')},
        'broker':{**shared,'role':'broker','origin':broker_origin,'database_url':dsns['broker'],
            'writer_database_url':dsns['writer'],'store_dir':str(output/'objects'),'simulator_file':str(output/'provider.sqlite'),
            'services':{tenant:identities['service']}},
    }
    for name_,config in configs.items(): private_json(output/(name_+'.json'),config)
    private_json(output/'synthetic-logins.json',{'profile':'SIMULATOR','logins':logins,'tenant_id':tenant,'client_id':client})
    result={'schema_version':'steerarco.local_setup/2','database':name,'profile':'SIMULATOR','tenant_id':tenant,'client_id':client,
            'operator_url':authority_origin,'agent_url':api_origin,'versions':versions,'fixture_cases':str(cases),
            'window_id':'evaluation-week','window_ends_at':ends,'configuration_directory':str(output),
            'credentials_file':str(output/'synthetic-logins.json'),'payment_max_age_seconds':str(payment_max_age_seconds),
            'external_test':'NOT_QUALIFIED','production':'DISABLED'}
    private_json(output/'manifest.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cases',type=int,default=24)
    parser.add_argument('--payment-max-age-seconds',type=int,default=30)
    for name,default in (('api',8900),('authority',8901),('broker',8902)): parser.add_argument('--'+name+'-port',type=int,default=default)
    args=parser.parse_args()
    result=bootstrap(os.environ['STEERARCO_TEST_ADMIN_DSN'],args.output,cases=args.cases,
        api_port=args.api_port,authority_port=args.authority_port,broker_port=args.broker_port,payment_max_age_seconds=args.payment_max_age_seconds)
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
