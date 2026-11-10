"""Constrained workflow compiler. Layout never enters executable meaning."""
from collections import deque
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from ..contracts import ContractError, FORMATS, canonical, checked_add, semantic_digest, uint63
from .blocks import DIMENSIONS, PALETTE, REGISTRY_DIGEST, resolve, semantic_program
from .obligations import TEMPLATES
from .workflow_native import verify_program

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = json.loads((ROOT / 'contracts/workflow.schema.json').read_text())
MANDATORY_FIELDS = ['case_id', 'eligibility_revision', 'account', 'environment', 'charge',
    'policy_slot', 'amount_minor', 'currency', 'fee_ceiling_minor', 'contact', 'contact_revision',
    'notification_account', 'financial_limits', 'liabilities', 'exact_requests', 'unknown_outcomes']


def compiler_digest():
    return semantic_digest('workflow-compiler', {'version': '1', 'sources': {
        name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
        for name in ('workflows.py', 'workflow_native.py', 'blocks.py')},
        'schema': hashlib.sha256((ROOT / 'contracts/workflow.schema.json').read_bytes()).hexdigest()})


def validate_shape(program):
    if len(canonical(program)) > 262144:
        raise ContractError('WORKFLOW_SIZE_LIMIT')
    if not Draft202012Validator(SCHEMA, format_checker=FORMATS).is_valid(program):
        raise ContractError('INVALID_WORKFLOW_SCHEMA')


def validate_config(item, block):
    config = item['config']
    if set(config) != set(block['config']):
        raise ContractError('INVALID_BLOCK_CONFIG')
    for key, kind in block['config'].items():
        value = config[key]
        if kind == 'uint63':
            uint63(value)
        elif kind == 'observation_bound':
            if not 1 <= uint63(value) <= 32:
                raise ContractError('OBSERVATION_BOUND_REQUIRED')
        elif kind == 'predicates':
            if (not isinstance(value, list) or not value or len(set(value)) != len(value)
                    or set(value) - {'refund.created', 'refund.issued', 'notice.accepted'}):
                raise ContractError('INVALID_TERMINAL_PREDICATE')
        elif kind == 'reason':
            if not isinstance(value, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}', value):
                raise ContractError('INVALID_PAUSE_REASON')
        elif kind == 'resume':
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', value)):
                raise ContractError('INVALID_RESUME_POINT')


def compile_workflow(program):
    validate_shape(program)
    meaning = semantic_program(program)
    nodes = {n['id']: n for n in meaning['nodes']}
    if len(nodes) != len(meaning['nodes']):
        raise ContractError('DUPLICATE_NODE')
    if len(nodes) > min(128, uint63(meaning['limits']['max_nodes'])):
        raise ContractError('WORKFLOW_NODE_LIMIT')
    if uint63(meaning['limits']['max_paths']) > 256:
        raise ContractError('WORKFLOW_PATH_LIMIT')
    entry = meaning['entry']
    if entry not in nodes:
        raise ContractError('INVALID_ENTRY')
    blocks = {id_: resolve(n['block']) for id_, n in nodes.items()}
    parents = {id_: set() for id_ in nodes}
    edges = []
    for id_, item in nodes.items():
        block = blocks[id_]
        validate_config(item, block)
        if set(item['inputs']) != set(block['inputs']):
            raise ContractError('INVALID_INPUT_PORTS')
        if set(item['outcomes']) != set(block['outcomes']):
            raise ContractError('MISSING_OUTCOME_HANDLER')
        for outcome, target in item['outcomes'].items():
            if target not in nodes:
                raise ContractError('DANGLING_OUTCOME')
            parents[target].add(id_)
            edges.append({'from': id_, 'outcome': outcome, 'to': target})
        for key, ref in item['inputs'].items():
            expected = block['inputs'][key]
            if 'control' in ref:
                supplied = meaning['controls'].get(ref['control'])
            else:
                supplied = blocks.get(ref['node'], {}).get('outputs', {}).get(ref['port'])
            if supplied is None or any(supplied[k] != expected[k] for k in ('type', 'provenance', 'sensitivity')):
                raise ContractError('TYPE_OR_PROVENANCE_MISMATCH')
    if len(edges) > min(512, uint63(meaning['limits']['max_edges'])):
        raise ContractError('WORKFLOW_EDGE_LIMIT')
    pending = {id_: set(p) for id_, p in parents.items()}
    ready = deque(sorted(id_ for id_ in nodes if not pending[id_]))
    order = []
    while ready:
        id_ = ready.popleft(); order.append(id_)
        for target in sorted(set(nodes[id_]['outcomes'].values())):
            pending[target].remove(id_)
            if not pending[target]:
                ready.append(target)
    if len(order) != len(nodes):
        raise ContractError('WORKFLOW_CYCLE')
    reachable, todo = set(), [entry]
    while todo:
        id_ = todo.pop()
        if id_ not in reachable:
            reachable.add(id_); todo.extend(nodes[id_]['outcomes'].values())
    if reachable != set(nodes):
        raise ContractError('UNREACHABLE_NODE')
    dominators, maximum = {}, {}
    for id_ in order:
        dominators[id_] = {id_} | (set.intersection(*(dominators[p] for p in parents[id_])) if parents[id_] else set())
        for ref in nodes[id_]['inputs'].values():
            if 'node' in ref and (ref['node'] == id_ or ref['node'] not in dominators[id_]):
                raise ContractError('INPUT_DOES_NOT_DOMINATE')
        mult = uint63(nodes[id_]['config']['max_reads']) if blocks[id_]['name'] == 'refund.observe' else 1
        maximum[id_] = {d: checked_add(max((maximum[p][d] for p in parents[id_]), default=0),
                                      uint63(blocks[id_]['costs'][d]) * mult) for d in DIMENSIONS}
    effects = [blocks[id_]['name'] for id_ in order if blocks[id_]['kind'] == 'EFFECT']
    if effects.count('refund.create') != 1 or effects.count('notice.send') > 1:
        raise ContractError('UNSUPPORTED_EFFECT_MULTIPLICITY')
    roles = ['refund', 'notice'] if 'notice.send' in effects else ['refund']
    reference = TEMPLATES[meaning['template_id']]
    missing = sorted(set(reference['terminal_predicates']) - set(meaning['goal']))
    if roles != reference['required_effect_roles'] or missing:
        raise ContractError('INTENT_OBLIGATIONS_MISMATCH', ','.join(missing))
    totals = {d: max(cost[d] for cost in maximum.values()) for d in DIMENSIONS}
    for d in DIMENSIONS:
        if totals[d] > uint63(meaning['budgets'][d]):
            raise ContractError('WORKFLOW_BUDGET_EXCEEDED', d)
    independent = verify_program(meaning)
    if independent['maximum_costs'] != {d: str(v) for d, v in totals.items()}:
        raise ContractError('VALIDATOR_COST_DISAGREEMENT')
    digest = semantic_digest('workflow', meaning)
    return {'schema_version': 'steerarco.compiled_workflow/2', 'digest': digest,
        'compiler_digest': compiler_digest(), 'registry_digest': REGISTRY_DIGEST,
        'program': meaning, 'effect_roles': roles, 'terminal_predicates': meaning['goal'],
        'maximum_costs': independent['maximum_costs'], 'validation': independent,
        'segments': [{'id': id_, 'kind': blocks[id_]['kind'], 'nodes': [id_],
                      'requires_concrete_validation': blocks[id_]['kind'] == 'EFFECT'} for id_ in order],
        'front_panel': {'mandatory_fields': list(MANDATORY_FIELDS), 'controls': meaning['controls']},
        'diagram': {'nodes': [{'id': id_, 'label': blocks[id_]['name'], 'kind': blocks[id_]['kind']} for id_ in order], 'edges': edges}}


def authority_diff(before, after):
    """Explanatory structural/authority change; publication remains independent."""
    old = before['program'] if before else None
    new = after['program']
    prior = {n['id']: n for n in old['nodes']} if old else {}
    current = {n['id']: n for n in new['nodes']}
    reference = TEMPLATES[new['template_id']]
    removed = set(reference['terminal_predicates']) - set(new['goal'])
    if old:
        removed.update(set(old['goal']) - set(new['goal']))
        removed.update('effect:' + role for role in set(before['effect_roles']) - set(after['effect_roles']))
    return {'schema_version': 'steerarco.workflow_diff/1', 'authorization': False,
        'from_digest': before['digest'] if before else None, 'to_digest': after['digest'],
        'added_nodes': sorted(set(current) - set(prior)), 'removed_nodes': sorted(set(prior) - set(current)),
        'changed_nodes': sorted(k for k in set(current) & set(prior) if current[k] != prior[k]),
        'removed_obligations': sorted(removed),
        'changed_configurations': {k: {'before': prior[k]['config'], 'after': current[k]['config']}
                                   for k in sorted(set(current) & set(prior)) if prior[k]['config'] != current[k]['config']},
        'changed_outcomes': {k: {'before': prior[k]['outcomes'], 'after': current[k]['outcomes']}
                             for k in sorted(set(current) & set(prior)) if prior[k]['outcomes'] != current[k]['outcomes']},
        'effect_roles': after['effect_roles'], 'maximum_costs': after['maximum_costs'],
        'budget_increases': [d for d in DIMENSIONS if old and uint63(new['budgets'][d]) > uint63(old['budgets'][d])],
        'mandatory_review_fields': list(MANDATORY_FIELDS)}
