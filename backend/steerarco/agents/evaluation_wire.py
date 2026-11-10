"""Stdlib-only client validation of the generated, closed evaluation contracts.

Validation is not authority. The server always rechecks current kernel state.
"""
from datetime import datetime
import json
import re

from .evaluation_schema import SCHEMA


def matches(value, schema, depth=0):
    if depth>64: return False
    if '$ref' in schema: return matches(value,SCHEMA['$defs'][schema['$ref'].split('/')[-1]],depth+1)
    if 'anyOf' in schema and not any(matches(value,s,depth+1) for s in schema['anyOf']): return False
    if 'oneOf' in schema and sum(matches(value,s,depth+1) for s in schema['oneOf'])!=1: return False
    if 'const' in schema and (type(value)!=type(schema['const']) or value!=schema['const']): return False
    if 'enum' in schema and value not in schema['enum']: return False
    kind='null' if value is None else 'boolean' if isinstance(value,bool) else {str:'string',dict:'object',list:'array'}.get(type(value))
    if kind is None: return False
    kinds=schema.get('type'); kinds=[kinds] if isinstance(kinds,str) else kinds
    if kinds and kind not in kinds: return False
    if kind=='string':
        if not schema.get('minLength',0)<=len(value)<=schema.get('maxLength',1_000_000): return False
        if 'pattern' in schema and not re.search(schema['pattern'],value): return False
        fmt=schema.get('format')
        if fmt=='uint63' and (not re.fullmatch(r'0|[1-9][0-9]{0,18}',value) or int(value)>9223372036854775807): return False
        if fmt=='uuid' and not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',value): return False
        if fmt=='email' and '@' not in value: return False
        if fmt=='date-time':
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})',value): return False
            try: datetime.fromisoformat(value.upper().replace('Z','+00:00'))
            except ValueError: return False
    if kind=='array':
        if not schema.get('minItems',0)<=len(value)<=schema.get('maxItems',1_000_000): return False
        if schema.get('uniqueItems') and len({json.dumps(v,sort_keys=True) for v in value})!=len(value): return False
        if 'items' in schema and not all(matches(v,schema['items'],depth+1) for v in value): return False
    if kind=='object':
        if not schema.get('minProperties',0)<=len(value)<=schema.get('maxProperties',1_000_000): return False
        if not set(schema.get('required',[]))<=set(value): return False
        for k,v in value.items():
            if not isinstance(k,str) or ('propertyNames' in schema and not matches(k,schema['propertyNames'],depth+1)): return False
            if k in schema.get('properties',{}):
                if not matches(v,schema['properties'][k],depth+1): return False
            elif schema.get('additionalProperties') is False: return False
            elif isinstance(schema.get('additionalProperties'),dict) and not matches(v,schema['additionalProperties'],depth+1): return False
    return True


def validate(value, definition):
    from .client import GovernanceError
    if definition not in SCHEMA['$defs'] or not matches(value,SCHEMA['$defs'][definition]):
        raise GovernanceError('INVALID_EVALUATION_SCHEMA')
    return value
