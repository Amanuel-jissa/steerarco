"""Local-only, versioned evaluation schemas; unknown fields are refused."""
import json
from pathlib import Path
from jsonschema import Draft202012Validator

from ..contracts import ContractError, FORMATS, canonical

SCHEMA = json.loads((Path(__file__).resolve().parents[3] / 'contracts/evaluation.schema.json').read_text())


def validate(value, name):
    canonical(value)  # Reject numeric JSON, non-ASCII keys and ambiguous values.
    schema = {**SCHEMA, '$ref': '#/$defs/' + name}
    errors = list(Draft202012Validator(schema, format_checker=FORMATS).iter_errors(value))
    if errors:
        raise ContractError('INVALID_EVALUATION_SCHEMA', name)
    return value
