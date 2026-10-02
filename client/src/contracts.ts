/** Shared strict semantic transport. Never convert a budget to Number. */
import { kernelSchema } from './kernel-schema';
export type * from './kernel-types';
export type JsonValue = null | boolean | string | JsonValue[] | { [key: string]: JsonValue };
const MAX = (1n << 63n) - 1n;
export function uint63(value: unknown): bigint {
  if (typeof value !== 'string' || !/^(0|[1-9][0-9]{0,18})$/.test(value)) throw Error('INVALID_UINT63');
  const result = BigInt(value); if (result > MAX) throw Error('INTEGER_OVERFLOW'); return result;
}
export const parseUInt = uint63;
export function int64(value: unknown): bigint {
  if (typeof value !== 'string' || !/^(0|-?[1-9][0-9]{0,18})$/.test(value)) throw Error('INVALID_INT64');
  const result = BigInt(value); if (result < -(1n << 63n) || result > MAX) throw Error('INTEGER_OVERFLOW'); return result;
}
function stringCheck(value: string): void {
  for (let i=0; i<value.length; i++) {
    const c=value.charCodeAt(i);
    if (c>=0xd800 && c<=0xdbff) { const next=value.charCodeAt(++i); if (!(next>=0xdc00 && next<=0xdfff)) throw Error('LONE_SURROGATE'); }
    else if(c>=0xdc00 && c<=0xdfff) throw Error('LONE_SURROGATE');
  }
}
export function canonical(value: unknown, depth=0): string {
  if(depth>96) throw Error('JSON_DEPTH_LIMIT');
  if (value===null || typeof value==='boolean') return JSON.stringify(value);
  if (typeof value==='string') { stringCheck(value); return JSON.stringify(value); }
  if (Array.isArray(value)) return '['+value.map(v=>canonical(v,depth+1)).join(',')+']';
  if (typeof value==='object' && value!==null) {
    const object=value as Record<string,unknown>, keys=Object.keys(object).sort();
    if(keys.some(k=>!/^[\x00-\x7f]*$/.test(k))) throw Error('NON_ASCII_KEY');
    return '{'+keys.map(k=>JSON.stringify(k)+':'+canonical(object[k],depth+1)).join(',')+'}';
  }
  throw Error('NUMERIC_JSON_FORBIDDEN');
}
const sets=new Set(['to','cc','bcc','client_ids','document_ids','source_fields','allowed_actions','restrictions','provenance','provenance_evidence_ids','source_evidence_ids','evidence_ids','dependencies','review_evidence_ids','trusted_writer_ids','trusted_live_writes','health_flags','unresolved_operation_ids','unresolved_obligation_ids','obligation_ids','required_guards']);
export function normalize(value: unknown): JsonValue {
  canonical(value);
  if(Array.isArray(value)) return value.map(normalize);
  if(value!==null && typeof value==='object') {
    const out:Record<string,JsonValue>={};
    for(const [key,raw] of Object.entries(value)) {
      let child=normalize(raw);
      if(sets.has(key) && Array.isArray(child)) {
        const unique=new Map(child.map(v=>[canonical(v),v]));
        child=[...unique.keys()].sort().map(k=>unique.get(k)!);
      }
      Object.defineProperty(out,key,{value:child,enumerable:true,writable:true,configurable:true});
    }
    return out;
  }
  return value as JsonValue;
}
export async function digest(kind: string,value: unknown): Promise<string> {
  if(!/^[a-z][a-z0-9_-]*$/.test(kind)) throw Error('INVALID_DIGEST_DOMAIN');
  const data=new TextEncoder().encode('steerarco:'+kind+':1\n'+canonical(value));
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256',data))].map(n=>n.toString(16).padStart(2,'0')).join('');
}
export async function semanticDigest(kind:string,value:unknown):Promise<string>{ return digest(kind,normalize(value)); }
/** Parse ourselves: JSON.parse cannot reveal duplicate keys, including escaped aliases. */
export function strictParse(raw:string,allowNumbers=false): unknown {
  if(raw.length>4*1024*1024) throw Error('JSON_SIZE_LIMIT');
  let offset=0;
  function whitespace(){while(/[\x20\t\r\n]/.test(raw[offset]??'!')) offset++;}
  function string():string {
    const start=offset++; let escaped=false;
    while(offset<raw.length) {
      const c=raw[offset++];
      if(c==='"' && !escaped){const s=JSON.parse(raw.slice(start,offset)) as string;stringCheck(s);return s;}
      if(c==='\\' && !escaped) escaped=true; else escaped=false;
    }
    throw Error('INVALID_JSON');
  }
  function value(depth:number):unknown {
    if(depth>96) throw Error('JSON_DEPTH_LIMIT'); whitespace();const c=raw[offset];
    if(c==='"') return string();
    if(c==='{') {
      offset++;whitespace();const out:Record<string,unknown>=Object.create(null),seen=new Set<string>();
      if(raw[offset]==='}'){offset++;return out;}
      for(;;){
        whitespace();if(raw[offset]!=='"')throw Error('INVALID_JSON');const key=string();
        if(!/^[\x00-\x7f]*$/.test(key))throw Error('NON_ASCII_KEY');if(seen.has(key))throw Error('DUPLICATE_KEY');seen.add(key);
        whitespace();if(raw[offset++]!==':')throw Error('INVALID_JSON');out[key]=value(depth+1);whitespace();
        const end=raw[offset++];if(end==='}')return out;if(end!==',')throw Error('INVALID_JSON');
      }
    }
    if(c==='['){offset++;whitespace();const out:unknown[]=[];if(raw[offset]===']'){offset++;return out;}for(;;){out.push(value(depth+1));whitespace();const end=raw[offset++];if(end===']')return out;if(end!==',')throw Error('INVALID_JSON');}}
    for(const [token,result] of [['true',true],['false',false],['null',null]] as const){if(raw.startsWith(token,offset)){offset+=token.length;return result;}}
    const number=raw.slice(offset).match(/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/);
    if(number){if(!allowNumbers)throw Error('NUMERIC_JSON_FORBIDDEN');offset+=number[0].length;const n=Number(number[0]);if(!Number.isFinite(n)||Object.is(n,-0))throw Error('INVALID_NUMBER');return n;}
    throw Error('INVALID_JSON');
  }
  const result=value(0);whitespace();if(offset!==raw.length)throw Error('INVALID_JSON');return result;
}
// Supported vocabulary is checked against the authoritative schema by generation
// and cross-runtime conformance tests. This is wire validation, never authority.
type Schema={ [key:string]:any };
export function validateRecord(value:unknown,definition?:string):unknown {
  const root=kernelSchema as Schema;
  function test(v:any,s:Schema):boolean {
    if(s.$ref)return test(v,root.$defs[s.$ref.split('/').pop()]);
    if(s.oneOf)return s.oneOf.filter((n:Schema)=>test(v,n)).length===1;
    if(s.anyOf)return s.anyOf.some((n:Schema)=>test(v,n));
    if('const' in s && v!==s.const)return false;
    if(s.enum && !s.enum.includes(v))return false;
    const actual=v===null?'null':Array.isArray(v)?'array':typeof v;
    if(s.type && !(Array.isArray(s.type)?s.type:[s.type]).includes(actual))return false;
    if(actual==='string'){
      if(s.maxLength!==undefined && [...v].length>s.maxLength)return false;
      if(s.pattern && !new RegExp(s.pattern).test(v))return false;
      try{if(s.format==='uint63')uint63(v);if(s.format==='int64')int64(v);}catch{return false;}
      if(s.format==='date-time' && (!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$/.test(v)||!Number.isFinite(Date.parse(v))||v.startsWith('0000')||new Date(v).toISOString()!==v.slice(0,23)+'Z'))return false;
    }
    if(actual==='array'){
      if(s.maxItems!==undefined && v.length>s.maxItems)return false;
      if(s.minItems!==undefined && v.length<s.minItems)return false;
      if(s.uniqueItems && new Set(v.map((x:unknown)=>canonical(x))).size!==v.length)return false;
      if(s.items && !v.every((x:unknown)=>test(x,s.items)))return false;
    }
    if(actual==='object'){
      if(s.required?.some((k:string)=>!Object.hasOwn(v,k)))return false;
      for(const k of Object.keys(v)){
        if(s.propertyNames && !test(k,s.propertyNames))return false;
        if(s.properties && Object.hasOwn(s.properties,k)){if(!test(v[k],s.properties[k]))return false;}
        else if(s.additionalProperties===false)return false;
        else if(typeof s.additionalProperties==='object' && !test(v[k],s.additionalProperties))return false;
      }
    }
    return true;
  }
  // Layout numbers never enter semantic canonicalization.
  const layout=definition==='Layout' || (value as any)?.schema_version==='steerarco.layout/1';
  if(!layout)canonical(value);
  else { const walk=(v:any):void=>{if(typeof v==='number' && (!Number.isFinite(v)||Object.is(v,-0)))throw Error('INVALID_NUMBER');if(typeof v==='string')stringCheck(v);if(v && typeof v==='object')Object.entries(v).forEach(([k,x])=>{if(!/^[\x00-\x7f]*$/.test(k))throw Error('NON_ASCII_KEY');walk(x);});};walk(value); }
  if(definition && !root.$defs[definition])throw Error('UNKNOWN_SCHEMA');
  if(!test(value,definition?root.$defs[definition]:root))throw Error('SCHEMA_INVALID');
  function scalar(v:any):void{
    if(v && typeof v==='object'){
      if(v.kind==='scalar'||v.kind==='literal'){
        if(v.type==='uint63')uint63(v.value);else if(v.type==='int64')int64(v.value);
        else if(v.type==='boolean' && typeof v.value!=='boolean')throw Error('SCALAR_TYPE_MISMATCH');
        else if(v.type==='string' && typeof v.value!=='string')throw Error('SCALAR_TYPE_MISMATCH');
      }
      for(const [key,child] of Object.entries(v)){if(key==='sender_mailbox')validateMailbox(child);else if(['to','cc','bcc'].includes(key)&&Array.isArray(child))child.forEach(validateMailbox);scalar(child);}
    }
  }
  scalar(value);
  const record=value as any;
  if(record?.schema_version==='steerarco.attempt/1'){if(uint63(record.number)===0n)throw Error('INVALID_ATTEMPT_NUMBER');if(record.ended_at && record.ended_at<record.started_at)throw Error('INVALID_TIME_ORDER');}
  if(record?.schema_version==='steerarco.budget_scope/1'){for(const dim of Object.keys(record.approved)){if(uint63(record.spent[dim])+uint63(record.held[dim])>uint63(record.approved[dim]))throw Error('CAP_BELOW_CONSUMPTION');}if(record.scope_id===record.parent_scope_id)throw Error('SCOPE_CYCLE');}
  return value;
}

export function validateMailbox(value:unknown):void{
  if(typeof value!=='string'||value.length>254||!/^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+$/.test(value))throw Error('INVALID_MAILBOX');
  const parts=value.split('@');if(parts.length!==2)throw Error('INVALID_MAILBOX');const [local,domain]=parts;
  if(local.length>64||local.startsWith('.')||local.endsWith('.')||local.includes('..')||domain.split('.').some(label=>!label||label.length>63||label.startsWith('-')||label.endsWith('-')))throw Error('INVALID_MAILBOX');
}
