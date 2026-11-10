/** Run the shipped TypeScript validator on server-built PostgreSQL projections. */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildSync } from '../client/node_modules/esbuild/lib/main.js';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const result=buildSync({entryPoints:[path.join(root,'client/src/evaluation-contracts.ts')],bundle:true,format:'esm',platform:'node',write:false});
const contract=await import('data:text/javascript;base64,'+Buffer.from(result.outputFiles[0].text).toString('base64'));
const source=process.argv[2] || path.join(root,'fixtures/evaluation/job-views.json');
const views=JSON.parse(fs.readFileSync(source,'utf8'));
let assertions=0;
function check(value,label){assertions++; if(!value)throw Error(label);}
function rejects(fn,label){let rejected=false;try{fn();}catch{rejected=true;}check(rejected,label);}
for(const view of views){
  check(contract.parseEvaluation(JSON.stringify(view),'JobView').bundle_digest===view.bundle_digest,'server digest preserved');
  for(const mutate of [v=>{v.view_revision=1;}, v=>{v.view_revision='9223372036854775808';},
      v=>{v.authority_grant=true;}, v=>{v.case.amount_minor='01';}, v=>{v.job_id='not-a-uuid';},
      v=>{v.envelope.deadline='2026-02-31T00:00:00Z';},v=>{delete v.action_decisions;}]){
    const bad=structuredClone(view);mutate(bad);
    rejects(()=>contract.validateEvaluation(bad,'JobView'),'invalid wire rejected');
  }
}
for(const raw of ['{"view_revision":"1","view_revision":"2"}','{"amount_minor":1}','{"x":NaN}','{"x":"\\ud800"}']){
  rejects(()=>contract.parseEvaluation(raw,'JobView'),'ambiguous JSON rejected');
}
const approval={bundle_id:views[0].bundle_id,digest:views[0].bundle_digest,challenge_digest:'a'.repeat(64),expected_view_revision:views[0].view_revision};
check(contract.validateEvaluation(approval,'ApproveBundle').expected_view_revision===views[0].view_revision,'expected revision required');
rejects(()=>contract.validateEvaluation({...approval,expected_view_revision:'-1'},'ApproveBundle'),'invalid revision');
const receipt={schema_version:'steerarco.command_receipt/2',command_id:'a'.repeat(64),request_digest:'b'.repeat(64),command:'/v2/evaluation/proposals',result_kind:'CURRENT_STATUS',dispatch_permit:false};
check(contract.validateEvaluation(receipt,'CommandReceipt').dispatch_permit===false,'receipt is data only');
rejects(()=>contract.validateEvaluation({...receipt,dispatch_permit:true},'CommandReceipt'),'receipt cannot grant a permit');
rejects(()=>contract.validateEvaluation({...receipt,authority:true},'CommandReceipt'),'receipt cannot smuggle authority');
console.log(JSON.stringify({status:'PASS',runtime:process.version,server_views:views.length,assertions,implementation:'client/src/evaluation-contracts.ts'}));
