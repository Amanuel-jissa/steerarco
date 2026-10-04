"""Approved implementation interface; no caller-controlled imports or transport.

Adapters resolve actual arguments/footprints from a frozen package and entitled
state. Every concrete segment is independently validated before the existing
SQL authority, ledger and effect machinery can dispatch it.
"""
from __future__ import annotations
from typing import Protocol
from .contracts import ContractError, canonical, semantic_digest, validate_record
from .pddl import import_pddl


class ToolAdapter(Protocol):
    actions: tuple[str, ...]
    def observations(self, identity, root, context): ...
    def propose(self, identity, root, context, proposal, key): ...
    def review(self, identity, root, context, key): ...
    def approve(self, identity, root, context, request, key): ...


def compile_segment(implementation, package, contract, symbols, calls, *, concrete=False,
                    facts=None, quantities=None, footprints=None):
    source = implementation.pddl()
    imported = import_pddl(source['domain'], source['problem_template'],
        approved_domain=package['domain'], manifest=package['evidence_manifest'],
        action_contracts={a['action']['name']: a for a in implementation.actions()},
        object_bindings=symbols)
    return imported.compile_plan(calls, contract_digest=semantic_digest('task', contract),
        trusted_facts=facts, contract=contract, quantities=quantities,
        footprints=footprints, concrete=concrete)


def command(parameters=None, *, binding=None, challenge=None, revision='1'):
    return {'schema_version': 'steerarco.command/1', 'expected_revision': revision,
            'binding_digest': binding, 'challenge': challenge, 'parameters': parameters or {}}


def human(identity):
    if identity['kind'] != 'HUMAN':
        raise ContractError('HUMAN_APPROVAL_REQUIRED')


def lifecycle_status(root, snapshot, fallback):
    """Domain projections cannot hide a stopped root or unresolved effects."""
    if ('UNCERTAIN_EFFECT' in root.get('health_flags', []) or any(
            op['state'] in ('ATTEMPT_STARTED', 'OUTCOME_UNKNOWN', 'CONSERVATIVE_SPENT')
            for op in snapshot['operations'])):
        return 'UNCERTAIN'
    if root['outcome'] == 'CANCELLED' or root['lifecycle'] == 'STOP_REQUESTED':
        return 'CANCELLED'
    if root['outcome'] == 'FAILED':
        return 'BLOCKED'
    if root['lifecycle'] == 'DRAFT':
        return 'WAITING_CONFIRMATION'
    if root['lifecycle'] == 'PAUSED_EVIDENCE':
        return 'BLOCKED'
    return fallback


def require_compiled_equivalence(compiled, executed, actions):
    """Prove a PDDL proposal denotes the retained immutable execution segment.

    PDDL compiler IDs and provisional slots are not execution identities. The
    existing operation supplies those immutable identities. Bound action inputs,
    goals and dependency order must agree exactly. A guard may repeat an action's
    grounded precondition, because the native validator checks it independently.
    This check never replaces validation of either segment or operation bindings.
    """
    validate_record(compiled, 'IR'); validate_record(executed, 'IR')
    shared = ('tenant_id', 'root_id', 'revision', 'contract_revision',
              'contract_digest', 'policy_epoch', 'domain_digest',
              'evidence_digest', 'segment_goal')
    if any(compiled[k] != executed[k] for k in shared):
        raise ContractError('COMPILED_EXECUTION_MISMATCH')
    if len(compiled['nodes']) != len(executed['nodes']):
        raise ContractError('COMPILED_EXECUTION_MISMATCH')
    registry = {a['action']['digest']: a for a in actions}

    def ground(value, bindings):
        if isinstance(value, list):
            return [ground(v, bindings) for v in value]
        if not isinstance(value, dict):
            return value
        if value.get('kind') == 'var':
            binding = bindings.get(value['name'], {})
            if binding.get('kind') != 'object':
                raise ContractError('COMPILED_EXECUTION_MISMATCH')
            return {'kind': 'object', 'type': binding['type'], 'id': binding['object_id']}
        return {k: ground(v, bindings) for k, v in value.items()}

    for left, right in zip(compiled['nodes'], executed['nodes']):
        material = ('action', 'inputs', 'outputs', 'bindings', 'barrier', 'conditional')
        if any(left[k] != right[k] for k in material):
            raise ContractError('COMPILED_EXECUTION_MISMATCH')
        action = registry.get(left['action']['digest'])
        if action is None or action['action'] != left['action']:
            raise ContractError('COMPILED_EXECUTION_MISMATCH')
        if (left['effect_slot'] is None) != (right['effect_slot'] is None):
            raise ContractError('COMPILED_EXECUTION_MISMATCH')
        if left['guard'] != right['guard']:
            redundant = ({'op': 'and', 'args': []}, ground(action['precondition'], left['bindings']))
            if left['guard'] not in redundant or right['guard'] not in redundant:
                raise ContractError('COMPILED_EXECUTION_MISMATCH')

    def edges(ir):
        indexes = {node['node_id']: str(index) for index, node in enumerate(ir['nodes'])}
        if len(indexes) != len(ir['nodes']):
            raise ContractError('COMPILED_EXECUTION_MISMATCH')
        result = []
        for edge in ir['edges']:
            if edge['from_node'] not in indexes or edge['to_node'] not in indexes:
                raise ContractError('COMPILED_EXECUTION_MISMATCH')
            result.append(canonical({**edge, 'from_node': indexes[edge['from_node']],
                                     'to_node': indexes[edge['to_node']]}))
        return sorted(result)
    if edges(compiled) != edges(executed):
        raise ContractError('COMPILED_EXECUTION_MISMATCH')
