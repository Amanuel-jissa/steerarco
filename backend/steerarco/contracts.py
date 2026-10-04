"""Strict executable wire profile; no transport float enters semantic data.

The JSON Schema remains the source for record shapes. Calls validate using a
local-only reference registry; data cannot select schemas or verifier code.
"""
from __future__ import annotations
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import hashlib
import json
import math
import re
from typing import Any
from jsonschema import Draft202012Validator, FormatChecker

MAX_UINT63 = (1 << 63) - 1
MIN_INT64 = -(1 << 63)
ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / 'contracts/kernel.schema.json').read_text())

class ContractError(ValueError):
    def __init__(self, code: str, detail: str = ''):
        self.code = code
        super().__init__(code + (': ' + detail if detail else ''))


def uint63(value: Any) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'0|[1-9][0-9]{0,18}', value):
        raise ContractError('INVALID_UINT63')
    result = int(value)
    if result > MAX_UINT63:
        raise ContractError('INTEGER_OVERFLOW')
    return result


def int64(value: Any) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'0|-?[1-9][0-9]{0,18}', value):
        raise ContractError('INVALID_INT64')
    result = int(value)
    if not MIN_INT64 <= result <= MAX_UINT63:
        raise ContractError('INTEGER_OVERFLOW')
    return result


def checked_add(left: int, right: int, *, signed: bool = False) -> int:
    minimum = MIN_INT64 if signed else 0
    if type(left) is not int or type(right) is not int or not minimum <= left <= MAX_UINT63 or not minimum <= right <= MAX_UINT63:
        raise ContractError('INTEGER_OVERFLOW')
    result = left + right
    if not minimum <= result <= MAX_UINT63:
        raise ContractError('INTEGER_OVERFLOW')
    return result


def _profile(value: Any, *, allow_numbers: bool = False, depth: int = 0) -> None:
    if depth > 96:
        raise ContractError('JSON_DEPTH_LIMIT')
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise ContractError('NON_ASCII_KEY')
            _profile(child, allow_numbers=allow_numbers, depth=depth+1)
    elif isinstance(value, list):
        for child in value:
            _profile(child, allow_numbers=allow_numbers, depth=depth+1)
    elif isinstance(value, str):
        if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise ContractError('LONE_SURROGATE')
    elif value is not None and type(value) is not bool:
        if not allow_numbers or type(value) not in (int, float) or not math.isfinite(value):
            raise ContractError('NUMERIC_JSON_FORBIDDEN')
        if value == 0 and math.copysign(1, value) < 0:
            raise ContractError('NEGATIVE_ZERO')


def strict_loads(raw: str | bytes, *, allow_numbers: bool = False) -> Any:
    if len(raw) > 4 * 1024 * 1024:
        raise ContractError('JSON_SIZE_LIMIT')
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ContractError('DUPLICATE_KEY', key)
            out[key] = value
        return out
    def number(value):
        if not allow_numbers:
            raise ContractError('NUMERIC_JSON_FORBIDDEN')
        if re.fullmatch(r'-0(?:\.0*)?(?:[Ee][+-]?0+)?', value):
            raise ContractError('NEGATIVE_ZERO')
        return float(value) if any(c in value for c in '.eE') else int(value)
    def invalid(_):
        raise ContractError('NONFINITE')
    try:
        value = json.loads(raw, object_pairs_hook=pairs, parse_int=number, parse_float=number, parse_constant=invalid)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ContractError('INVALID_JSON') from exc
    _profile(value, allow_numbers=allow_numbers)
    return value


def canonical(value: Any) -> bytes:
    _profile(value)
    # Keys are ASCII; Python code-point and JCS UTF-16 sorting coincide.
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


SET_FIELDS = frozenset({'to','cc','bcc','client_ids','document_ids','source_fields','allowed_actions','restrictions','provenance','provenance_evidence_ids','source_evidence_ids','evidence_ids','dependencies','review_evidence_ids','trusted_writer_ids','trusted_live_writes','health_flags','unresolved_operation_ids','unresolved_obligation_ids','obligation_ids','required_guards'})


def normalize(value: Any) -> Any:
    """Only declared set-valued properties are normalized; text is untouched."""
    _profile(value)
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            child = normalize(child)
            if key in SET_FIELDS and isinstance(child, list):
                unique = {canonical(v): v for v in child}
                child = [unique[k] for k in sorted(unique, key=lambda raw: raw.decode('utf-8').encode('utf-16-be'))]
            result[key] = child
        return result
    return value


def digest(kind: str, value: Any) -> str:
    if not re.fullmatch(r'[a-z][a-z0-9_\-]*', kind):
        raise ContractError('INVALID_DIGEST_DOMAIN')
    return hashlib.sha256(f'steerarco:{kind}:1\n'.encode() + canonical(value)).hexdigest()


def semantic_digest(kind: str, value: Any) -> str:
    return digest(kind, normalize(value))


FORMATS = FormatChecker()
@FORMATS.checks('uint63', raises=ContractError)
def _uint(value):
    uint63(value)
    return True

@FORMATS.checks('int64', raises=ContractError)
def _int(value):
    int64(value)
    return True


def _semantic_scalars(value: Any) -> None:
    if isinstance(value, dict):
        if value.get('kind') in ('scalar','literal'):
            typ, scalar = value.get('type'), value.get('value')
            if typ == 'uint63': uint63(scalar)
            elif typ == 'int64': int64(scalar)
            elif typ == 'boolean' and type(scalar) is not bool: raise ContractError('SCALAR_TYPE_MISMATCH')
            elif typ == 'string' and not isinstance(scalar, str): raise ContractError('SCALAR_TYPE_MISMATCH')
        for key, child in value.items():
            if key in ('sender_mailbox',):
                validate_mailbox(child)
            elif key in ('to','cc','bcc') and isinstance(child,list):
                for mailbox in child: validate_mailbox(mailbox)
            _semantic_scalars(child)
    elif isinstance(value, list):
        for child in value: _semantic_scalars(child)


def validate_mailbox(value: str) -> None:
    if not isinstance(value,str) or len(value) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+", value):
        raise ContractError('INVALID_MAILBOX')
    local, domain = value.rsplit('@',1)
    if len(local)>64 or local.startswith('.') or local.endswith('.') or '..' in local:
        raise ContractError('INVALID_MAILBOX')
    if any(not label or len(label)>63 or label.startswith('-') or label.endswith('-') for label in domain.split('.')):
        raise ContractError('INVALID_MAILBOX')


def validate_record(value: Any, definition: str | None = None) -> dict:
    _profile(value, allow_numbers=definition == 'Layout' or (isinstance(value,dict) and value.get('schema_version') == 'steerarco.layout/1'))
    if definition is not None and definition not in SCHEMA['$defs']:
        raise ContractError('UNKNOWN_SCHEMA')
    schema = SCHEMA if definition is None else {'$defs':SCHEMA['$defs'], '$ref':'#/$defs/'+definition}
    errors = sorted(Draft202012Validator(schema, format_checker=FORMATS).iter_errors(value), key=lambda e:str(e.path))
    if errors:
        raise ContractError('SCHEMA_INVALID', errors[0].message[:300])
    _semantic_scalars(value)
    if isinstance(value, dict) and value.get('schema_version') == 'steerarco.task/1':
        # Document-only packages have no destination. Mail retains its exact
        # one-recipient contract, independently rechecked by the mail adapter.
        if any(a['name'] == 'mail.send' for a in value['scope']['allowed_actions']) and len(value['scope']['to']) != 1:
            raise ContractError('INVALID_MAILBOX_SCOPE')
    if isinstance(value,dict) and value.get('schema_version') == 'steerarco.attempt/1':
        if uint63(value['number']) == 0: raise ContractError('INVALID_ATTEMPT_NUMBER')
        if value['ended_at'] and value['ended_at'] < value['started_at']: raise ContractError('INVALID_TIME_ORDER')
    if isinstance(value,dict) and value.get('schema_version') == 'steerarco.budget_scope/1':
        for dim, cap in value['approved'].items():
            if checked_add(uint63(value['spent'][dim]), uint63(value['held'][dim])) > uint63(cap):
                raise ContractError('CAP_BELOW_CONSUMPTION')
        if value['scope_id'] == value['parent_scope_id']: raise ContractError('SCOPE_CYCLE')
    return deepcopy(value)


# Descriptive guards are server-computed assertions, never accepted from HTTP.
TRANSITIONS: dict[str, dict[tuple[str,str], set[str]]] = {'OPERATION':{},'NODE':{},'RUN':{}}
def _transition(entity, source, target, *guards):
    TRANSITIONS[entity][(source,target)] = set(guards)

_transition('OPERATION','PROPOSED','RESERVED','exact_approval','current_gates','capacity')
for state in ('PROPOSED','RESERVED','DISPATCH_COMMITTED'):
    _transition('OPERATION',state,'CANCELLED_NO_ATTEMPT','no_durable_attempt','fenced')
_transition('OPERATION','RESERVED','DISPATCH_COMMITTED','ticket_valid','current_gates','fenced')
_transition('OPERATION','DISPATCH_COMMITTED','ATTEMPT_STARTED','current_gates','fenced','attempt_charged')
_transition('OPERATION','OUTCOME_UNKNOWN','ATTEMPT_STARTED','qualified_replay','same_binding','current_gates','fenced','attempt_charged')
for state in ('ATTEMPT_STARTED','OUTCOME_UNKNOWN'):
    _transition('OPERATION',state,'SUCCEEDED','verified_accepted')
    _transition('OPERATION',state,'FAILED_NO_EFFECT','verified_no_effect')
_transition('OPERATION','ATTEMPT_STARTED','OUTCOME_UNKNOWN','ambiguous_outcome')
_transition('OPERATION','OUTCOME_UNKNOWN','CONSERVATIVE_SPENT','entitled_resolution','uncertainty_retained')
for state in ('WAITING_INPUT','CONDITIONAL','BLOCKED'):
    _transition('NODE',state,'READY','inputs_bound','predecessors_succeeded','guard_true','concrete_validated')
_transition('NODE','WAITING_REVIEW','READY','verified_review','concrete_validated','inputs_bound','predecessors_succeeded','guard_true')
_transition('NODE','READY','WAITING_REVIEW','review_required')
_transition('NODE','READY','AUTHORIZING','fenced')
_transition('NODE','AUTHORIZING','RESERVED','current_gates','capacity')
_transition('NODE','RESERVED','COMMITTED','current_gates','fenced')
_transition('NODE','COMMITTED','IN_FLIGHT','attempt_charged','fenced')
_transition('NODE','READY','SUCCEEDED','pure_action','verified_output')
for state in ('IN_FLIGHT','UNKNOWN'):
    _transition('NODE',state,'SUCCEEDED','verified_accepted')
    _transition('NODE',state,'FAILED_NO_EFFECT','verified_no_effect')
_transition('NODE','IN_FLIGHT','UNKNOWN','ambiguous_outcome')
_transition('NODE','UNKNOWN','IN_FLIGHT','qualified_replay','same_binding','current_gates','attempt_charged','fenced')
for state in ('WAITING_INPUT','CONDITIONAL','READY','WAITING_REVIEW','AUTHORIZING','RESERVED','BLOCKED'):
    _transition('NODE',state,'CANCELLED','no_durable_attempt','fenced')
    if state != 'BLOCKED': _transition('NODE',state,'BLOCKED','blocking_gate')
_transition('NODE','CONDITIONAL','SKIPPED','guard_false','concrete_validated')
_transition('RUN','DRAFT','CONFIRMED','human_confirmation')
_transition('RUN','CONFIRMED','RUNNING','concrete_validated','current_gates')
for pause,guard in [('PAUSED_REVIEW','review_required'),('PAUSED_EVIDENCE','evidence_required')]:
    _transition('RUN','RUNNING',pause,guard)
    _transition('RUN',pause,'RUNNING','verified_input','concrete_validated','current_gates')
for state in ('CONFIRMED','RUNNING','PAUSED_REVIEW','PAUSED_EVIDENCE'):
    _transition('RUN',state,'STOP_REQUESTED','stop_recorded')
    _transition('RUN',state,'QUIESCENT','no_schedulable_forward_work','health_projected')
_transition('RUN','STOP_REQUESTED','QUIESCENT','no_schedulable_forward_work','health_projected')


def check_transition(entity: str, source: str, target: str, guards) -> None:
    required = TRANSITIONS.get(entity.upper(),{}).get((source,target))
    if required is None: raise ContractError('INVALID_TRANSITION',f'{entity} {source} -> {target}')
    missing = required - set(guards)
    if missing: raise ContractError('TRANSITION_GUARD_FAILED', ','.join(sorted(missing)))


def validate_budget_scopes(scopes) -> None:
    records={record['scope_id']:validate_record(record,'BudgetScope') for record in scopes}
    if len(records)!=len(scopes): raise ContractError('DUPLICATE_SCOPE')
    for record in records.values():
        seen={record['scope_id']}; child=record
        while child['parent_scope_id'] is not None:
            parent=records.get(child['parent_scope_id'])
            if parent is None: raise ContractError('MISSING_SCOPE_ANCESTOR')
            if parent['scope_id'] in seen: raise ContractError('SCOPE_CYCLE')
            if parent['tenant_id']!=record['tenant_id'] or parent['root_id']!=record['root_id']: raise ContractError('SCOPE_ROOT_MISMATCH')
            if any(uint63(child['approved'][dim])>uint63(parent['approved'][dim]) for dim in child['approved']): raise ContractError('CHILD_CAP_EXCEEDS_ANCESTOR')
            seen.add(parent['scope_id']);child=parent
