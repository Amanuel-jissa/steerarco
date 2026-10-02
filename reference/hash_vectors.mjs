// Cross-runtime check for restricted semantic JSON: ASCII keys; no numbers.
// It is a design reference, not a complete JCS/strict-parser implementation.
import fs from 'node:fs';
import crypto from 'node:crypto';
function canonical(v) {
  if (v === null || typeof v === 'boolean') return JSON.stringify(v);
  if (typeof v === 'string') {
    if (/[\uD800-\uDFFF]/u.test(v)) throw Error('Lone surrogate forbidden');
    return JSON.stringify(v);
  }
  if (Array.isArray(v)) return '['+v.map(canonical).join(',')+']';
  if (typeof v === 'object') {
    const keys=Object.keys(v).sort();
    if (keys.some(k => !/^[\x00-\x7F]*$/.test(k))) throw Error('Non-ASCII property');
    // Direct serialization is essential: JSON.stringify(object) reorders
    // integer-like property keys even if insertion order was lexicographic.
    return '{'+keys.map(k => JSON.stringify(k)+':'+canonical(v[k])).join(',')+'}';
  }
  throw Error('Unsupported semantic value: '+typeof v);
}
const vectors=JSON.parse(fs.readFileSync(new URL('../tests/hash_vectors.json',import.meta.url),'utf8'));
for (const v of vectors) {
  const bytes='steerarco:'+v.kind+':1\n'+canonical(v.input);
  const actual=crypto.createHash('sha256').update(bytes,'utf8').digest('hex');
  if (actual!==v.expected) throw Error(v.name+' mismatch');
}
if (BigInt('9007199254740993').toString()!=='9007199254740993') throw Error('Integer transport');
process.stdout.write(JSON.stringify({vectors:vectors.length,status:'PASS',scope:'restricted ASCII-key, no-number semantic profile'})+'\n');
