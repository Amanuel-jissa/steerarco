"""Bounded PDDL proposals compiled against approved execution contracts.

PDDL supplies a model, never implementations, observations or authority. The
caller must obtain the domain, action contracts and anchored object universe
from trusted services. Concrete compilation always invokes the existing,
independent validator with caller-supplied verified facts, not PDDL :init.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from itertools import product
import re
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

from .contracts import ContractError, canonical, semantic_digest, validate_record
from .native_validator import validate_ir
from .semantics import FALSE, TRUE, Model, State, TypeChecker


@dataclass(frozen=True)
class PDDLLimits:
    max_bytes: int = 131072
    max_tokens: int = 8192
    max_nesting: int = 32
    max_objects: int = 64
    max_action_schemas: int = 64
    max_groundings: int = 2000
    max_predicted_facts: int = 4096
    max_expansions: int = 10000
    max_steps: int = 32
    max_time_ms: int = 2000
    max_search_states: int = 2000
    max_search_fact_cells: int = 65536

    def __post_init__(self):
        # Limits can be lowered by callers, never expanded beyond this profile.
        for name, definition in self.__dataclass_fields__.items():
            value = getattr(self, name)
            if type(value) is not int or not 0 < value <= definition.default:
                raise ContractError('PDDL_INVALID_LIMIT', name)


_NAME = re.compile(r'[a-z][a-z0-9_.-]*\Z')
_TOKEN = re.compile(r'[?:]?[a-z][a-z0-9_.-]*\Z|-\Z')
_UNSUPPORTED = {'or', 'forall', 'exists', 'when', 'imply', '=', 'increase',
                'decrease', 'assign', 'scale-up', 'scale-down', 'oneof'}


def _name(value, *, variable=False):
    if not isinstance(value, str):
        raise ContractError('PDDL_SYNTAX')
    name = value[1:] if variable and value.startswith('?') else value
    if variable and not value.startswith('?') or len(name) > 128 or not _NAME.fullmatch(name):
        raise ContractError('PDDL_NAME', str(value))
    return name


def _parse(text, limits):
    if not isinstance(text, str) or len(text) > limits.max_bytes:
        raise ContractError('PDDL_SIZE_LIMIT')
    if not text.isascii():
        raise ContractError('PDDL_NON_ASCII')
    tokens = re.findall(r'\(|\)|[^\s()]+', re.sub(r';[^\r\n]*', '', text).lower())
    if len(tokens) > limits.max_tokens:
        raise ContractError('PDDL_TOKEN_LIMIT')
    stack, root = [], None
    for token in tokens:
        if token == '(':
            if len(stack) >= limits.max_nesting:
                raise ContractError('PDDL_DEPTH_LIMIT')
            node = []
            if stack:
                stack[-1].append(node)
            elif root is not None:
                raise ContractError('PDDL_SYNTAX', 'multiple roots')
            else:
                root = node
            stack.append(node)
        elif token == ')':
            if not stack:
                raise ContractError('PDDL_SYNTAX', 'unbalanced parentheses')
            stack.pop()
        else:
            if not stack or not _TOKEN.fullmatch(token):
                raise ContractError('PDDL_UNSUPPORTED_TOKEN', token[:80])
            stack[-1].append(token)
    if stack or root is None:
        raise ContractError('PDDL_SYNTAX', 'unbalanced parentheses')
    return root


def _sections(root, kind, allowed):
    if (len(root) < 2 or root[0] != 'define' or not isinstance(root[1], list)
            or len(root[1]) != 2 or root[1][0] != kind):
        raise ContractError('PDDL_SYNTAX', kind)
    name = _name(root[1][1])
    sections, actions = {}, []
    for section in root[2:]:
        if not isinstance(section, list) or not section or not isinstance(section[0], str):
            raise ContractError('PDDL_SYNTAX')
        key = section[0]
        if key not in allowed:
            raise ContractError('PDDL_UNSUPPORTED_FEATURE', key)
        if key == ':action':
            actions.append(section)
        elif key in sections:
            raise ContractError('PDDL_DUPLICATE_SECTION', key)
        else:
            sections[key] = section[1:]
    return name, sections, actions


def _typed(values, *, variables=False, require_type=True):
    if not isinstance(values, list):
        raise ContractError('PDDL_SYNTAX', 'typed list')
    result, pending, index = {}, [], 0
    while index < len(values):
        value = values[index]
        if value == '-':
            if not pending or index + 1 >= len(values):
                raise ContractError('PDDL_SYNTAX', 'type marker')
            typ = _name(values[index + 1])
            for name in pending:
                result[name] = typ
            pending.clear()
            index += 2
            continue
        name = _name(value, variable=variables)
        if name in result or name in pending:
            raise ContractError('PDDL_DUPLICATE_DECLARATION', name)
        pending.append(name)
        index += 1
    if pending and require_type:
        raise ContractError('PDDL_EXPLICIT_TYPE_REQUIRED')
    result.update({name: None for name in pending})
    return result


def _literal(node, model, parameters, objects, *, predicates):
    negative = isinstance(node, list) and len(node) == 2 and node[0] == 'not'
    atom = node[1] if negative else node
    if not isinstance(atom, list) or not atom or not isinstance(atom[0], str):
        raise ContractError('PDDL_SYNTAX', 'atom')
    name = atom[0]
    if name in _UNSUPPORTED or name in ('and', 'not'):
        raise ContractError('PDDL_UNSUPPORTED_FEATURE', name)
    if name not in predicates:
        raise ContractError('PDDL_UNDECLARED_PREDICATE', name)
    args = []
    for value in atom[1:]:
        if not isinstance(value, str):
            raise ContractError('PDDL_UNSUPPORTED_FEATURE', 'function term')
        if value.startswith('?'):
            var = _name(value, variable=True)
            if var not in parameters:
                raise ContractError('PDDL_UNBOUND_VARIABLE', var)
            args.append({'kind': 'var', 'name': var, 'type': parameters[var]})
        else:
            if value not in objects:
                raise ContractError('PDDL_UNANCHORED_OBJECT', value)
            obj = model.objects[objects[value]]
            args.append({'kind': 'object', 'type': obj['type'], 'id': obj['object_id']})
    formula = {'op': 'atom', 'name': name, 'args': args}
    TypeChecker(model).formula(formula, parameters)
    return negative, formula


def _literals(node, model, parameters, objects, *, predicates):
    if not isinstance(node, list) or not node:
        raise ContractError('PDDL_SYNTAX', 'formula')
    children = node[1:] if node[0] == 'and' else [node]
    # Nested conjunctions and negations are deliberately outside this subset.
    return [_literal(child, model, parameters, objects, predicates=predicates)
            for child in children]


def _formula(literals):
    children = [{'op': 'not', 'arg': atom} if negative else atom
                for negative, atom in literals]
    return children[0] if len(children) == 1 else {'op': 'and', 'args': children}


def _formula_signature(formula):
    if formula['op'] == 'and':
        return sorted(part for child in formula['args'] for part in _formula_signature(child))
    return [canonical(formula)]


class ImportedProblem:
    """An untrusted plan source; successful validation is not an execution ticket."""

    def __init__(self, *, name, domain, manifest, actions, parameters, objects,
                 goal, predicted_initial_state, limits):
        self.name = name
        self.domain = deepcopy(domain)
        self.manifest = deepcopy(manifest)
        self.actions = deepcopy(actions)
        self.parameters = deepcopy(parameters)
        self.objects = deepcopy(objects)
        self.goal = deepcopy(goal)
        self.predicted_initial_state = deepcopy(predicted_initial_state)
        self.limits = limits

    def _call(self, name, arguments):
        if not isinstance(name, str) or name not in self.actions:
            raise ContractError('PDDL_UNREGISTERED_ACTION', str(name))
        if not isinstance(arguments, (list, tuple)) or len(arguments) != len(self.parameters[name]):
            raise ContractError('PDDL_ARGUMENT_COUNT')
        model = Model(self.domain, self.manifest)
        bindings, env = {}, {}
        for (parameter, typ), symbol in zip(self.parameters[name].items(), arguments):
            if not isinstance(symbol, str) or symbol not in self.objects:
                raise ContractError('PDDL_UNANCHORED_OBJECT', str(symbol))
            obj = model.objects[self.objects[symbol]]
            if not model.subtype(obj['type'], typ):
                raise ContractError('PDDL_ARGUMENT_TYPE')
            bindings[parameter] = {'kind': 'object', 'type': obj['type'], 'object_id': obj['object_id']}
            env[parameter] = (obj['type'], obj['object_id'])
        return bindings, env

    def compile_plan(self, calls, *, contract_digest, quantities=None, footprints=None,
                     trusted_facts=None, contract=None, plan_id=None, revision='1', concrete=True):
        """Compile a concrete segment and independently validate current evidence.

        ``trusted_facts`` must come from verified_evidence_state or an equivalent
        trusted server observer. It is never populated from problem initial facts.
        The execution gateway must recheck authority and bind actual payloads.
        ``concrete=False`` only type-checks an explanatory proposal before review;
        its report explicitly has concrete=False and is not dispatchable.
        """
        if not isinstance(calls, (tuple, list)) or len(calls) > self.limits.max_steps:
            raise ContractError('PDDL_PLAN_LIMIT')
        if type(concrete) is not bool:
            raise ContractError('PDDL_INVALID_VALIDATION_MODE')
        calls = deepcopy(calls)
        for call in calls:
            if not isinstance(call, (tuple, list)) or len(call) != 2:
                raise ContractError('PDDL_CALL_SHAPE')
            self._call(*call)
        identity = semantic_digest('pddl-proposal', {
            'domain': semantic_digest('domain', self.domain),
            'manifest': semantic_digest('evidence-manifest', self.manifest),
            'contract': contract_digest, 'calls': [[n, list(a)] for n, a in calls],
            'revision': revision,
        })
        plan_id = plan_id or str(uuid5(NAMESPACE_URL, identity))
        nodes, edges = [], []
        for index, call in enumerate(calls):
            if not isinstance(call, (tuple, list)) or len(call) != 2:
                raise ContractError('PDDL_CALL_SHAPE')
            name, arguments = call
            bindings, _ = self._call(name, arguments)
            action = self.actions[name]
            node_id = str(uuid5(NAMESPACE_URL, f'{plan_id}/{index}'))
            effectful = action['effect_class'] in ('SENSITIVE_READ', 'CONTROLLED_WRITE', 'IRREVERSIBLE_SEND', 'RECOVERY')
            node = {'node_id': node_id, 'call_path': ['pddl', name, f'step-{index}'],
                    'action': deepcopy(action['action']),
                    'effect_slot': f'pddl-{index}' if effectful else None,
                    'inputs': deepcopy(action['inputs']), 'outputs': deepcopy(action['outputs']),
                    'bindings': bindings, 'guard': {'op': 'and', 'args': []},
                    'barrier': action['barrier'], 'conditional': False}
            if nodes:
                edges.append({'from_node': nodes[-1]['node_id'], 'to_node': node_id,
                              'from_port': None, 'to_port': None,
                              'kind': 'CONTROL', 'condition': 'SUCCEEDED'})
            nodes.append(node)
        ir = {'schema_version': 'steerarco.ir/1',
              'tenant_id': self.manifest['tenant_id'], 'root_id': self.manifest['root_id'],
              'plan_id': plan_id, 'revision': revision,
              'contract_revision': self.manifest['contract_revision'],
              'contract_digest': contract_digest, 'policy_epoch': self.manifest['policy_epoch'],
              'domain_digest': semantic_digest('domain', self.domain),
              'evidence_digest': semantic_digest('evidence-manifest', self.manifest),
              'compiler_version': 'steerarco-pddl/1', 'nodes': nodes, 'edges': edges,
              'segment_goal': deepcopy(self.goal),
              'limits': {'max_objects': str(self.limits.max_objects),
                         'max_actions': str(self.limits.max_groundings),
                         'max_expansions': str(self.limits.max_expansions),
                         'max_depth': str(self.limits.max_steps),
                         'max_time_ms': str(self.limits.max_time_ms),
                         'max_memory_bytes': '67108864'}}
        report = validate_ir(ir, self.domain, self.manifest, self.actions,
                             facts=deepcopy(trusted_facts or {}), contract=contract,
                             quantities=quantities, footprints=footprints, concrete=concrete)
        return ir, report

    def search(self, *, trusted_facts=None):
        """Bounded BFS returns candidate calls only, never authority or evidence.

        PDDL closed-world semantics apply only to modeled prediction facts;
        authority/observed facts remain unknown unless supplied by the host.
        """
        model = Model(self.domain, self.manifest)
        started = monotonic()
        def check_time():
            if (monotonic() - started) * 1000 >= self.limits.max_time_ms:
                raise ContractError('PDDL_SEARCH_TIME_LIMIT')
        initial = deepcopy(self.predicted_initial_state)
        initial.facts.update(deepcopy(trusted_facts or {}))
        state_cells = len(initial.facts)
        if state_cells > self.limits.max_search_fact_cells:
            raise ContractError('PDDL_SEARCH_MEMORY_LIMIT')
        grounded = []
        for name, parameters in self.parameters.items():
            ranges = [[symbol for symbol, oid in self.objects.items()
                       if model.subtype(model.objects[oid]['type'], typ)]
                      for typ in parameters.values()]
            count = 1
            for values in ranges:
                count *= len(values)
            if count + len(grounded) > self.limits.max_groundings:
                raise ContractError('PDDL_GROUNDING_LIMIT')
            for args in product(*ranges):
                check_time()
                _, env = self._call(name, args)
                grounded.append((name, args, env))
        def key(state):
            return frozenset(state.facts.items())
        queue, seen, expansions = deque([(initial, [])]), {key(initial)}, 0
        while queue:
            check_time()
            state, path = queue.popleft()
            if any(model.evaluate(condition, state) != TRUE for condition in self.domain['hard_constraints']):
                continue
            if model.evaluate(self.goal, state) == TRUE:
                return path
            if len(path) >= self.limits.max_steps:
                continue
            for name, args, env in grounded:
                check_time()
                expansions += 1
                if expansions > self.limits.max_expansions:
                    raise ContractError('PDDL_SEARCH_EXPANSION_LIMIT')
                action = self.actions[name]
                if model.evaluate(action['precondition'], state, env) != TRUE:
                    continue
                successor = model.predict_success(action['modeled_effects'], state, env)
                state_key = key(successor)
                if state_key in seen:
                    continue
                if len(seen) >= self.limits.max_search_states:
                    raise ContractError('PDDL_SEARCH_STATE_LIMIT')
                state_cells += len(successor.facts)
                if state_cells > self.limits.max_search_fact_cells:
                    raise ContractError('PDDL_SEARCH_MEMORY_LIMIT')
                seen.add(state_key)
                queue.append((successor, path + [(name, list(args))]))
        raise ContractError('PDDL_NO_PLAN_WITHIN_LIMITS')


def import_pddl(domain_text, problem_text, *, approved_domain, manifest,
                action_contracts, object_bindings, limits=None):
    """Import the documented typed STRIPS subset against trusted package inputs.

    PDDL action names map to approved ActionManifest records. Every declared
    object's symbol maps to an existing manifest UUID; declarations cannot create
    resources or change tenant, version, label, approval or implementation refs.
    """
    limits = limits or PDDLLimits()
    model = Model(approved_domain, manifest)
    if len(model.objects) > limits.max_objects:
        raise ContractError('PDDL_OBJECT_LIMIT')
    dname, sections, action_sections = _sections(_parse(domain_text, limits), 'domain',
        {':requirements', ':types', ':predicates', ':action'})
    if dname != approved_domain['name'].lower():
        raise ContractError('PDDL_DOMAIN_MISMATCH')
    requirements = sections.get(':requirements', [])
    if not all(isinstance(value, str) for value in requirements):
        raise ContractError('PDDL_SYNTAX', 'requirements')
    if set(requirements) - {':strips', ':typing', ':negative-preconditions'}:
        raise ContractError('PDDL_UNSUPPORTED_REQUIREMENT')
    if len(requirements) != len(set(requirements)):
        raise ContractError('PDDL_DUPLICATE_DECLARATION')
    declared_types = _typed(sections.get(':types', []), require_type=False)
    for name, parent in declared_types.items():
        expected = model.types.get(name)
        if (expected is None or expected['parent'] != parent
                or parent is not None and parent not in declared_types):
            raise ContractError('PDDL_TYPE_CONTRACT_MISMATCH', name)
    predicates = set()
    for declaration in sections.get(':predicates', []):
        if not isinstance(declaration, list) or not declaration:
            raise ContractError('PDDL_SYNTAX', 'predicate declaration')
        name = _name(declaration[0])
        parameters = _typed(declaration[1:], variables=True)
        if name in predicates:
            raise ContractError('PDDL_DUPLICATE_DECLARATION', name)
        if set(parameters.values()) - set(declared_types):
            raise ContractError('PDDL_UNDECLARED_TYPE')
        if name not in model.predicates or model.predicates[name]['argument_types'] != list(parameters.values()):
            raise ContractError('PDDL_PREDICATE_CONTRACT_MISMATCH', name)
        predicates.add(name)
    pname, problem, _ = _sections(_parse(problem_text, limits), 'problem',
        {':domain', ':objects', ':init', ':goal'})
    if problem.get(':domain') != [dname]:
        raise ContractError('PDDL_DOMAIN_MISMATCH')
    objects = _typed(problem.get(':objects', []))
    if len(objects) > limits.max_objects:
        raise ContractError('PDDL_OBJECT_LIMIT')
    if set(objects) != set(object_bindings):
        raise ContractError('PDDL_OBJECT_BINDING_MISMATCH')
    if len(set(object_bindings.values())) != len(object_bindings):
        raise ContractError('PDDL_OBJECT_ALIAS_FORBIDDEN')
    for symbol, typ in objects.items():
        obj = model.objects.get(object_bindings[symbol])
        if typ not in declared_types or obj is None or obj['type'] != typ:
            raise ContractError('PDDL_UNANCHORED_OBJECT', symbol)
    if len(action_sections) > limits.max_action_schemas:
        raise ContractError('PDDL_ACTION_LIMIT')
    actions, action_parameters = {}, {}
    for section in action_sections:
        if len(section) < 2:
            raise ContractError('PDDL_SYNTAX', 'action')
        name = _name(section[1])
        if name in actions:
            raise ContractError('PDDL_DUPLICATE_DECLARATION', name)
        if name not in action_contracts:
            raise ContractError('PDDL_UNREGISTERED_ACTION', name)
        fields = {}
        if len(section[2:]) % 2:
            raise ContractError('PDDL_SYNTAX', 'action fields')
        for index in range(2, len(section), 2):
            key = section[index]
            if not isinstance(key, str) or key not in {':parameters', ':precondition', ':effect'}:
                raise ContractError('PDDL_UNSUPPORTED_FEATURE', str(key))
            if key in fields:
                raise ContractError('PDDL_DUPLICATE_SECTION', key)
            fields[key] = section[index + 1]
        if set(fields) != {':parameters', ':precondition', ':effect'}:
            raise ContractError('PDDL_MISSING_ACTION_FIELD')
        parameters = _typed(fields[':parameters'], variables=True)
        if set(parameters.values()) - set(declared_types):
            raise ContractError('PDDL_UNDECLARED_TYPE')
        action = validate_record(action_contracts[name], 'ActionManifest')
        if action['action'] not in approved_domain['actions']:
            raise ContractError('PDDL_UNREVIEWED_ACTION')
        expected_parameters = dict(action['parameter_types'])
        for port in action['inputs']:
            if port['name'] in expected_parameters and expected_parameters[port['name']] != port['type']:
                raise ContractError('PDDL_PARAMETER_CONTRACT_MISMATCH')
            expected_parameters[port['name']] = port['type']
        if parameters != expected_parameters:
            raise ContractError('PDDL_PARAMETER_CONTRACT_MISMATCH')
        precondition = _formula(_literals(fields[':precondition'], model, parameters, {}, predicates=predicates))
        effects = []
        for negative, atom in _literals(fields[':effect'], model, parameters, {}, predicates=predicates):
            if model.predicates[atom['name']]['category'] != 'MODELED':
                raise ContractError('PLANNER_AUTHORITY_FORBIDDEN')
            effects.append({'op': 'remove_fact' if negative else 'add_fact',
                            'name': atom['name'], 'args': atom['args']})
        if (_formula_signature(precondition) != _formula_signature(action['precondition'])
                or sorted(map(canonical, effects)) != sorted(map(canonical, action['modeled_effects']))):
            raise ContractError('PDDL_ACTION_MODEL_MISMATCH')
        TypeChecker(model).effects(effects, parameters)
        actions[name], action_parameters[name] = action, parameters
    goal_form = problem.get(':goal', [])
    if len(goal_form) != 1:
        raise ContractError('PDDL_SYNTAX', 'goal')
    goal = _formula(_literals(goal_form[0], model, {}, object_bindings, predicates=predicates))
    predicted = State()
    # Bounded closed-world prediction for MODELED facts only. This state is never
    # passed to concrete validation or inserted into an observation store.
    fact_count = 0
    for name in predicates:
        declaration = model.predicates[name]
        if declaration['category'] != 'MODELED':
            continue
        ranges = [[(model.objects[oid]['type'], oid) for oid in object_bindings.values()
                   if model.subtype(model.objects[oid]['type'], typ)]
                  for typ in declaration['argument_types']]
        count = 1
        for values in ranges:
            count *= len(values)
        fact_count += count
        if fact_count > limits.max_predicted_facts:
            raise ContractError('PDDL_PREDICTION_LIMIT')
        predicted.facts.update({(name, tuple(args)): FALSE for args in product(*ranges)})
    initialized = set()
    for node in problem.get(':init', []):
        negative, atom = _literal(node, model, {}, object_bindings, predicates=predicates)
        if model.predicates[atom['name']]['category'] != 'MODELED':
            raise ContractError('PDDL_INITIAL_TRUSTED_FACT_FORBIDDEN')
        key = model.fact_key(atom['name'], atom['args'], predicted)
        if key in initialized:
            raise ContractError('PDDL_DUPLICATE_INITIAL_FACT')
        initialized.add(key)
        predicted.facts[key] = FALSE if negative else TRUE
    return ImportedProblem(name=pname, domain=approved_domain, manifest=manifest,
                           actions=actions, parameters=action_parameters,
                           objects=object_bindings, goal=goal,
                           predicted_initial_state=predicted, limits=limits)
