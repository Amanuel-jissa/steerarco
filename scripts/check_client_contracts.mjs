/** Run the shipped TypeScript contract code in Node, without a second implementation. */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildSync } from '../client/node_modules/esbuild/lib/main.js';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const bundle=buildSync({entryPoints:[path.join(root,'client/src/contracts.ts')],bundle:true,format:'esm',platform:'node',write:false});
const c=await import('data:text/javascript;base64,'+Buffer.from(bundle.outputFiles[0].text).toString('base64'));
const vectors=JSON.parse(fs.readFileSync(path.join(root,'tests/hash_vectors.json'),'utf8'));
let assertions=0;
function assert(value,label){assertions++;if(!value)throw Error(label);}
function rejects(fn,label){let rejected=false;try{fn();}catch{rejected=true;}assert(rejected,label);}
for(const vector of vectors)assert(await c.digest(vector.kind,vector.input)===vector.expected,'hash '+vector.name);
assert(c.uint63('9007199254740993')===9007199254740993n,'large integer');
assert(c.int64('-9223372036854775808')===-9223372036854775808n,'signed minimum');
for(const value of ['-0','01','+1','1e3','9223372036854775808',1,true])rejects(()=>c.uint63(value),'integer rejected '+value);
for(const raw of ['{"a":"x","a":"y"}','{"a":"x","\\u0061":"y"}','{"x":1}','{"x":-0}','{"x":1e3}','{"x":NaN}','{"x":"\\ud800"}','{"é":"x"}'])rejects(()=>c.strictParse(raw),'parse rejected '+raw);
for(const filename of fs.readdirSync(path.join(root,'examples')).filter(f=>f.endsWith('.json'))){
  const record=c.strictParse(fs.readFileSync(path.join(root,'examples',filename),'utf8'),filename==='layout.json');
  c.validateRecord(record);assertions++;
  if(record.schema_version){record.unknown_permission=true;rejects(()=>c.validateRecord(record),'unknown field '+filename);}
}
const message=JSON.parse(fs.readFileSync(path.join(root,'examples/message.json'),'utf8'));
for(const change of [{to:[]},{to:['a..b@example.com']},{sender_mailbox:'x@-invalid.example'}])rejects(()=>c.validateRecord({...message,...change},'Message'),'mailbox invariant');
rejects(()=>c.validateRecord({kind:'scalar',type:'boolean',value:'true'},'Term'),'scalar mismatch');
assert(c.canonical(c.normalize({to:['b@example.com','a@example.com','b@example.com'],attachments:['b','a']}))==='{"attachments":["b","a"],"to":["a@example.com","b@example.com"]}','ordered/set distinction');
assert(c.canonical(c.normalize({provenance:['\uE000','😀']}))==='{"provenance":["😀",""]}','UTF16 set order');
console.log(JSON.stringify({status:'PASS',runtime:process.version,vectors:vectors.length,assertions,implementation:'client/src/contracts.ts'}));
