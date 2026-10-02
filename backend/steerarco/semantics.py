"""Bounded pure typed interpreter for the frozen native domain.

This module never imports a provider, reads a clock, obtains authority or writes
live observations. Facts in predictions are distinct from trusted evidence.
"""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import product
from typing import Any, Callable
from .contracts import ContractError, checked_add, int64, uint63, validate_record

TRUE, FALSE, UNKNOWN, CONFLICT = 'TRUE', 'FALSE', 'UNKNOWN', 'CONFLICT'
SCALARS = {'uint63','int64','string','boolean'}

def collapse(value):
    return UNKNOWN if value == CONFLICT else value

def truth_not(value):
    return {TRUE:FALSE,FALSE:TRUE,UNKNOWN:UNKNOWN,CONFLICT:UNKNOWN}[value]

def truth_and(values):
    values = [collapse(v) for v in values]
    return FALSE if FALSE in values else UNKNOWN if UNKNOWN in values else TRUE

def truth_or(values):
    values = [collapse(v) for v in values]
    return TRUE if TRUE in values else UNKNOWN if UNKNOWN in values else FALSE

@dataclass
class Limits:
    max_depth: int = 32
    max_nodes: int = 2048
    max_instantiations: int = 4096
    nodes: int = 0
    instantiations: int = 0
    def visit(self, depth):
        self.nodes += 1
        if depth > self.max_depth or self.nodes > self.max_nodes:
            raise ContractError('AST_LIMIT')
    def instantiate(self):
        self.instantiations += 1
        if self.instantiations > self.max_instantiations:
            raise ContractError('QUANTIFIER_LIMIT')

@dataclass
class State:
    facts: dict = field(default_factory=dict)
    fluents: dict = field(default_factory=dict)
    # Exact tuple keys only, populated by a trusted completeness verifier.
    complete_keys: frozenset = frozenset()

class Model:
    def __init__(self, domain, manifest, *, refinement_checkers=None):
        validate_record(domain, 'DomainManifest')
        validate_record(manifest, 'EvidenceManifest')
        self.domain, self.manifest = deepcopy(domain), deepcopy(manifest)
        self.types = self._unique(domain['types'],'name')
        self.predicates = self._unique(domain['predicates'],'name')
        self.fluents = self._unique(domain['fluents'],'name')
        self.objects = self._unique(manifest['object_universe'],'object_id')
        self.refinements = refinement_checkers or {}
        for name, declaration in self.types.items():
            seen = {name}; parent = declaration['parent']
            while parent:
                if parent in seen: raise ContractError('TYPE_CYCLE')
                if parent not in self.types: raise ContractError('UNDECLARED_TYPE')
                seen.add(parent); parent = self.types[parent]['parent']
            checker = declaration['refinement_checker']
            if checker is not None and checker not in self.refinements:
                raise ContractError('UNREGISTERED_REFINEMENT')
        for declaration in list(self.predicates.values()) + list(self.fluents.values()):
            if any(t not in self.types and t not in SCALARS for t in declaration['argument_types']):
                raise ContractError('UNDECLARED_TYPE')
        for name, declaration in self.fluents.items():
            lo, hi = int64(declaration['minimum']), int64(declaration['maximum'])
            if lo > hi or (declaration['type'] == 'uint63' and lo < 0):
                raise ContractError('FLUENT_RANGE')
        for obj in self.objects.values():
            if obj['type'] not in self.types: raise ContractError('UNDECLARED_TYPE')
            if obj['tenant_id'] != manifest['tenant_id'] or obj['label']['tenant_id'] != manifest['tenant_id']:
                raise ContractError('TENANT_MISMATCH')
            if obj['client_id'] and obj['client_id'] not in obj['label']['client_ids']:
                raise ContractError('CLIENT_MISMATCH')
            name = obj['type']
            while name:
                declaration = self.types[name]; checker = declaration['refinement_checker']
                if checker and not self.refinements[checker](deepcopy(obj)):
                    raise ContractError('REFINEMENT_FAILED')
                name = declaration['parent']

    @staticmethod
    def _unique(items,key):
        result = {i[key]:i for i in items}
        if len(result) != len(items): raise ContractError('DUPLICATE_DECLARATION')
        return result

    def subtype(self, child, parent):
        if child == parent: return True
        while child in self.types:
            child = self.types[child]['parent']
            if child == parent: return True
        return False

    def term(self, term, state, env=None, limits=None, depth=0):
        env, limits = env or {}, limits or Limits()
        limits.visit(depth)
        kind = term['kind']
        if kind == 'object':
            obj = self.objects.get(term['id'])
            if obj is None: raise ContractError('UNANCHORED_OBJECT')
            if not self.subtype(obj['type'],term['type']): raise ContractError('NOMINAL_TYPE_MISMATCH')
            return (obj['type'],obj['object_id'])
        if kind == 'var':
            if term['name'] not in env: raise ContractError('UNBOUND_VARIABLE')
            value = env[term['name']]
            if not self.subtype(value[0],term['type']): raise ContractError('NOMINAL_TYPE_MISMATCH')
            return value
        if kind == 'scalar':
            typ, value = term['type'], term['value']
            if typ == 'uint63': value = uint63(value)
            elif typ == 'int64': value = int64(value)
            elif typ == 'boolean' and type(value) is not bool: raise ContractError('SCALAR_TYPE_MISMATCH')
            elif typ == 'string' and not isinstance(value,str): raise ContractError('SCALAR_TYPE_MISMATCH')
            return (typ,value)
        if kind == 'fluent':
            declaration = self.fluents.get(term['name'])
            if declaration is None: raise ContractError('UNDECLARED_FLUENT')
            args = tuple(self.term(t,state,env,limits,depth+1) for t in term['args'])
            self._arguments(declaration,args)
            key = (term['name'],args)
            if key not in state.fluents: raise ContractError('UNKNOWN_FLUENT')
            value = state.fluents[key]
            if type(value) is not int or not int64(declaration['minimum']) <= value <= int64(declaration['maximum']):
                raise ContractError('FLUENT_RANGE')
            return (declaration['type'],value)
        raise ContractError('UNSUPPORTED_TERM')

    def _arguments(self, declaration, args):
        types = declaration['argument_types']
        if len(types) != len(args) or any(not self.subtype(arg[0],typ) for arg,typ in zip(args,types)):
            raise ContractError('ARGUMENT_TYPE_MISMATCH')

    def fact_key(self, name,args,state,env=None,limits=None,depth=0):
        declaration = self.predicates.get(name)
        if declaration is None: raise ContractError('UNDECLARED_PREDICATE')
        values = tuple(self.term(t,state,env,limits,depth+1) for t in args)
        self._arguments(declaration,values)
        return (name,values)

    def evaluate(self, formula, state, env=None, limits=None, depth=0):
        env, limits = env or {}, limits or Limits()
        limits.visit(depth); op = formula['op']
        if op == 'atom':
            key = self.fact_key(formula['name'],formula['args'],state,env,limits,depth)
            value = state.facts.get(key)
            if value is None:
                return FALSE if key in state.complete_keys and self.predicates[key[0]]['closed_world_eligible'] else UNKNOWN
            if value not in (TRUE,FALSE,UNKNOWN,CONFLICT): raise ContractError('INVALID_TRUTH')
            return collapse(value)
        if op in ('and','or'):
            values = [self.evaluate(f,state,env,limits,depth+1) for f in formula['args']]
            return truth_and(values) if op == 'and' else truth_or(values)
        if op == 'not': return truth_not(self.evaluate(formula['arg'],state,env,limits,depth+1))
        if op in ('forall','exists'):
            if formula['type'] not in self.types: raise ContractError('UNDECLARED_TYPE')
            values = []
            for obj in sorted(self.objects.values(),key=lambda v:v['object_id']):
                if self.subtype(obj['type'],formula['type']):
                    limits.instantiate()
                    values.append(self.evaluate(formula['body'],state,{**env,formula['variable']:(obj['type'],obj['object_id'])},limits,depth+1))
            return truth_and(values) if op == 'forall' else truth_or(values)
        if op == 'member':
            item = self.term(formula['item'],state,env,limits,depth+1)
            values = [self.term(v,state,env,limits,depth+1) for v in formula['set']]
            if any(not (self.subtype(item[0],v[0]) or self.subtype(v[0],item[0])) for v in values): raise ContractError('NOMINAL_TYPE_MISMATCH')
            return TRUE if item in values else FALSE
        if op in ('equal','lt','le','gt','ge'):
            left = self.term(formula['left'],state,env,limits,depth+1)
            right = self.term(formula['right'],state,env,limits,depth+1)
            if op == 'equal':
                if not (self.subtype(left[0],right[0]) or self.subtype(right[0],left[0])): raise ContractError('NOMINAL_TYPE_MISMATCH')
                result = left[1] == right[1]
            else:
                if left[0] not in ('uint63','int64') or right[0] not in ('uint63','int64'): raise ContractError('NONINTEGER_COMPARISON')
                result = {'lt':lambda a,b:a<b,'le':lambda a,b:a<=b,'gt':lambda a,b:a>b,'ge':lambda a,b:a>=b}[op](left[1],right[1])
            return TRUE if result else FALSE
        raise ContractError('UNSUPPORTED_FORMULA')

    def predict_success(self, effects, state, env=None):
        """All guards/RHS read pre-state; a rejected Diff leaves input untouched."""
        TypeChecker(self).effects(effects,{k:v[0] for k,v in (env or {}).items()})
        adds,dels,assigns,increments = set(),set(),{},{}
        limits = Limits()
        def collect(effect,depth=0):
            limits.visit(depth); op = effect['op']
            if op == 'when':
                guard = self.evaluate(effect['guard'],state,env,limits,depth+1)
                if guard == UNKNOWN: raise ContractError('UNKNOWN_CONDITIONAL_EFFECT')
                if guard == TRUE:
                    for nested in effect['effects']: collect(nested,depth+1)
            elif op in ('add_fact','remove_fact'):
                key = self.fact_key(effect['name'],effect['args'],state,env,limits,depth)
                if self.predicates[key[0]]['category'] != 'MODELED': raise ContractError('PLANNER_AUTHORITY_FORBIDDEN')
                (adds if op == 'add_fact' else dels).add(key)
            elif op in ('assign','increment'):
                declaration = self.fluents.get(effect['fluent'])
                if declaration is None or declaration['argument_types']: raise ContractError('UNSUPPORTED_FLUENT_EFFECT')
                typ,value = self.term(effect['value'],state,env,limits,depth+1)
                if typ not in ('int64','uint63'): raise ContractError('NONINTEGER_EFFECT')
                key = (effect['fluent'],())
                if op == 'assign':
                    if key in assigns: raise ContractError('CONFLICTING_EFFECTS')
                    assigns[key] = value
                else: increments.setdefault(key,[]).append(value)
            else: raise ContractError('UNSUPPORTED_EFFECT')
        for effect in effects: collect(effect)
        if adds & dels or set(assigns) & set(increments): raise ContractError('CONFLICTING_EFFECTS')
        updates = dict(assigns)
        for key, deltas in increments.items():
            if len(deltas)>1 and not self.fluents[key[0]]['commutative_increments']: raise ContractError('NONCOMMUTATIVE_INCREMENT')
            if key not in state.fluents: raise ContractError('UNKNOWN_FLUENT')
            delta = 0
            for part in deltas: delta = checked_add(delta,part,signed=True)
            updates[key] = checked_add(state.fluents[key],delta,signed=True)
        for key,value in updates.items():
            decl = self.fluents[key[0]]
            if not int64(decl['minimum']) <= value <= int64(decl['maximum']): raise ContractError('FLUENT_RANGE')
        result = deepcopy(state)
        result.facts.update({key:TRUE for key in adds}); result.facts.update({key:FALSE for key in dels})
        result.fluents.update(updates)
        return result

    def ground(self, parameter_types, *, maximum=2000):
        ranges = []
        for typ in parameter_types.values():
            if typ not in self.types: raise ContractError('UNBOUNDED_GROUND_TYPE')
            ranges.append([(o['type'],o['object_id']) for o in self.objects.values() if self.subtype(o['type'],typ)])
        size = 1
        for values in ranges:
            size *= len(values)
            if size > maximum: raise ContractError('GROUNDING_LIMIT')
        return [dict(zip(parameter_types,values)) for values in product(*ranges)]


def evaluate(formula, model: Model, state: State, env=None):
    validate_record(formula,'Formula')
    TypeChecker(model).formula(formula,{k:v[0] for k,v in (env or {}).items()})
    return model.evaluate(formula,state,env)


def available(action, model, state, env=None):
    return evaluate(action['precondition'],model,state,env) == TRUE


def predict_success(action, model, state, env=None):
    if not available(action,model,state,env): raise ContractError('PRECONDITION_NOT_TRUE')
    return model.predict_success(action['modeled_effects'],state,env)


def verified_evidence_state(model: Model, records, *, now: str, verifiers: dict[str,Callable], dependency_versions: dict[str,str] | None = None):
    """Verifier callbacks come from trusted registry, never from wire data."""
    by_id = Model._unique(records,'evidence_id'); facts = {}; valid = set(); visiting = set()
    if set(by_id) != set(model.manifest['evidence_ids']): raise ContractError('EVIDENCE_UNIVERSE_MISMATCH')
    def verify(eid):
        if eid in valid: return
        if eid in visiting: raise ContractError('EVIDENCE_DEPENDENCY_CYCLE')
        visiting.add(eid); record = by_id.get(eid)
        if record is None: raise ContractError('MISSING_EVIDENCE_DEPENDENCY')
        validate_record(record,'Evidence')
        if record['tenant_id'] != model.manifest['tenant_id']: raise ContractError('TENANT_MISMATCH')
        if not record['observed_at'] <= record['ingested_at'] <= now < record['expires_at']: raise ContractError('EVIDENCE_EXPIRED')
        declaration = model.predicates.get(record['fact']['name'])
        if declaration is None or record['writer_id'] not in declaration['trusted_writer_ids']: raise ContractError('UNTRUSTED_WRITER')
        verifier = verifiers.get(record['verifier_digest'])
        if verifier is None or not verifier(deepcopy(record)): raise ContractError('EVIDENCE_INTEGRITY_FAILED')
        if dependency_versions is not None and dependency_versions.get(eid) != record['source_version']: raise ContractError('EVIDENCE_VERSION_CHANGED')
        for dep in record['dependencies']:
            verify(dep)
            if record['expires_at'] > by_id[dep]['expires_at']: raise ContractError('DERIVED_EVIDENCE_OUTLIVES_DEPENDENCY')
        key = model.fact_key(record['fact']['name'],record['fact']['args'],State())
        previous = facts.get(key)
        facts[key] = record['truth'] if previous in (None,record['truth']) else CONFLICT
        visiting.remove(eid); valid.add(eid)
    for eid in by_id: verify(eid)
    return State(facts=facts)

class TypeChecker:
    """Static check visits unreachable branches too; no observations are assumed."""
    def __init__(self,model): self.model=model; self.limits=Limits()
    def term(self,term,env,depth):
        self.limits.visit(depth);kind=term['kind']
        if kind=='object':return self.model.term(term,State())[0]
        if kind=='scalar':return self.model.term(term,State())[0]
        if kind=='var':
            typ=env.get(term['name'])
            if typ is None:raise ContractError('UNBOUND_VARIABLE')
            if not self.model.subtype(typ,term['type']):raise ContractError('NOMINAL_TYPE_MISMATCH')
            return typ
        if kind=='fluent':
            decl=self.model.fluents.get(term['name'])
            if decl is None:raise ContractError('UNDECLARED_FLUENT')
            self.args(decl,term['args'],env,depth)
            return decl['type']
        raise ContractError('UNSUPPORTED_TERM')
    def args(self,decl,args,env,depth):
        types=[self.term(t,env,depth+1) for t in args]
        if len(types)!=len(decl['argument_types']) or any(not self.model.subtype(a,b) for a,b in zip(types,decl['argument_types'])):raise ContractError('ARGUMENT_TYPE_MISMATCH')
    def formula(self,node,env=None,depth=0):
        env=env or {};self.limits.visit(depth);op=node['op']
        if op=='atom':
            decl=self.model.predicates.get(node['name'])
            if decl is None:raise ContractError('UNDECLARED_PREDICATE')
            self.args(decl,node['args'],env,depth)
        elif op in ('and','or'):
            for child in node['args']:self.formula(child,env,depth+1)
        elif op=='not':self.formula(node['arg'],env,depth+1)
        elif op in ('forall','exists'):
            if node['type'] not in self.model.types:raise ContractError('UNDECLARED_TYPE')
            self.formula(node['body'],{**env,node['variable']:node['type']},depth+1)
        elif op in ('equal','lt','le','gt','ge'):
            a=self.term(node['left'],env,depth+1);b=self.term(node['right'],env,depth+1)
            if op=='equal':
                if not(self.model.subtype(a,b) or self.model.subtype(b,a)):raise ContractError('NOMINAL_TYPE_MISMATCH')
            elif a not in ('int64','uint63') or b not in ('int64','uint63'):raise ContractError('NONINTEGER_COMPARISON')
        elif op=='member':
            a=self.term(node['item'],env,depth+1)
            for child in node['set']:
                b=self.term(child,env,depth+1)
                if not(self.model.subtype(a,b) or self.model.subtype(b,a)):raise ContractError('NOMINAL_TYPE_MISMATCH')
        else:raise ContractError('UNSUPPORTED_FORMULA')
    def effects(self,effects,env=None,depth=0):
        env=env or {}
        for effect in effects:
            self.limits.visit(depth);op=effect['op']
            if op=='when':self.formula(effect['guard'],env,depth+1);self.effects(effect['effects'],env,depth+1)
            elif op in ('add_fact','remove_fact'):
                decl=self.model.predicates.get(effect['name'])
                if decl is None:raise ContractError('UNDECLARED_PREDICATE')
                if decl['category']!='MODELED':raise ContractError('PLANNER_AUTHORITY_FORBIDDEN')
                self.args(decl,effect['args'],env,depth)
            elif op in ('assign','increment'):
                decl=self.model.fluents.get(effect['fluent'])
                if decl is None or decl['argument_types']:raise ContractError('UNSUPPORTED_FLUENT_EFFECT')
                if self.term(effect['value'],env,depth+1) not in ('int64','uint63'):raise ContractError('NONINTEGER_EFFECT')
            else:raise ContractError('UNSUPPORTED_EFFECT')


def typecheck(formula,model,bindings=None):
    validate_record(formula,'Formula');TypeChecker(model).formula(formula,bindings)
    return True


def ground(parameter_types,model,maximum=2000):return model.ground(parameter_types,maximum=maximum)


def cost_delta(existing_exposure,existing_cells,new_exposure,new_cells,*,irreversible=False,review=False):
    """Pure planner cost helper; validator has separate accumulation code."""
    exposure=dict(existing_exposure);cells=dict(existing_cells);delta=[0,0,int(irreversible),int(review),1]
    for index,current,incoming in [(0,exposure,new_exposure),(1,cells,new_cells)]:
        for key,weight in incoming.items():
            amount=uint63(weight)
            if key not in current:delta[index]=checked_add(delta[index],amount);current[key]=amount
            elif current[key]!=amount:raise ContractError('INCONSISTENT_COST_WEIGHT')
    return tuple(delta),exposure,cells
