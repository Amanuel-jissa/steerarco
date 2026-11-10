"""Independent iterative workflow verifier and concrete segment checks.

It does not invoke the compiler's topological/type/cost traversal. Registry
declarations and wire primitives are shared; path facts and availability are
replayed independently. Validation never produces an execution permission.
"""
from ..contracts import ContractError, canonical, checked_add, semantic_digest, uint63
from .blocks import DIMENSIONS, resolve, semantic_program


FACTS = {'refund.issued': 'issued', 'refund.created': 'created', 'notice.accepted': 'notified'}


def verify_program(program):
    nodes = {n['id']: n for n in program['nodes']}
    frontier = [(program['entry'], frozenset(), frozenset(), (), {d: 0 for d in DIMENSIONS})]
    totals = {d: 0 for d in DIMENSIONS}
    paths, steps = 0, 0
    while frontier:
        current, facts, ports, history, costs = frontier.pop()
        steps += 1
        if steps > 32768 or current in history or current not in nodes:
            raise ContractError('NATIVE_WORKFLOW_CYCLE_OR_LIMIT')
        item = nodes[current]; block = resolve(item['block']); name = block['name']
        history = (*history, current)
        if set(item['inputs']) != set(block['inputs']):
            raise ContractError('NATIVE_INPUT_PORTS')
        for input_name, reference in item['inputs'].items():
            if 'node' in reference and (reference['node'], reference['port']) not in ports:
                raise ContractError('UNAVAILABLE_PATH_INPUT')
            if 'node' in reference:
                producer = resolve(nodes[reference['node']]['block'])['outputs'][reference['port']]
            else:
                producer = program['controls'][reference['control']]
                if (producer.get('source') == 'confirmed_case' and producer['type'] != 'Case'
                        or producer.get('source') == 'agent_proposal' and producer['provenance'] != 'UNTRUSTED'
                        or producer.get('source') not in ('confirmed_case', 'agent_proposal')):
                    raise ContractError('NATIVE_UNTRUSTED_CONTROL')
            expected = block['inputs'][input_name]
            if (producer['type'], producer['provenance'], producer['sensitivity']) != (expected['type'], expected['provenance'], expected['sensitivity']):
                raise ContractError('NATIVE_TYPE_OR_PROVENANCE_MISMATCH')
        if name in ('refund.create', 'notice.send') and 'approved' not in facts:
            raise ContractError('APPROVAL_DOES_NOT_DOMINATE')
        if name == 'refund.create' and 'payment' not in facts:
            raise ContractError('TRUSTED_PAYMENT_REQUIRED')
        if name == 'notice.send' and 'issued' not in facts:
            raise ContractError('ISSUANCE_DOES_NOT_DOMINATE')
        if name == 'notice.render' and 'confirmed' not in facts:
            raise ContractError('CONFIRMED_CONTROL_REQUIRED')
        multiplier = uint63(item['config']['max_reads']) if name == 'refund.observe' else 1
        current_costs = {d: checked_add(costs[d], uint63(block['costs'][d]) * multiplier) for d in DIMENSIONS}
        if block['kind'] == 'TERMINAL':
            paths += 1
            if paths > uint63(program['limits']['max_paths']):
                raise ContractError('WORKFLOW_PATH_LIMIT')
            if name == 'terminal.success':
                required = set(program['goal']) | set(item['config']['predicates'])
                if not all(FACTS.get(p) in facts for p in required):
                    raise ContractError('UNOBSERVED_SUCCESS_PREDICATE')
            resume = item['config'].get('resume')
            if resume is not None:
                target = nodes.get(resume)
                if (target is None or target['block']['name'] != 'refund.observe'
                        or not all('control' in r or (r['node'], r['port']) in ports for r in target['inputs'].values())):
                    raise ContractError('UNSAFE_RESUME_POINT')
            for d in DIMENSIONS:
                totals[d] = max(totals[d], current_costs[d])
            continue
        if set(item['outcomes']) != set(block['outcomes']):
            raise ContractError('MISSING_OUTCOME_HANDLER')
        for outcome, target in item['outcomes'].items():
            next_facts = set(facts)
            if name == 'case.confirm':
                next_facts.add('confirmed')
            elif name == 'payment.inspect' and outcome == 'done':
                next_facts.add('payment')
            elif name.startswith('bundle.prepare'):
                next_facts.add('prepared')
            elif name == 'approval.exact' and outcome == 'approved':
                if 'prepared' not in facts:
                    raise ContractError('EXACT_PREPARATION_REQUIRED')
                next_facts.add('approved')
            elif name == 'refund.create':
                if 'attempted' in facts:
                    raise ContractError('REPEATED_PRIMARY_EFFECT')
                next_facts.add('attempted')
                if outcome == 'done':
                    next_facts.add('created')
            elif name == 'refund.observe' and outcome == 'issued':
                if 'attempted' not in facts:
                    raise ContractError('OBSERVATION_OPERATION_REQUIRED')
                next_facts.update(('issued', 'created'))
            elif name == 'notice.send' and outcome == 'done':
                next_facts.add('notified')
            available = set(ports)
            for key, output in block['outputs'].items():
                if '*' in output['outcomes'] or outcome in output['outcomes']:
                    # Approval exists only on the approved branch.
                    if name != 'approval.exact' or outcome == 'approved':
                        available.add((current, key))
            frontier.append((target, frozenset(next_facts), frozenset(available), history, current_costs))
    return {'schema_version': 'steerarco.workflow_validation/1', 'valid': True,
            'semantic_digest': semantic_digest('workflow', semantic_program(program)), 'paths': str(paths),
            'maximum_costs': {d: str(v) for d, v in totals.items()}, 'authorization': False}


def verify_concrete_segment(program, node_id, context, bundle, stored_payloads, snapshot):
    """Revalidate actual selected operation bytes independently of graph planning."""
    from .fintech import validate_context, prepare_request
    from .runtime import runtime_for_request
    from .blocks import template
    # Runtime versions are resolved by the existing pinned request identity.
    validate_context(context)
    item = next((n for n in program['nodes'] if n['id'] == node_id), None)
    if item is None or item['block']['name'] not in ('refund.create', 'notice.send'):
        raise ContractError('NOT_AN_EFFECT_SEGMENT')
    role = 'refund' if item['block']['name'] == 'refund.create' else 'notice'
    workflow = bundle['body']['workflow']
    program_digest = semantic_digest('workflow', semantic_program(program))
    if workflow.startswith('published:'):
        expected_digest = workflow[len('published:'):]
    else:
        expected_program = semantic_program(template(workflow))
        expected_digest = semantic_digest('workflow', expected_program)
    if program_digest != expected_digest or snapshot['bundle']['digest'] != bundle['digest']:
        raise ContractError('CONCRETE_WORKFLOW_MISMATCH')
    approval = snapshot.get('approval')
    if not approval or approval['digest'] != bundle['digest']:
        raise ContractError('CONCRETE_APPROVAL_REQUIRED')
    if role == 'notice' and (snapshot['processing']['state'] != 'ISSUED' or snapshot['processing']['incident']):
        raise ContractError('CONCRETE_ISSUANCE_REQUIRED')
    effect = next((e for e in bundle['body']['effects'] if e['role'] == role), None)
    if effect is None or context != bundle['body']['context']:
        raise ContractError('CONCRETE_BINDING_MISMATCH')
    runtime = runtime_for_request(effect['request'])
    expected = prepare_request(bundle['root_id'], context, role, runtime)
    raw = canonical(expected)
    if len(raw) > 8192:
        raise ContractError('CONCRETE_REQUEST_SIZE_LIMIT')
    if expected != effect['request'] or raw != stored_payloads[role] or semantic_digest('exact-request', expected) != effect['request_digest']:
        raise ContractError('CONCRETE_REQUEST_MISMATCH')
    return {'valid': True, 'operation_id': effect['operation_id'], 'request_digest': effect['request_digest'],
            'workflow_digest': program_digest, 'authorization': False}
