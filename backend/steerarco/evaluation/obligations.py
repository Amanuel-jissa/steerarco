"""C2: candidate claims are compared with independent confirmed obligations.

This comparison is explanatory. The SQL insertion/admission checks enforce it;
neither a successful report nor a candidate-provided reference grants authority.
"""
from copy import deepcopy

from ..contracts import ContractError, semantic_digest
from .contracts import validate


TEMPLATES = {
    'refund_only-v1': {'schema_version': 'steerarco.template_obligations/1',
        'template_id': 'refund_only-v1', 'required_effect_roles': ['refund'],
        'terminal_predicates': ['refund.issued']},
    'refund_then_notice-v1': {'schema_version': 'steerarco.template_obligations/1',
        'template_id': 'refund_then_notice-v1', 'required_effect_roles': ['refund', 'notice'],
        'terminal_predicates': ['refund.issued', 'notice.accepted']},
}


def candidate(workflow, context):
    if workflow not in ('refund_only', 'refund_then_notice'):
        raise ContractError('UNSUPPORTED_WORKFLOW')
    template = TEMPLATES[workflow + '-v1']
    return {'schema_version': 'steerarco.intent_candidate/1', 'context': deepcopy(context),
            'effect_roles': list(template['required_effect_roles']),
            'terminal_predicates': list(template['terminal_predicates'])}


def authority_diff(proposed, confirmed):
    validate(proposed, 'IntentCandidate')
    reference, case = confirmed['template']['body'], confirmed['case']['body']
    # Callers must obtain confirmed from intent_snapshot, never from proposed.
    missing_roles = sorted(set(reference['required_effect_roles']) - set(proposed['effect_roles']))
    missing_terminals = sorted(set(reference['terminal_predicates']) - set(proposed['terminal_predicates']))
    changed = sorted(k for k in set(case['context']) | set(proposed['context'])
                     if case['context'].get(k) != proposed['context'].get(k))
    added_roles = sorted(set(proposed['effect_roles']) - set(reference['required_effect_roles']))
    return {'schema_version': 'steerarco.intent_diff/1',
            'decision': 'REJECTED' if missing_roles or missing_terminals or changed or added_roles else 'CONFORMS',
            'removed_obligations': [*['effect:' + r for r in missing_roles], *missing_terminals],
            'added_effect_roles': added_roles, 'changed_bindings': changed,
            'reference_digest': confirmed['template']['digest'],
            'case_digest': confirmed['case']['digest'], 'authorization': False}


def case_record(context, workflow):
    value = {'schema_version': 'steerarco.trusted_case/1', 'context': deepcopy(context),
             'template_id': workflow + '-v1'}
    return validate(value, 'TrustedCase')


def template_digest(workflow):
    return semantic_digest('template-obligations', TEMPLATES[workflow + '-v1'])
