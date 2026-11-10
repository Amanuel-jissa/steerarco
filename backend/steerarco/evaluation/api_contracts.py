"""Closed evaluation API records shared with generated TypeScript contracts."""
from functools import lru_cache
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from ..contracts import ContractError, FORMATS, canonical

SCHEMA = json.loads((Path(__file__).resolve().parents[3] / 'contracts/evaluation-api.schema.json').read_text())


@lru_cache(maxsize=128)
def validator(name):
    if name not in SCHEMA['$defs']:
        raise ContractError('UNKNOWN_SCHEMA')
    return Draft202012Validator({**SCHEMA, '$ref': '#/$defs/' + name}, format_checker=FORMATS)


def validate(value, name):
    canonical(value)
    if not validator(name).is_valid(value):
        raise ContractError('INVALID_EVALUATION_SCHEMA', name)
    return value
