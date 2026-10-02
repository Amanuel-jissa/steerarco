"""Independent concrete-route validation, never a source of execution tickets.

Syntax/type primitives are shared. Traversal, effect replay and accumulation are
separate from the recursive reference interpreter and planner candidates.
"""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, asdict
from .contracts import ContractError, checked_add, canonical, semantic_digest, uint63, int64, validate_record
from .semantics import Model, State, Limits, TypeChecker, TRUE, FALSE, UNKNOWN, CONFLICT

@dataclass(frozen=True)
class ValidationReport:
    valid: bool
    concrete: bool
    semantic_digest: str
    node_order: tuple[str,...]
    quantities: dict[str,str]
    cost: tuple[str,...]
    def to_dict(self): return asdict(self)

class NativeEvaluator:
    """Postorder machine; does not call reference evaluate/predict_success."""
    def __init__(self,model): self.model = model
    def evaluate(self,formula,state,env=None):
        stack=[('visit',formula,env or {},0)]; values=[]; limits=Limits()
        while stack:
            mode,node,scope,depth=stack.pop()
            if mode == 'reduce':
                op,count=node; part=values[-count:] if count else []
                if count: del values[-count:]
                if op == 'not': value = FALSE if part[0] == TRUE else TRUE if part[0] == FALSE else UNKNOWN
                elif op in ('and','forall'): value = FALSE if FALSE in part else UNKNOWN if UNKNOWN in part else TRUE
                else: value = TRUE if TRUE in part else UNKNOWN if UNKNOWN in part else FALSE
                values.append(value); continue
            limits.visit(depth); op=node['op']
            if op in ('and','or','not','forall','exists'):
                children=[]
                if op in ('and','or'): children=[(n,scope) for n in node['args']]
                elif op == 'not': children=[(node['arg'],scope)]
                else:
                    if node['type'] not in self.model.types: raise ContractError('UNDECLARED_TYPE')
                    for obj in self.model.objects.values():
                        if self.model.subtype(obj['type'],node['type']):
                            limits.instantiate(); children.append((node['body'],{**scope,node['variable']:(obj['type'],obj['object_id'])}))
                stack.append(('reduce',(op,len(children)),scope,depth))
                for child,child_scope in reversed(children): stack.append(('visit',child,child_scope,depth+1))
                continue
            if op == 'atom':
                key=self.model.fact_key(node['name'],node['args'],state,scope,limits,depth)
                value=state.facts.get(key)
                if value is None: value=FALSE if key in state.complete_keys and self.model.predicates[key[0]]['closed_world_eligible'] else UNKNOWN
                if value not in (TRUE,FALSE,UNKNOWN,CONFLICT): raise ContractError('INVALID_TRUTH')
                values.append(UNKNOWN if value == CONFLICT else value); continue
            if op == 'member':
                item=self.model.term(node['item'],state,scope,limits,depth+1)
                collection=[self.model.term(t,state,scope,limits,depth+1) for t in node['set']]
                if any(not(self.model.subtype(item[0],v[0]) or self.model.subtype(v[0],item[0])) for v in collection): raise ContractError('NOMINAL_TYPE_MISMATCH')
                result=item in collection
            elif op in ('equal','lt','le','gt','ge'):
                left=self.model.term(node['left'],state,scope,limits,depth+1); right=self.model.term(node['right'],state,scope,limits,depth+1)
                if op == 'equal':
                    if not(self.model.subtype(left[0],right[0]) or self.model.subtype(right[0],left[0])): raise ContractError('NOMINAL_TYPE_MISMATCH')
                    result=left[1] == right[1]
                else:
                    if left[0] not in ('int64','uint63') or right[0] not in ('int64','uint63'): raise ContractError('NONINTEGER_COMPARISON')
                    a,b=left[1],right[1]
                    result=(a<b if op=='lt' else a<=b if op=='le' else a>b if op=='gt' else a>=b)
            else: raise ContractError('UNSUPPORTED_FORMULA')
            values.append(TRUE if result else FALSE)
        return values[0]

    def apply(self,effects,state,env=None):
        TypeChecker(self.model).effects(effects,{k:v[0] for k,v in (env or {}).items()})
        stack=list(reversed([(e,0) for e in effects])); writes={}; limits=Limits()
        while stack:
            effect,depth=stack.pop(); limits.visit(depth); op=effect['op']
            if op == 'when':
                condition=self.evaluate(effect['guard'],state,env)
                if condition == UNKNOWN: raise ContractError('UNKNOWN_CONDITIONAL_EFFECT')
                if condition == TRUE: stack.extend(reversed([(e,depth+1) for e in effect['effects']]))
                continue
            if op in ('add_fact','remove_fact'):
                key=self.model.fact_key(effect['name'],effect['args'],state,env,limits,depth)
                if self.model.predicates[key[0]]['category'] != 'MODELED': raise ContractError('PLANNER_AUTHORITY_FORBIDDEN')
                writes.setdefault(('fact',key),[]).append((op,TRUE if op == 'add_fact' else FALSE))
            elif op in ('assign','increment'):
                decl=self.model.fluents.get(effect['fluent'])
                if decl is None or decl['argument_types']: raise ContractError('UNSUPPORTED_FLUENT_EFFECT')
                typ,value=self.model.term(effect['value'],state,env,limits,depth+1)
                if typ not in ('int64','uint63'): raise ContractError('NONINTEGER_EFFECT')
                writes.setdefault(('fluent',(effect['fluent'],())),[]).append((op,value))
            else: raise ContractError('UNSUPPORTED_EFFECT')
        result=deepcopy(state)
        for (kind,key),entries in writes.items():
            if kind == 'fact':
                values={value for _,value in entries}
                if len(values)!=1: raise ContractError('CONFLICTING_EFFECTS')
                result.facts[key]=values.pop(); continue
            assignments=[value for op,value in entries if op=='assign']; increments=[value for op,value in entries if op=='increment']
            decl=self.model.fluents[key[0]]
            if len(assignments)>1 or assignments and increments: raise ContractError('CONFLICTING_EFFECTS')
            if len(increments)>1 and not decl['commutative_increments']: raise ContractError('NONCOMMUTATIVE_INCREMENT')
            if assignments: value=assignments[0]
            else:
                if key not in state.fluents: raise ContractError('UNKNOWN_FLUENT')
                delta=0
                for part in increments: delta=checked_add(delta,part,signed=True)
                value=checked_add(state.fluents[key],delta,signed=True)
            if not int64(decl['minimum']) <= value <= int64(decl['maximum']): raise ContractError('FLUENT_RANGE')
            result.fluents[key]=value
        return result


def validate_ir(ir,domain,manifest,actions,*,facts=None,fluents=None,contract=None,quantities=None,footprints=None,concrete=True):
    validate_record(ir,'IR'); model=Model(domain,manifest)
    if ir['tenant_id']!=manifest['tenant_id'] or ir['root_id']!=manifest['root_id']: raise ContractError('TENANT_ROOT_MISMATCH')
    if ir['domain_digest']!=semantic_digest('domain',domain) or ir['evidence_digest']!=semantic_digest('evidence-manifest',manifest): raise ContractError('MANIFEST_DIGEST_MISMATCH')
    if ir['contract_revision']!=manifest['contract_revision'] or ir['policy_epoch']!=manifest['policy_epoch']: raise ContractError('STALE_MANIFEST')
    if len(model.objects)>min(64,uint63(ir['limits']['max_objects'])): raise ContractError('OBJECT_LIMIT')
    if len(ir['nodes'])>min(128,uint63(ir['limits']['max_depth'])): raise ContractError('SEGMENT_LIMIT')
    if contract is not None:
        validate_record(contract,'Contract')
        if any(contract[k]!=ir[k] for k in ('tenant_id','root_id')) or contract['revision']!=ir['contract_revision']: raise ContractError('CONTRACT_MISMATCH')
        if ir['contract_digest']!=semantic_digest('task',contract): raise ContractError('CONTRACT_DIGEST_MISMATCH')
    nodes=Model._unique(ir['nodes'],'node_id'); parents={nid:set() for nid in nodes}; children={nid:set() for nid in nodes}
    registry={a['action']['digest']:a for a in (actions.values() if isinstance(actions,dict) else actions)}
    reviewed={canonical(a) for a in domain['actions']}; incoming={}
    for edge in ir['edges']:
        a,b=edge['from_node'],edge['to_node']
        if a not in nodes or b not in nodes: raise ContractError('DANGLING_EDGE')
        parents[b].add(a); children[a].add(b)
        if edge['kind']=='DATA':
            if edge['from_port'] is None or edge['to_port'] is None: raise ContractError('DANGLING_PORT')
            key=(b,edge['to_port'])
            if key in incoming: raise ContractError('MULTIPLE_PRODUCERS')
            incoming[key]=edge
        elif edge['from_port'] is not None or edge['to_port'] is not None: raise ContractError('NONDATA_PORT')
        if concrete and edge['condition']!='SUCCEEDED': raise ContractError('CONDITIONAL_CONTINUATION_REQUIRED')
    # Kahn traversal is independent of manifest order/planner traversal.
    pending={k:set(v) for k,v in parents.items()}; order=[]
    while pending:
        ready=sorted(n for n,p in pending.items() if not p)
        if not ready: raise ContractError('DEPENDENCY_CYCLE')
        for n in ready:
            order.append(n); pending.pop(n)
            for ps in pending.values(): ps.discard(n)
    ancestors={}
    for nid in order:
        ancestors[nid]=set(parents[nid])
        for p in parents[nid]: ancestors[nid].update(ancestors[p])
    state=State(facts=deepcopy(facts or {}),fluents=deepcopy(fluents or {})); evaluator=NativeEvaluator(model)
    totals={}; exposure={}; cells={}; irreversible=reviews=steps=0; previous_effect=None
    for nid in order:
        node=nodes[nid]; action=registry.get(node['action']['digest'])
        if action is None or canonical(node['action']) not in reviewed or action['action']!=node['action']: raise ContractError('UNREVIEWED_ACTION')
        validate_record(action,'ActionManifest')
        if node['inputs']!=action['inputs'] or node['outputs']!=action['outputs']: raise ContractError('ACTION_PORT_MISMATCH')
        if contract is not None and node['action'] not in contract['scope']['allowed_actions']: raise ContractError('ACTION_OUTSIDE_SCOPE')
        inputs=Model._unique(node['inputs'],'name'); Model._unique(node['outputs'],'name')
        accepted=set(inputs)|set(action['parameter_types'])
        if set(node['bindings'])-accepted: raise ContractError('UNKNOWN_BINDING')
        if any(p['required'] and name not in node['bindings'] for name,p in inputs.items()): raise ContractError('MISSING_INPUT')
        if set(action['parameter_types'])-set(node['bindings']): raise ContractError('UNBOUND_PARAMETER')
        env={}
        for name,binding in node['bindings'].items():
            expected=inputs[name]['type'] if name in inputs else action['parameter_types'][name]
            if binding['kind']=='object':
                obj=model.objects.get(binding['object_id'])
                if obj is None or obj['type']!=binding['type'] or not model.subtype(obj['type'],expected): raise ContractError('NOMINAL_TYPE_MISMATCH')
                client=inputs.get(name,{}).get('client_id')
                if client and obj['client_id']!=client: raise ContractError('CLIENT_MISMATCH')
                if contract is not None and obj['client_id'] and obj['client_id'] not in contract['scope']['client_ids']: raise ContractError('CLIENT_OUTSIDE_SCOPE')
                env[name]=(obj['type'],obj['object_id'])
            elif binding['kind']=='literal':
                if binding['type']!=expected or expected not in ('string','boolean','uint63','int64'): raise ContractError('NOMINAL_TYPE_MISMATCH')
                env[name]=model.term({'kind':'scalar','type':expected,'value':binding['value']},state)
            elif binding['kind']=='evidence':
                if binding['evidence_id'] not in manifest['evidence_ids'] or expected!='evidence_ref': raise ContractError('EVIDENCE_BINDING_MISMATCH')
            else:
                edge=incoming.get((nid,name)); source=nodes.get(binding['node_id'])
                if source is None or edge is None or edge['from_node']!=binding['node_id'] or edge['from_port']!=binding['port']: raise ContractError('MISSING_PRODUCER_EDGE')
                port=next((p for p in source['outputs'] if p['name']==binding['port']),None)
                if port is None or not model.subtype(port['type'],expected) or port['schema_digest']!=inputs[name]['schema_digest'] or port['client_id']!=inputs[name]['client_id']: raise ContractError('PORT_TYPE_MISMATCH')
                if concrete: raise ContractError('FUTURE_OUTPUT_NOT_CONCRETE')
            edge=incoming.get((nid,name))
            if edge is not None and binding['kind']!='output': raise ContractError('MULTIPLE_PRODUCERS')
        for key in incoming:
            if key[0]==nid and key[1] not in inputs: raise ContractError('DANGLING_PORT')
        # Validate AST types even for an explanatory segment; absent facts remain U.
        binding_types={name: inputs[name]['type'] if name in inputs else action['parameter_types'][name] for name in node['bindings']}
        checker=TypeChecker(model)
        checker.formula(node['guard'],binding_types);checker.formula(action['precondition'],binding_types);checker.effects(action['modeled_effects'],binding_types)
        guard=evaluator.evaluate(node['guard'],state,env) if concrete else UNKNOWN
        pre=evaluator.evaluate(action['precondition'],state,env) if concrete else UNKNOWN
        for condition in domain['hard_constraints']:
            if concrete and evaluator.evaluate(condition,state,env)!=TRUE: raise ContractError('HARD_CONSTRAINT_FAILED')
        # Always reject attempts to model trusted writes, including false branches.
        todo=list(action['modeled_effects'])
        while todo:
            effect=todo.pop()
            if effect['op']=='when': todo.extend(effect['effects'])
            elif effect['op'] in ('add_fact','remove_fact'):
                decl=model.predicates.get(effect['name'])
                if decl is None or decl['category']!='MODELED': raise ContractError('PLANNER_AUTHORITY_FORBIDDEN')
        effectful=action['effect_class'] in ('SENSITIVE_READ','CONTROLLED_WRITE','IRREVERSIBLE_SEND','RECOVERY')
        if effectful:
            if node['effect_slot'] is None: raise ContractError('MISSING_EFFECT_SLOT')
            if previous_effect and previous_effect not in ancestors[nid]: raise ContractError('UNORDERED_EFFECTS')
            previous_effect=nid
        if concrete:
            if node['conditional'] or node['barrier']!='NONE': raise ContractError('BARRIER_NOT_CONCRETE')
            if guard!=TRUE or pre!=TRUE: raise ContractError('PRECONDITION_NOT_TRUE')
            resolver=(quantities or {}).get(action['quantities_function']); footprint=(footprints or {}).get(action['footprint_function'])
            if resolver is None or footprint is None: raise ContractError('UNREGISTERED_RESOLVER')
            computed=resolver(deepcopy(node),deepcopy(action))
            for dimension,amount in computed.items():
                if dimension not in ('read_calls','write_ops','send_ops','attempt_calls','app_egress_bytes'): raise ContractError('UNKNOWN_BUDGET_DIMENSION')
                totals[dimension]=checked_add(totals.get(dimension,0),uint63(amount))
                if contract and totals[dimension]>uint63(contract['budgets'][dimension]): raise ContractError('BUDGET_EXCEEDED')
            for cell in footprint(deepcopy(node),deepcopy(action)):
                if cell['tenant_id']!=ir['tenant_id']: raise ContractError('TENANT_MISMATCH')
                if contract:
                    scope=contract['scope']
                    if cell.get('client_id') and cell['client_id'] not in scope['client_ids']: raise ContractError('CLIENT_OUTSIDE_SCOPE')
                    if cell.get('destination') and cell['destination'] not in scope['to']+scope['cc']+scope['bcc']: raise ContractError('DESTINATION_OUTSIDE_SCOPE')
                    if set(cell.get('fields',[]))-set(scope['source_fields']): raise ContractError('FIELD_OUTSIDE_SCOPE')
                    if cell.get('document_id') and cell['document_id'] not in scope['document_ids']: raise ContractError('DOCUMENT_OUTSIDE_SCOPE')
                weight=uint63(cell.get('authority_weight','1')); key=canonical({k:v for k,v in cell.items() if not k.endswith('_weight')})
                if key in cells and cells[key]!=weight: raise ContractError('INCONSISTENT_COST_WEIGHT')
                cells[key]=weight
                for field in cell.get('fields',[]):
                    key=(field,cell.get('channel','local')); weight=uint63(cell.get('exposure_weight','1'))
                    if key in exposure and exposure[key]!=weight: raise ContractError('INCONSISTENT_COST_WEIGHT')
                    exposure[key]=weight
            state=evaluator.apply(action['modeled_effects'],state,env)
            for condition in domain['hard_constraints']:
                if evaluator.evaluate(condition,state,env)!=TRUE: raise ContractError('HARD_CONSTRAINT_FAILED')
        irreversible+=action['effect_class']=='IRREVERSIBLE_SEND'; reviews+=action['effect_class']=='REVIEW_BARRIER'; steps+=1
    TypeChecker(model).formula(ir['segment_goal'])
    if concrete and evaluator.evaluate(ir['segment_goal'],state)!=TRUE: raise ContractError('GOAL_NOT_TRUE')
    def total(values):
        result=0
        for value in values: result=checked_add(result,value)
        return str(result)
    return ValidationReport(True,concrete,semantic_digest('ir',ir),tuple(order),{k:str(v) for k,v in totals.items()},(total(exposure.values()),total(cells.values()),str(irreversible),str(reviews),str(steps)))
