"""PDDL is a bounded untrusted proposal source, not an authority source."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from steerarco.contracts import ContractError, semantic_digest
from steerarco.native_validator import validate_ir
from steerarco.pddl import PDDLLimits, import_pddl
from steerarco.semantics import FALSE, TRUE

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = '''(define (domain controlled-report)
 (:requirements :strips :typing :negative-preconditions)
 (:types document)
 (:predicates (ready ?document - document) (done ?document - document)
              (approved ?document - document) (observed ?document - document))
 (:action update
  :parameters (?document - document)
  :precondition (and (ready ?document) (not (done ?document)) (approved ?document))
  :effect (and (done ?document) (not (ready ?document)))))'''
PROBLEM = '''(define (problem weekly)
 (:domain controlled-report) (:objects report - document)
 (:init (ready report)) (:goal (done report)))'''


def fixture():
    load = lambda name: json.loads((ROOT / 'examples' / name).read_text())
    manifest = load('evidence_manifest.json')
    obj = manifest['object_universe'][1]
    obj['type'] = 'document'
    manifest['object_universe'] = [obj]
    domain = load('domain_concrete_send_fixture.json')
    domain.update(name='controlled-report', types=[{'name': 'document', 'parent': None, 'refinement_checker': None}])
    domain['predicates'] = [
        {'name': name, 'argument_types': ['document'], 'category': category,
         'trusted_writer_ids': [] if category == 'MODELED' else ['review_service'],
         'closed_world_eligible': False}
        for name, category in [('ready', 'MODELED'), ('done', 'MODELED'),
                               ('approved', 'AUTHORITY'), ('observed', 'OBSERVED')]]
    term = {'kind': 'var', 'name': 'document', 'type': 'document'}
    atom = lambda name: {'op': 'atom', 'name': name, 'args': [deepcopy(term)]}
    action = load('action_mail_send.json')
    action.update(parameter_types={'document': 'document'}, inputs=[], outputs=[],
                  precondition={'op': 'and', 'args': [atom('ready'), {'op': 'not', 'arg': atom('done')}, atom('approved')]},
                  modeled_effects=[{'op': 'add_fact', 'name': 'done', 'args': [term]},
                                   {'op': 'remove_fact', 'name': 'ready', 'args': [term]}],
                  effect_class='CONTROLLED_WRITE', trusted_live_writes=['observed'],
                  recovery_kind='CONTROLLED_RESTORE', retry_profile='LOCAL_ATOMIC')
    action['action'] = {'name': 'report.update', 'version': '1', 'digest': 'a' * 64}
    domain['actions'] = [deepcopy(action['action'])]
    kwargs = dict(approved_domain=domain, manifest=manifest, action_contracts={'update': action},
                  object_bindings={'report': obj['object_id']})
    key = (('document', obj['object_id']),)
    facts = {('ready', key): TRUE, ('done', key): FALSE, ('approved', key): TRUE}
    validation = dict(contract_digest='b' * 64, trusted_facts=facts,
                      quantities={action['quantities_function']: lambda node, act: {'write_ops': '1', 'attempt_calls': '1'}},
                      footprints={action['footprint_function']: lambda node, act: [{'tenant_id': manifest['tenant_id'], 'document_id': obj['object_id']}]})
    return kwargs, validation


def test_import_search_compile_and_independently_validate_anchored_plan():
    kwargs, validation = fixture()
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    calls = imported.search(trusted_facts=validation['trusted_facts'])
    assert calls == [('update', ['report'])]
    ir, report = imported.compile_plan(calls, **validation)
    assert report.valid and report.concrete
    assert report.quantities == {'write_ops': '1', 'attempt_calls': '1'}
    assert ir['nodes'][0]['bindings']['document']['object_id'] == kwargs['object_bindings']['report']
    assert ir['domain_digest'] == semantic_digest('domain', kwargs['approved_domain'])
    assert ir == imported.compile_plan(calls, **validation)[0]
    assert validate_ir(ir, kwargs['approved_domain'], kwargs['manifest'], kwargs['action_contracts'],
                       facts=validation['trusted_facts'], quantities=validation['quantities'],
                       footprints=validation['footprints']) == report


def test_initial_predictions_never_supply_current_evidence_or_authority():
    kwargs, validation = fixture()
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    authority_only = {key: value for key, value in validation['trusted_facts'].items() if key[0] == 'approved'}
    assert imported.search(trusted_facts=authority_only) == [('update', ['report'])]
    with pytest.raises(ContractError, match='PRECONDITION_NOT_TRUE'):
        imported.compile_plan([('update', ['report'])], **{**validation, 'trusted_facts': authority_only})
    with pytest.raises(ContractError, match='PDDL_NO_PLAN_WITHIN_LIMITS'):
        imported.search()
    for predicate in ['approved', 'observed']:
        malicious = PROBLEM.replace('(:init (ready report))', f'(:init (ready report) ({predicate} report))')
        with pytest.raises(ContractError, match='PDDL_INITIAL_TRUSTED_FACT_FORBIDDEN'):
            import_pddl(DOMAIN, malicious, **kwargs)
        malicious = DOMAIN.replace(':effect (and (done ?document)', f':effect (and ({predicate} ?document)')
        with pytest.raises(ContractError, match='PLANNER_AUTHORITY_FORBIDDEN'):
            import_pddl(malicious, PROBLEM, **kwargs)


def test_explanatory_compilation_before_review_is_explicitly_nonconcrete():
    kwargs, _ = fixture()
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    ir, report = imported.compile_plan([('update', ['report'])],
                                      contract_digest='b' * 64, concrete=False)
    assert report.valid and not report.concrete
    assert report.quantities == {}
    with pytest.raises(ContractError, match='PRECONDITION_NOT_TRUE'):
        imported.compile_plan([('update', ['report'])], contract_digest='b' * 64)
    with pytest.raises(ContractError, match='INVALID_VALIDATION_MODE'):
        imported.compile_plan([('update', ['report'])], contract_digest='b' * 64, concrete='false')


@pytest.mark.parametrize('domain,problem,error', [
    (DOMAIN.replace(':strips', ':adl'), PROBLEM, 'UNSUPPORTED_REQUIREMENT'),
    (DOMAIN.replace('(:types document)', '(:types document) (:functions (cost))'), PROBLEM, 'UNSUPPORTED_FEATURE'),
    (DOMAIN.replace('(ready ?document)', '(or (ready ?document) (done ?document))'), PROBLEM, 'UNSUPPORTED_FEATURE'),
    (DOMAIN.replace('(ready ?document)', '(forall (?d - document) (ready ?d))'), PROBLEM, 'UNSUPPORTED_FEATURE'),
    (DOMAIN.replace(':effect (and (done ?document)', ':effect (and (when (ready ?document) (done ?document))'), PROBLEM, 'UNSUPPORTED_FEATURE'),
    (DOMAIN.replace('(:predicates', '(:derived (ready ?document) (done ?document)) (:predicates'), PROBLEM, 'UNSUPPORTED_FEATURE'),
    (DOMAIN, PROBLEM.replace('(:goal', '(:metric minimize (total-cost)) (:goal'), 'UNSUPPORTED_FEATURE'),
    (DOMAIN, PROBLEM.replace('(:domain controlled-report)', '(:domain other)'), 'DOMAIN_MISMATCH'),
    (DOMAIN, PROBLEM.replace('(done report)', '(done invented)'), 'UNANCHORED_OBJECT'),
    (DOMAIN, PROBLEM.replace('(:objects report - document)', '(:objects report)'), 'EXPLICIT_TYPE_REQUIRED'),
    (DOMAIN.replace(':action update', ':action exfiltrate'), PROBLEM, 'UNREGISTERED_ACTION'),
    (DOMAIN.replace('(not (done ?document))', '(done ?document)'), PROBLEM, 'ACTION_MODEL_MISMATCH'),
    (DOMAIN, PROBLEM.replace('(ready report)', '(ready report) (not (ready report))'), 'DUPLICATE_INITIAL_FACT'),
    (DOMAIN + '(other)', PROBLEM, 'SYNTAX'),
    (DOMAIN, PROBLEM[:-1], 'SYNTAX'),
])
def test_unsupported_and_malicious_models_rejected(domain, problem, error):
    kwargs, _ = fixture()
    with pytest.raises(ContractError, match=error):
        import_pddl(domain, problem, **kwargs)


def test_anchored_objects_tenant_types_and_contract_are_not_replaceable():
    kwargs, _ = fixture()
    bad = deepcopy(kwargs)
    bad['object_bindings']['report'] = '00000000-0000-4000-8000-000000000001'
    with pytest.raises(ContractError, match='UNANCHORED_OBJECT'):
        import_pddl(DOMAIN, PROBLEM, **bad)
    bad = deepcopy(kwargs)
    bad['manifest']['object_universe'][0]['tenant_id'] = '00000000-0000-4000-8000-000000000001'
    with pytest.raises(ContractError, match='TENANT_MISMATCH'):
        import_pddl(DOMAIN, PROBLEM, **bad)
    bad = deepcopy(kwargs)
    bad['action_contracts']['update']['action']['digest'] = '0' * 64
    with pytest.raises(ContractError, match='UNREVIEWED_ACTION'):
        import_pddl(DOMAIN, PROBLEM, **bad)


@pytest.mark.parametrize('limits,error', [
    (PDDLLimits(max_bytes=100), 'SIZE_LIMIT'),
    (PDDLLimits(max_tokens=10), 'TOKEN_LIMIT'),
    (PDDLLimits(max_nesting=2), 'DEPTH_LIMIT'),
    (PDDLLimits(max_predicted_facts=1), 'PREDICTION_LIMIT'),
])
def test_parse_and_prediction_limits(limits, error):
    kwargs, _ = fixture()
    with pytest.raises(ContractError, match=error):
        import_pddl(DOMAIN, PROBLEM, **kwargs, limits=limits)


def test_grounding_state_and_segment_limits():
    kwargs, validation = fixture()
    obj = deepcopy(kwargs['manifest']['object_universe'][0])
    obj['object_id'] = '00000000-0000-4000-8000-000000000001'
    kwargs['manifest']['object_universe'].append(obj)
    kwargs['object_bindings']['second'] = obj['object_id']
    problem = PROBLEM.replace('report - document', 'report second - document')
    with pytest.raises(ContractError, match='OBJECT_LIMIT'):
        import_pddl(DOMAIN, problem, **kwargs, limits=PDDLLimits(max_objects=1))
    imported = import_pddl(DOMAIN, problem, **kwargs, limits=PDDLLimits(max_groundings=1))
    with pytest.raises(ContractError, match='GROUNDING_LIMIT'):
        imported.search(trusted_facts=validation['trusted_facts'])
    imported = import_pddl(DOMAIN, problem, **kwargs, limits=PDDLLimits(max_search_states=1, max_steps=1))
    with pytest.raises(ContractError, match='SEARCH_STATE_LIMIT'):
        imported.search(trusted_facts=validation['trusted_facts'])
    with pytest.raises(ContractError, match='PLAN_LIMIT'):
        imported.compile_plan([('update', ['report']), ('update', ['report'])], **validation)
    with pytest.raises(ContractError, match='INVALID_LIMIT'):
        PDDLLimits(max_objects=65)


def test_changed_bindings_and_unregistered_resolvers_fail_independent_validation():
    kwargs, validation = fixture()
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    with pytest.raises(ContractError, match='UNANCHORED_OBJECT'):
        imported.compile_plan([('update', ['foreign'])], **validation)
    with pytest.raises(ContractError, match='UNREGISTERED_RESOLVER'):
        imported.compile_plan([('update', ['report'])], **{**validation, 'quantities': {}})
    with pytest.raises(ContractError, match='ARGUMENT_COUNT'):
        imported.compile_plan([('update', [])], **validation)
    with pytest.raises(ContractError, match='PRECONDITION_NOT_TRUE'):
        imported.compile_plan([('update', ['report'])], **{**validation, 'trusted_facts': {}})


def test_comments_and_case_do_not_change_semantics():
    kwargs, validation = fixture()
    imported = import_pddl('; harmless comment\n' + DOMAIN.upper(), PROBLEM.upper(), **kwargs)
    assert imported.compile_plan([('update', ['report'])], **validation)[1].valid


@pytest.mark.parametrize('calls,error', [
    ([['update']], 'CALL_SHAPE'), ([None], 'CALL_SHAPE'),
    ([([], [])], 'UNREGISTERED_ACTION'), ([('update', None)], 'ARGUMENT_COUNT'),
    ([('update', [{}])], 'UNANCHORED_OBJECT'),
])
def test_malformed_calls_fail_closed(calls, error):
    kwargs, validation = fixture()
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    with pytest.raises(ContractError, match=error):
        imported.compile_plan(calls, **validation)


def test_search_expansion_memory_time_and_action_bounds(monkeypatch):
    kwargs, validation = fixture()
    expanded = DOMAIN.replace('(:action update', '''(:action nochange
        :parameters (?document - document)
        :precondition (and (ready ?document) (not (done ?document)) (approved ?document))
        :effect (and)) (:action update''')
    second = deepcopy(kwargs['action_contracts']['update'])
    second['action'] = {'name': 'report.nochange', 'version': '1', 'digest': 'c' * 64}
    second['modeled_effects'] = []
    kwargs['action_contracts']['nochange'] = second
    kwargs['approved_domain']['actions'].append(second['action'])
    with pytest.raises(ContractError, match='ACTION_LIMIT'):
        import_pddl(expanded, PROBLEM, **kwargs, limits=PDDLLimits(max_action_schemas=1))
    imported = import_pddl(expanded, PROBLEM, **kwargs, limits=PDDLLimits(max_expansions=1))
    with pytest.raises(ContractError, match='SEARCH_EXPANSION_LIMIT'):
        imported.search(trusted_facts=validation['trusted_facts'])
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs, limits=PDDLLimits(max_search_fact_cells=3))
    with pytest.raises(ContractError, match='SEARCH_MEMORY_LIMIT'):
        imported.search(trusted_facts=validation['trusted_facts'])
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    values = iter([0, 10])
    monkeypatch.setattr('steerarco.pddl.monotonic', lambda: next(values))
    with pytest.raises(ContractError, match='SEARCH_TIME_LIMIT'):
        imported.search(trusted_facts=validation['trusted_facts'])


def test_import_does_not_mutate_trusted_contracts_or_inputs():
    kwargs, validation = fixture()
    original = deepcopy(kwargs)
    imported = import_pddl(DOMAIN, PROBLEM, **kwargs)
    imported.compile_plan(imported.search(trusted_facts=validation['trusted_facts']), **validation)
    assert kwargs == original


def test_invoice_package_pddl_uses_same_import_and_independent_validator():
    from steerarco.domains import invoice

    manifest = json.loads((ROOT / 'examples' / 'evidence_manifest.json').read_text())
    anchors = {obj['type']: obj['object_id'] for obj in manifest['object_universe']}
    texts = invoice.pddl()
    action = invoice.actions()[0]
    imported = import_pddl(texts['domain'], texts['problem_template'],
                          approved_domain=invoice.domain(), manifest=manifest,
                          action_contracts={'mail.send': action},
                          object_bindings={'send': anchors['operation'],
                                           'message': anchors['message_manifest_ref']})
    trusted = {('exact_approval_valid', (('operation', anchors['operation']),)): TRUE}
    calls = imported.search(trusted_facts=trusted)
    assert calls == [('mail.send', ['send', 'message'])]
    ir, report = imported.compile_plan(calls, contract_digest='d' * 64, trusted_facts=trusted,
                        quantities={action['quantities_function']: lambda n, a: {'send_ops': '1', 'attempt_calls': '1'}},
                        footprints={action['footprint_function']: lambda n, a: [{'tenant_id': manifest['tenant_id'], 'destination': 'billing@example.test'}]})
    assert report.valid and report.concrete and report.quantities['send_ops'] == '1'
    assert ir['nodes'][0]['action'] == action['action']
    assert ir['nodes'][0]['bindings']['message']['object_id'] == anchors['message_manifest_ref']
