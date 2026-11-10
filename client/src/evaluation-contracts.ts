/** Strict wire validation only; authority and action decisions stay on the server. */
import { canonical, strictParse, uint63 } from './contracts';
import { evaluationSchema } from './evaluation-schema';
export type * from './evaluation-types';

type Schema = { [key: string]: any };
const root: Schema = evaluationSchema;
function matches(value: any, schema: Schema): boolean {
  if (schema.$ref) return matches(value, root.$defs[schema.$ref.split('/').pop()]);
  if (schema.oneOf && schema.oneOf.filter((s: Schema) => matches(value, s)).length !== 1) return false;
  if (schema.anyOf && !schema.anyOf.some((s: Schema) => matches(value, s))) return false;
  if ('const' in schema && value !== schema.const) return false;
  if (schema.enum && !schema.enum.includes(value)) return false;
  const kind = value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
  if (schema.type && !(Array.isArray(schema.type) ? schema.type : [schema.type]).includes(kind)) return false;
  if (kind === 'string') {
    if (schema.minLength !== undefined && [...value].length < schema.minLength) return false;
    if (schema.maxLength !== undefined && [...value].length > schema.maxLength) return false;
    if (schema.pattern && !new RegExp(schema.pattern).test(value)) return false;
    try { if (schema.format === 'uint63') uint63(value); } catch { return false; }
    if (schema.format === 'uuid' && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) return false;
    if (schema.format === 'date-time') {
      const p = /^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:[Zz]|([+-])(\d{2}):(\d{2}))$/.exec(value);
      if (!p || !Number.isFinite(Date.parse(value)) || +p[1] === 0 || +p[4] > 23 || +p[5] > 59 || +p[6] > 59 || +(p[8] || 0) > 23 || +(p[9] || 0) > 59) return false;
      const calendar = new Date(value.slice(0, 10) + 'T00:00:00Z');
      if (!Number.isFinite(calendar.getTime()) || calendar.toISOString().slice(0, 10) !== value.slice(0, 10)) return false;
    }
  }
  if (kind === 'array') {
    if (schema.minItems !== undefined && value.length < schema.minItems) return false;
    if (schema.maxItems !== undefined && value.length > schema.maxItems) return false;
    if (schema.uniqueItems && new Set(value.map((v: unknown) => canonical(v))).size !== value.length) return false;
    if (schema.items && !value.every((v: unknown) => matches(v, schema.items))) return false;
  }
  if (kind === 'object') {
    if (schema.minProperties !== undefined && Object.keys(value).length < schema.minProperties) return false;
    if (schema.maxProperties !== undefined && Object.keys(value).length > schema.maxProperties) return false;
    if (schema.required?.some((key: string) => !Object.hasOwn(value, key))) return false;
    for (const key of Object.keys(value)) {
      if (schema.propertyNames && !matches(key, schema.propertyNames)) return false;
      if (schema.properties && Object.hasOwn(schema.properties, key)) {
        if (!matches(value[key], schema.properties[key])) return false;
      } else if (schema.additionalProperties === false) return false;
      else if (typeof schema.additionalProperties === 'object' && !matches(value[key], schema.additionalProperties)) return false;
    }
  }
  return true;
}

export function validateEvaluation<T>(value: unknown, definition: string): T {
  canonical(value);
  if (!Object.hasOwn(root.$defs, definition) || !matches(value, root.$defs[definition])) throw Error('INVALID_EVALUATION_SCHEMA');
  return value as T;
}

export function parseEvaluation<T>(raw: string, definition: string): T {
  return validateEvaluation<T>(strictParse(raw), definition);
}
