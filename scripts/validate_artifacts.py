from pathlib import Path
import json,sys,subprocess,hashlib,re,datetime
import jsonschema
from pglast import parse_sql
P=Path(__file__).resolve().parents[1];report={'schema_version':'steerarco.validation_report/1','executed_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'scope':'Authoring checks only; no production runtime, network provider or PostgreSQL engine tested.','checks':[],'production_gates':'NOT_RUN'}
def record(name,detail):report['checks'].append({'name':name,'status':'PASS','detail':detail})
s=json.loads((P/'contracts/kernel.schema.json').read_text());jsonschema.Draft202012Validator.check_schema(s)
checker=jsonschema.FormatChecker()
@checker.checks('uint63')
def checkuint(v):return isinstance(v,str) and bool(re.fullmatch('0|[1-9][0-9]*',v)) and int(v)<=2**63-1
@checker.checks('int64')
def checkint(v):return isinstance(v,str) and bool(re.fullmatch('0|-?[1-9][0-9]*',v)) and -2**63<=int(v)<=2**63-1
v=jsonschema.Draft202012Validator(s,format_checker=checker)
for f in (P/'examples').glob('*.json'):
 errs=list(v.iter_errors(json.loads(f.read_text())))
 if errs:
  print(f, '\n'.join(e.message for e in errs)[:2000]);
  for x in errs[0].context:
   if len(x.path)>0:print('  ',list(x.path),x.message[:350])
  raise SystemExit(1)
boundaries=[('UInt','9223372036854775807',True),('UInt','9223372036854775808',False),('UInt',9007199254740993,False),('Int64','-9223372036854775808',True),('Int64','-9223372036854775809',False),('Int64','-0',False)]
for name,value,valid in boundaries:
 scalar=jsonschema.Draft202012Validator(s['$defs'][name],format_checker=checker)
 assert scalar.is_valid(value)==valid,(name,value)
record('integer_schema_boundaries',{'assertions':len(boundaries),'scope':'Wire integer range/shape only'})
record('kernel_schema_examples',{'definitions':len(s['$defs']),'examples':len(list((P/'examples').glob('*.json'))),'validator':'jsonschema Draft202012 + UUID/date-time + custom uint63/int64 checkers','limitation':'Does not establish artifact provenance or semantic validity; fixtures contain synthetic blob hashes.'})
openapi=json.loads((P/'contracts/openapi.json').read_text());defs=openapi['components']['schemas']
def refs(x):
 if isinstance(x,dict):
  for k,y in x.items():
   if k=='$ref' and y.startswith('#/components/schemas/'):assert y.split('/')[-1] in defs,y
   else:refs(y)
 elif isinstance(x,list):
  for y in x:refs(y)
refs(openapi)
for d in defs.values():jsonschema.Draft202012Validator.check_schema(d)
record('openapi_shapes_refs',{'paths':len(openapi['paths']),'limitation':'Static schema/ref check, not HTTP integration or full OpenAPI conformance validator.'})
cases=json.loads((P/'tests/cases.json').read_text());case_schema=json.loads((P/'contracts/test_cases.schema.json').read_text());jsonschema.validate(cases,case_schema)
ids={x['id'] for x in cases['cases']};reqs=json.loads((P/'tests/requirements.json').read_text())['requirements']
for r in reqs:assert set(r['acceptance_tests'])<=ids,r
record('case_catalog_traceability',{'normative_cases':len(ids),'requirements':len(reqs),'case_status':'REQUIRED_NOT_RUN; definitions validated, not cases executed'})
statements=parse_sql((P/'db/001_core.sql').read_text())
record('sql_syntax',{'statements':len(statements),'parser':'pglast PostgreSQL grammar','limitation':'No PostgreSQL server available. FKs, migrations, procedures, constraints, roles, locks and transactions have NOT been executed.'})
for f in [P/'contracts/adapter_protocol.py',P/'reference/kernel_model.py',P/'reference/test_kernel_model.py']:
 compile(f.read_text(),str(f),'exec')
record('python_syntax',{'files':3})
run=subprocess.run([sys.executable,'-m','unittest','discover','-s',str(P/'reference'),'-p','test_*.py','-v'],capture_output=True,text=True)
assert run.returncode==0,run.stderr
(P/'tests/reference_test_output.txt').write_text(run.stderr)
record('reference_model_smoke_tests',{'count':len(re.findall(r'^test_',run.stderr,re.M)),'result':'PASS','limitation':'Serial in-memory/pickle model and deterministic fake provider. No real SQL concurrency, host/process durability, browser or network guarantee.'})
node=__import__('os').environ.get('CODEX_PRIMARY_RUNTIME_NODE','node')
run=subprocess.run([node,str(P/'reference/hash_vectors.mjs')],capture_output=True,text=True);assert run.returncode==0,run.stderr
record('python_javascript_hash_vectors',{'count':len(json.loads((P/'tests/hash_vectors.json').read_text())),'output':run.stdout.strip(),'limitation':'Restricted ASCII-key/no-number canonical profile; not full JCS conformance.'})
# Assertions caught during critical consistency review.
a=json.loads((P/'examples/approval.json').read_text());op=json.loads((P/'examples/operation.json').read_text());msg=json.loads((P/'examples/message.json').read_text());ir=json.loads((P/'examples/ir_concrete_send_segment.json').read_text())
sys.path.insert(0,str(P/'reference'));from kernel_model import digest
assert a['operation_id']==op['binding']['operation_id']
assert a['binding_digest']==digest('operation-binding',op['binding'])
assert op['binding']['manifest_digest']==digest('message',msg)
assert ir['contract_digest']==digest('task',json.loads((P/'examples/task.json').read_text()))
assert ir['evidence_digest']==digest('evidence-manifest',json.loads((P/'examples/evidence_manifest.json').read_text()))
record('fixture_binding_digests',{'assertions':5})
(P/'validation_report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
