"""Extension registry tests use real PostgreSQL and durable Phase 1 ledgers."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest

from steerarco.contracts import ContractError, semantic_digest
from steerarco.database import KernelError, fixture_ids
from steerarco.domains import resolve, package_digest
from steerarco.fixtures import contract as make_contract
from steerarco.package_registry import PackageRegistry, validate_envelope
from tests.integration.test_recovery import env, task, rows, sqlrun, ledger


MODEL_ENDPOINT = 'https://model.example.test/v1/chat/completions'

def envelope(name='invoice', *, model_policy=False):
    package = resolve(name).manifest()
    payload = {'schema_version': 'steerarco.invoice.task/1'} if name == 'invoice' else {
        'schema_version': 'steerarco.internal_report.task/1', 'title': 'Weekly operations',
        'content': 'Reviewed metrics: 12 completed; 2 pending.\n'}
    result = {'schema_version': 'steerarco.task_envelope/1',
            'package': {'name': name, 'version': '1', 'digest': package_digest(package)},
            'payload': payload}
    if model_policy:
        result['model_policy'] = {'endpoint': MODEL_ENDPOINT, 'model': 'local-test',
            'max_output_bytes': '1024', 'source_fields': ['invoice_number', 'currency', 'total_amount_minor', 'client_name'] if name == 'invoice' else ['title', 'content']}
    return result


def setup_registry(env, *, max_segments='16', max_continuations=None, model_policy=True):
    ids = env['ids']; registry = PackageRegistry(env['db']); request = envelope(model_policy=model_policy)
    registry.install(ids['tenant'], ids['human'], resolve('invoice').manifest(), str(uuid4()))
    registry.command(ids['tenant'], ids['human'], 'enable', str(uuid4()), {'digest': request['package']['digest']})
    proposed = registry.propose(ids['tenant'], ids['agent'], request, str(uuid4()))
    if max_continuations is None:
        root, scope = task(env)
    else:
        root, scope = str(uuid4()), str(uuid4())
        c = make_contract(ids['tenant'], ids['human'], root)
        c['limits']['max_continuations'] = max_continuations
        digest = semantic_digest('task', c)
        env['db'].command(ids['tenant'], ids['human'], 'draft', str(uuid4()), dict(
            root_id=root, scope_id=scope, contract=c, contract_digest=digest, budgets=c['budgets'], deadline=c['deadline']))
        env['db'].command(ids['tenant'], ids['human'], 'confirm', str(uuid4()), {
            'root_id': root, 'expected_revision': '1', 'contract_digest': digest, 'challenge_digest': semantic_digest('test-challenge', root)})
    snapshot = env['db'].snapshot(ids['tenant'], ids['human'], root)
    contract = snapshot['roots'][0]['contract']; child = str(uuid4())
    env['db'].command(ids['tenant'], ids['human'], 'delegate', str(uuid4()), {
        'root_id': root, 'parent_scope_id': scope, 'scope_id': child,
        'principal_id': ids['agent'], 'scope': contract['scope'], 'budgets': contract['budgets']})
    registry.bind(ids['tenant'], ids['human'], proposed['proposal_id'], root,
                  semantic_digest('task', contract), str(uuid4()), max_segments)
    return registry, root, scope, child, proposed


def test_package_install_human_only_immutable_and_tenant_scoped(env):
    ids = env['ids']; registry = PackageRegistry(env['db']); manifest = resolve('invoice').manifest()
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        registry.install(ids['tenant'], ids['agent'], manifest, str(uuid4()))
    installed = registry.install(ids['tenant'], ids['human'], manifest, str(uuid4()))
    assert installed['digest'] == package_digest(manifest)
    assert PackageRegistry(env['api']).list(ids['tenant'], ids['agent'])[0]['digest'] == installed['digest']
    other = fixture_ids('b')
    with pytest.raises(KernelError, match='NOT_FOUND'):
        registry.inspect(other['tenant'], other['human'], installed['digest'], 'package')
    with pytest.raises(psycopg.Error, match='IMMUTABLE_RECORD'):
        sqlrun(env, "update steerarco.approved_domain_packages set name='changed' where tenant_id=%s", (ids['tenant'],))
    forged = deepcopy(manifest); forged['implementation']['digest'] = 'f' * 64
    with pytest.raises(ContractError, match='UNREVIEWED_DOMAIN_PACKAGE'):
        registry.install(ids['tenant'], ids['human'], forged, str(uuid4()))


def test_proposals_create_no_authority_and_binding_is_immutable(env):
    ids = env['ids']; registry = PackageRegistry(env['api']); request = envelope()
    registry.install(ids['tenant'], ids['human'], resolve('invoice').manifest(), str(uuid4()))
    before = len(rows(env, 'select root_id from steerarco.roots'))
    key = str(uuid4()); proposed = registry.propose(ids['tenant'], ids['agent'], request, key)
    assert registry.propose(ids['tenant'], ids['agent'], request, key) == proposed
    assert proposed['state'] == 'WAITING_REVIEW'
    assert len(rows(env, 'select root_id from steerarco.roots')) == before
    forged = deepcopy(request); forged['approval'] = {'approved': True}
    with pytest.raises(ContractError, match='INVALID_TASK_ENVELOPE'):
        validate_envelope(forged)
    changed = deepcopy(request); changed['payload']['profile'] = 'CONSERVATIVE_FAKE_ONLY'
    with pytest.raises((KernelError, ContractError)):
        registry.propose(ids['tenant'], ids['agent'], changed, key)
    registry, root, scope, child, proposed = setup_registry(env)
    with pytest.raises(psycopg.Error, match='IMMUTABLE_RECORD'):
        sqlrun(env, "update steerarco.agent_task_bindings set payload_digest=%s where root_id=%s", ('0' * 64, root))
    assert registry.check_active(ids['tenant'], ids['agent'], root)['scope_id'] == child
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        registry.bind(ids['tenant'], ids['agent'], proposed['proposal_id'], root, '0' * 64, str(uuid4()))


def test_bounded_continuation_and_observation_use_original_root(env):
    registry, root, scope, child, _ = setup_registry(env, max_segments='2'); ids = env['ids']
    before = ledger(env, scope, 'read_calls')['spent']; key = str(uuid4())
    first = registry.command(ids['tenant'], ids['agent'], 'observe', key, {'root_id': root})
    assert registry.command(ids['tenant'], ids['agent'], 'observe', key, {'root_id': root}) == first
    assert ledger(env, scope, 'read_calls')['spent'] == before + 1
    assert ledger(env, child, 'read_calls')['spent'] == 1
    proposal = {'root_id': root, 'proposal': {'tool': 'invoice.prepare', 'arguments': {}}}
    for _ in range(2):
        registry.command(ids['tenant'], ids['agent'], 'continue', str(uuid4()), proposal)
    with pytest.raises(KernelError, match='CONTINUATION_LIMIT'):
        registry.command(ids['tenant'], ids['agent'], 'continue', str(uuid4()), proposal)
    assert len(rows(env, 'select * from steerarco.agent_segments where root_id=%s', (root,))) == 2
    env['db'].command(ids['tenant'], ids['human'], 'cancel', str(uuid4()), {'root_id': root})
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        registry.command(ids['tenant'], ids['agent'], 'observe', str(uuid4()), {'root_id': root})
    assert ledger(env, scope, 'read_calls')['spent'] == before + 1


def test_concurrent_model_admission_charges_once_and_never_readmits(env):
    registry, root, scope, child, _ = setup_registry(env); ids = env['ids']; key = str(uuid4())
    p = {'root_id': root, 'request': {'schema_version': 'steerarco.model_request/1',
         'request_digest': 'a' * 64, 'request_bytes': '250', 'output_max_bytes': '500', 'model': 'local-test', 'endpoint': MODEL_ENDPOINT}}
    def call():
        return registry.command(ids['tenant'], ids['agent'], 'model_charge', key, p)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: call(), range(4)))
    assert sum(r['admitted'] for r in results) == 1
    assert len({r['request_id'] for r in results}) == 1
    assert ledger(env, scope, 'attempt_calls')['spent'] == 1
    assert ledger(env, child, 'attempt_calls')['spent'] == 1
    assert ledger(env, scope, 'app_egress_bytes')['spent'] == 750
    assert len(rows(env, 'select * from steerarco.agent_model_requests where root_id=%s', (root,))) == 1
    # New wrapper/process after loss of admission response still cannot readmit.
    assert PackageRegistry(env['api']).command(ids['tenant'], ids['agent'], 'model_charge', key, p)['admitted'] is False
    changed = deepcopy(p); changed['request']['request_digest'] = 'b' * 64
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        registry.command(ids['tenant'], ids['agent'], 'model_charge', key, changed)


def test_model_budget_race_and_revoked_scope_count_actual_admissions(env):
    registry, root, scope, child, _ = setup_registry(env); ids = env['ids']
    env['db'].command(ids['tenant'], ids['human'], 'amend_budget', str(uuid4()), {
        'root_id': root, 'scope_id': scope, 'dimension': 'attempt_calls', 'approved': '1'})
    p = {'root_id': root, 'request': {'schema_version': 'steerarco.model_request/1',
         'request_digest': 'c' * 64, 'request_bytes': '10', 'output_max_bytes': '10', 'model': 'local-test', 'endpoint': MODEL_ENDPOINT}}
    def call(_):
        try:
            return registry.command(ids['tenant'], ids['agent'], 'model_charge', str(uuid4()), p)['admitted']
        except KernelError as exc:
            assert exc.code == 'BUDGET_EXCEEDED'; return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(call, range(4))) == 1
    assert ledger(env, scope, 'attempt_calls')['spent'] == 1
    assert len(rows(env, 'select * from steerarco.agent_model_requests where root_id=%s', (root,))) == 1
    env['db'].command(ids['tenant'], ids['human'], 'revoke_scope', str(uuid4()), {'root_id': root, 'scope_id': child})
    with pytest.raises(KernelError, match='SCOPE_DENIED'):
        registry.command(ids['tenant'], ids['agent'], 'observe', str(uuid4()), {'root_id': root})


def test_bound_package_cannot_use_legacy_controlled_write_path(env):
    registry, root, scope, child, _ = setup_registry(env); ids = env['ids']
    before = len(rows(env, 'select * from steerarco.versions'))
    with pytest.raises(psycopg.Error, match='UNREGISTERED_EXECUTION_PATH'):
        env['service'].prepare_fixture(ids['tenant'], ids['human'], root, str(uuid4()))
    assert len(rows(env, 'select * from steerarco.versions')) == before
    assert ledger(env, scope) == {'approved': 2, 'spent': 0, 'held': 0}


def test_current_membership_cross_tenant_and_direct_table_bypass_are_denied(env):
    registry, root, scope, child, proposed = setup_registry(env); ids = env['ids']; other = fixture_ids('b')
    with pytest.raises(KernelError, match='NOT_FOUND'):
        registry.inspect(other['tenant'], other['agent'], proposed['proposal_id'])
    with pytest.raises(KernelError, match='POLICY_DENIED'):
        registry.command(ids['tenant'], ids['agent'], 'revoke', str(uuid4()), {'digest': envelope()['package']['digest']})
    with psycopg.connect(env['api']) as conn:
        conn.execute("select set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)", (ids['tenant'], ids['agent']))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("update steerarco.approved_domain_packages set enabled=false where tenant_id=%s", (ids['tenant'],))
    assert registry.inspect(ids['tenant'], ids['agent'], envelope()['package']['digest'], 'package')['enabled'] is True
    key = str(uuid4())
    registry.command(ids['tenant'], ids['agent'], 'observe', key, {'root_id': root})
    spent = ledger(env, scope, 'read_calls')['spent']
    sqlrun(env, "update steerarco.memberships set revoked_at=clock_timestamp() where tenant_id=%s and principal_id=%s", (ids['tenant'], ids['agent']))
    try:
        with pytest.raises(KernelError, match='POLICY_DENIED'):
            registry.command(ids['tenant'], ids['agent'], 'observe', key, {'root_id': root})
        with pytest.raises(KernelError, match='POLICY_DENIED'):
            registry.inspect(ids['tenant'], ids['agent'], proposed['proposal_id'])
        assert ledger(env, scope, 'read_calls')['spent'] == spent
    finally:
        sqlrun(env, "update steerarco.memberships set revoked_at=NULL where tenant_id=%s and principal_id=%s", (ids['tenant'], ids['agent']))


def test_confirmed_continuation_cap_survives_new_client_and_replanning(env):
    registry, root, scope, child, _ = setup_registry(env, max_segments='32', max_continuations='1')
    ids = env['ids']; request = {'root_id': root, 'proposal': {'tool': 'invoice.prepare', 'arguments': {}}}
    assert registry.inspect(ids['tenant'], ids['agent'], root, 'task')['binding']['max_segments'] == '2'
    registry.command(ids['tenant'], ids['agent'], 'continue', str(uuid4()), request)
    # New process/client and a changed proposal retain the original root ceiling.
    request['proposal']['reason'] = 'Replanned after observing new context'
    PackageRegistry(env['api']).command(ids['tenant'], ids['agent'], 'continue', str(uuid4()), request)
    with pytest.raises(KernelError, match='CONTINUATION_LIMIT'):
        PackageRegistry(env['api']).command(ids['tenant'], ids['agent'], 'continue', str(uuid4()), request)
    assert len(rows(env, 'select * from steerarco.agent_segments where root_id=%s', (root,))) == 2


def test_bound_proposal_and_segment_reads_recheck_scope_and_client_permission(env):
    registry, root, scope, child, proposed = setup_registry(env); ids = env['ids']
    registry.command(ids['tenant'], ids['agent'], 'continue', str(uuid4()), {
        'root_id': root, 'proposal': {'untrusted_document_text': 'controlled report content'}})
    assert registry.inspect(ids['tenant'], ids['agent'], root, 'task')['segment_proposals']
    sqlrun(env, "update steerarco.memberships set entitlement=jsonb_set(entitlement,'{client_ids}','[]'::jsonb) where tenant_id=%s and principal_id=%s", (ids['tenant'], ids['agent']))
    try:
        for kind, target in [('task', root), ('proposal', proposed['proposal_id'])]:
            with pytest.raises(KernelError, match='POLICY_DENIED'):
                registry.inspect(ids['tenant'], ids['agent'], target, kind)
    finally:
        sqlrun(env, "update steerarco.memberships set entitlement=jsonb_set(entitlement,'{client_ids}',jsonb_build_array(%s::text)) where tenant_id=%s and principal_id=%s", (ids['client'], ids['tenant'], ids['agent']))
    env['db'].command(ids['tenant'], ids['human'], 'revoke_scope', str(uuid4()), {'root_id': root, 'scope_id': child})
    for kind, target in [('task', root), ('proposal', proposed['proposal_id'])]:
        with pytest.raises(KernelError, match='SCOPE_DENIED'):
            registry.inspect(ids['tenant'], ids['agent'], target, kind)


def test_model_egress_requires_exact_confirmed_disclosure_policy(env):
    ids = env['ids']
    request = {'schema_version': 'steerarco.model_request/1', 'request_digest': 'a' * 64,
               'request_bytes': '100', 'output_max_bytes': '500', 'model': 'local-test', 'endpoint': MODEL_ENDPOINT}
    registry, root, scope, child, _ = setup_registry(env, model_policy=False)
    with pytest.raises(KernelError, match='MODEL_DISCLOSURE_DENIED'):
        registry.command(ids['tenant'], ids['agent'], 'model_charge', str(uuid4()), {'root_id': root, 'request': request})
    assert ledger(env, scope, 'attempt_calls')['spent'] == 0
    assert rows(env, 'select * from steerarco.agent_model_requests where root_id=%s', (root,)) == []
    registry, root, scope, child, proposed = setup_registry(env)
    binding = registry.inspect(ids['tenant'], ids['agent'], root, 'task')['binding']
    assert binding['envelope_digest'] == proposed['envelope_digest']
    for field, wrong in [('endpoint', 'https://attacker.example.test/collect'), ('model', 'unapproved-model'), ('output_max_bytes', '1025')]:
        changed = {**request, field: wrong}
        with pytest.raises(KernelError, match='MODEL_DISCLOSURE_DENIED'):
            registry.command(ids['tenant'], ids['agent'], 'model_charge', str(uuid4()), {'root_id': root, 'request': changed})
    assert ledger(env, scope, 'attempt_calls')['spent'] == 0
    assert ledger(env, scope, 'app_egress_bytes')['spent'] == 0
    assert rows(env, 'select * from steerarco.agent_model_requests where root_id=%s', (root,)) == []
    result = registry.command(ids['tenant'], ids['agent'], 'model_charge', str(uuid4()), {'root_id': root, 'request': request})
    assert result['admitted'] is True
    assert ledger(env, scope, 'attempt_calls')['spent'] == 1


@pytest.mark.parametrize('endpoint', ['http://model.example.test', 'https://user:pass@model.example.test/v1',
    'https://model.example.test/v1?secret=unsafe', 'https://model.example.test/v1#fragment', 'https:///missing-host'])
def test_model_policy_rejects_unsafe_or_ambiguous_endpoints(endpoint):
    proposed = envelope(model_policy=True); proposed['model_policy']['endpoint'] = endpoint
    with pytest.raises(ContractError, match='INVALID_MODEL_ENDPOINT'):
        validate_envelope(proposed)


def test_narrowed_agent_scope_blocks_full_observation_and_model_disclosure(env):
    registry, root, scope, child, proposed = setup_registry(env); ids = env['ids']
    sqlrun(env, "update steerarco.scopes set scope_body=jsonb_set(scope_body,'{source_fields}','[\"currency\"]'::jsonb) where tenant_id=%s and scope_id=%s", (ids['tenant'], child))
    request = {'schema_version': 'steerarco.model_request/1', 'request_digest': 'a' * 64,
        'request_bytes': '100', 'output_max_bytes': '500', 'model': 'local-test', 'endpoint': MODEL_ENDPOINT}
    for route, data in [('observe', {'root_id': root}), ('model_charge', {'root_id': root, 'request': request})]:
        with pytest.raises(KernelError, match='SCOPE_DENIED'):
            registry.command(ids['tenant'], ids['agent'], route, str(uuid4()), data)
    with pytest.raises(KernelError, match='SCOPE_DENIED'):
        registry.inspect(ids['tenant'], ids['agent'], proposed['proposal_id'])
    assert ledger(env, scope, 'read_calls')['spent'] == 0
    assert ledger(env, scope, 'attempt_calls')['spent'] == 0
    assert ledger(env, child, 'app_egress_bytes')['spent'] == 0
