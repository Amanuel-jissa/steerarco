"""Reviewed simulator palette. Data cannot name executable modules or URLs."""
from copy import deepcopy

from ..contracts import ContractError, semantic_digest


def port(type_, provenance, sensitivity='FINANCIAL', *, on=None):
    return {'type': type_, 'provenance': provenance, 'sensitivity': sensitivity,
            'outcomes': on or ['*']}


CASE = port('Case', 'CONFIRMED')
PAYMENT = port('Payment', 'TRUSTED')
BUNDLE = port('ExactBundle', 'EXACT')
APPROVAL = port('ApprovedBundle', 'AUTHORITY')
NOTICE = port('ExactNotice', 'EXACT', 'CONTACT')
ATTEMPT = port('RefundAttempt', 'TRUSTED')
ISSUED = port('IssuedRefund', 'TRUSTED')
DIMENSIONS = ('read_calls', 'write_ops', 'send_ops', 'attempt_calls', 'app_egress_bytes')


def block(name, kind, inputs, outputs, outcomes, costs=(0, 0, 0, 0, 0), config=None):
    body = {'schema_version': 'steerarco.block/2', 'name': name, 'version': '1',
            'kind': kind, 'inputs': inputs, 'outputs': outputs, 'outcomes': outcomes,
            'costs': dict(zip(DIMENSIONS, map(str, costs))), 'config': config or {},
            'qualification': 'SIMULATOR', 'network_destinations': [], 'model_disclosure': False}
    return {**body, 'digest': semantic_digest('reviewed-block', body)}


PALETTE = {item['name']: item for item in [
    block('case.confirm', 'HUMAN', {'case': CASE}, {'case': CASE}, ['confirmed']),
    block('payment.inspect', 'OBSERVE', {'case': CASE},
          {'payment': port('Payment', 'TRUSTED', on=['done'])}, ['done', 'unknown'], (1, 0, 0, 1, 256)),
    block('policy.amount_at_most', 'PURE', {'case': CASE}, {}, ['allowed', 'denied'],
          config={'maximum_minor': 'uint63'}),
    block('notice.render', 'PURE', {'case': CASE}, {'notice': NOTICE}, ['done']),
    block('bundle.prepare', 'PURE', {'case': CASE, 'payment': PAYMENT}, {'bundle': BUNDLE}, ['done']),
    block('bundle.prepare_notice', 'PURE', {'case': CASE, 'payment': PAYMENT, 'notice': NOTICE}, {'bundle': BUNDLE}, ['done']),
    block('approval.exact', 'HUMAN', {'bundle': BUNDLE}, {'approval': APPROVAL}, ['approved', 'declined']),
    block('refund.create', 'EFFECT', {'approval': APPROVAL, 'payment': PAYMENT}, {'attempt': ATTEMPT},
          ['done', 'no_effect', 'unknown'], (1, 1, 0, 2, 8448)),
    block('refund.observe', 'OBSERVE', {'attempt': ATTEMPT},
          {'issued': port('IssuedRefund', 'TRUSTED', on=['issued'])},
          ['issued', 'pending', 'failed', 'unknown'], (1, 0, 0, 1, 256), {'max_reads': 'observation_bound'}),
    block('notice.send', 'EFFECT', {'approval': APPROVAL, 'notice': NOTICE, 'issued': ISSUED}, {},
          ['done', 'no_effect', 'unknown'], (1, 0, 1, 2, 8448)),
    block('content.note', 'PURE', {'text': port('Text', 'UNTRUSTED', 'PUBLIC')},
          {'text': port('Text', 'UNTRUSTED', 'PUBLIC')}, ['done']),
    block('terminal.success', 'TERMINAL', {}, {}, [], config={'predicates': 'predicates'}),
    block('terminal.failed', 'TERMINAL', {}, {}, [], config={'reason': 'reason'}),
    block('terminal.pause', 'TERMINAL', {}, {}, [], config={'reason': 'reason', 'resume': 'resume'}),
]}
REGISTRY_DIGEST = semantic_digest('block-registry', PALETTE)


def resolve(reference):
    if not isinstance(reference, dict) or set(reference) != {'name', 'version', 'digest'}:
        raise ContractError('INVALID_BLOCK_REFERENCE')
    registered = PALETTE.get(reference['name'])
    if registered is None or reference['version'] != registered['version'] or reference['digest'] != registered['digest']:
        raise ContractError('UNREVIEWED_BLOCK')
    return registered


def reference(name):
    b = PALETTE[name]
    return {k: b[k] for k in ('name', 'version', 'digest')}


def node(id_, name, inputs=None, outcomes=None, config=None):
    return {'id': id_, 'block': reference(name), 'inputs': inputs or {},
            'outcomes': outcomes or {}, 'config': config or {}}


def output(node_, port_):
    return {'node': node_, 'port': port_}


def semantic_program(program):
    """Wire normalization only; compiler and independent verifier share syntax."""
    value = deepcopy(program)
    value['nodes'] = sorted(value['nodes'], key=lambda n: n['id'])
    value['goal'] = sorted(value['goal'])
    for item in value['nodes']:
        if item['block']['name'] == 'terminal.success' and isinstance(item['config'].get('predicates'), list):
            item['config']['predicates'] = sorted(item['config']['predicates'])
    return value


def template(name):
    if name not in ('refund_only', 'refund_then_notice'):
        raise ContractError('UNSUPPORTED_WORKFLOW')
    notice = name == 'refund_then_notice'
    goal = ['refund.issued', 'notice.accepted'] if notice else ['refund.issued']
    nodes = [node('confirm', 'case.confirm', {'case': {'control': 'case'}}, {'confirmed': 'inspect'}),
        node('inspect', 'payment.inspect', {'case': output('confirm', 'case')},
             {'done': 'render' if notice else 'prepare', 'unknown': 'source_unavailable'})]
    if notice:
        nodes.append(node('render', 'notice.render', {'case': output('confirm', 'case')}, {'done': 'prepare'}))
    inputs = {'case': output('confirm', 'case'), 'payment': output('inspect', 'payment')}
    if notice:
        inputs['notice'] = output('render', 'notice')
    nodes.extend([
        node('prepare', 'bundle.prepare_notice' if notice else 'bundle.prepare', inputs, {'done': 'approve'}),
        node('approve', 'approval.exact', {'bundle': output('prepare', 'bundle')},
             {'approved': 'refund', 'declined': 'declined'}),
        node('refund', 'refund.create', {'approval': output('approve', 'approval'), 'payment': output('inspect', 'payment')},
             {'done': 'observe', 'no_effect': 'failed', 'unknown': 'observe'}),
        node('observe', 'refund.observe', {'attempt': output('refund', 'attempt')},
             {'issued': 'notify' if notice else 'complete', 'pending': 'pending', 'failed': 'failed', 'unknown': 'unknown'},
             {'max_reads': '8'}),
    ])
    if notice:
        nodes.append(node('notify', 'notice.send', {'approval': output('approve', 'approval'),
            'notice': output('render', 'notice'), 'issued': output('observe', 'issued')},
            {'done': 'complete', 'no_effect': 'notice_failed', 'unknown': 'notice_unknown'}))
        nodes.extend([
            node('notice_failed', 'terminal.failed', config={'reason': 'NOTICE_NO_EFFECT'}),
            node('notice_unknown', 'terminal.pause', config={'reason': 'NOTICE_UNKNOWN', 'resume': None}),
        ])
    nodes.extend([
        node('complete', 'terminal.success', config={'predicates': goal}),
        node('failed', 'terminal.failed', config={'reason': 'REFUND_FAILED'}),
        node('declined', 'terminal.failed', config={'reason': 'REVIEW_DECLINED'}),
        node('source_unavailable', 'terminal.pause', config={'reason': 'SOURCE_UNKNOWN', 'resume': None}),
        node('pending', 'terminal.pause', config={'reason': 'REFUND_PENDING', 'resume': 'observe'}),
        node('unknown', 'terminal.pause', config={'reason': 'REFUND_UNKNOWN', 'resume': 'observe'}),
    ])
    return deepcopy({'schema_version': 'steerarco.workflow/2', 'name': name,
        'template_id': name + '-v1', 'entry': 'confirm',
        'controls': {'case': {'type': 'Case', 'provenance': 'CONFIRMED', 'sensitivity': 'FINANCIAL', 'source': 'confirmed_case'}},
        'nodes': nodes, 'goal': goal, 'limits': {'max_nodes': '128', 'max_edges': '512', 'max_paths': '256'},
        'budgets': {'read_calls': '32', 'write_ops': '1', 'send_ops': '1' if notice else '0',
                    'attempt_calls': '32', 'app_egress_bytes': '65536'}})
