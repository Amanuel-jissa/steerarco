"""C4 / REQ-12: actual service roles, independent humans and immutable versions."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from steerarco.authority import Authority
from steerarco.contracts import ContractError
from steerarco.database import KernelError
from steerarco.evaluation.blocks import template
from steerarco.evaluation.workflow_catalog import WorkflowCatalog
from tests.integration.test_recovery import env, rows
from tests.integration.test_exact_bundles import setup


def authoring(env, tmp_path):
    x = setup(env, tmp_path)
    authority = Authority(env['db'], [], 'http://localhost:8901', 'http://127.0.0.1:8900')
    author = {**x.h, 'principal_id': str(uuid4())}
    authority.command(x.h, 'control', 'membership', str(uuid4()), {'principal_id': author['principal_id'],
        'kind': 'HUMAN', 'role': 'reviewer', 'expected_revision': '0', 'entitlement': {'evaluation': True}})
    for identity, capability in ((author, 'author'), (author, 'publisher'), (x.h, 'publisher')):
        authority.command(x.h, 'control', 'workflow_role', str(uuid4()), {'principal_id': identity['principal_id'], 'capability': capability})
    return x, authority, author, WorkflowCatalog(env['db'])


def save(catalog, author, program=None):
    payload = {'draft_id': str(uuid4()), 'expected_revision': '0', 'program': program or template('refund_then_notice'), 'layout': {}}
    return catalog.draft(author, str(uuid4()), payload)


def publish(catalog, publisher, draft):
    report = catalog.validate_draft(publisher, draft['draft_id'])
    return catalog.publish(publisher, str(uuid4()), {'draft_id': draft['draft_id'],
        'expected_revision': draft['revision'], 'digest': report['compiled']['digest']})


def test_author_cannot_publish_own_money_workflow_even_with_both_roles(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author)
    with pytest.raises(KernelError, match='INDEPENDENT_PUBLISHER_REQUIRED'):
        publish(catalog, author, draft)
    before = rows(env, 'SELECT operation_id FROM steerarco.operations WHERE tenant_id=%s', (x.h['tenant_id'],))
    version = publish(catalog, x.h, draft)
    assert version['author_id'] == author['principal_id'] and version['publisher_id'] == x.h['principal_id']
    assert version['revocation'] is None
    assert before == rows(env, 'SELECT operation_id FROM steerarco.operations WHERE tenant_id=%s', (x.h['tenant_id'],))
    # An author/publisher capability does not imply job-approver authority.
    with pytest.raises(KernelError, match='JOB_APPROVER_REQUIRED'):
        x.api.approve(author, x.snapshot, x.challenge, str(uuid4()))
    assert x.provider.counts() == {'calls': 0, 'effects': 0}


def test_api_broker_and_agent_logins_cannot_publish_or_save_layout(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    for db, identity in ((env['runtime_db'], x.h), (x.execution.db, x.h)):
        for route in ('draft', 'publish', 'layout'):
            with db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute('SELECT steerarco.workflow_author_command(%s,%s,%s)', (route, str(uuid4()), Jsonb({})))
    agent = {**x.h, 'principal_id': str(uuid4()), 'kind': 'AGENT'}
    authority.command(x.h, 'control', 'membership', str(uuid4()), {'principal_id': agent['principal_id'],
        'kind': 'AGENT', 'role': 'agent', 'expected_revision': '0', 'entitlement': {'evaluation': True}})
    for actor in (agent, x.s):
        with env['db'].connection(actor['tenant_id'], actor['principal_id']) as conn:
            with pytest.raises(psycopg.errors.RaiseException, match='POLICY_DENIED'):
                conn.execute("SELECT steerarco.workflow_author_command('publish',%s,'{}')", (str(uuid4()),))


def test_semantic_edits_do_not_mutate_published_versions_and_layout_is_separate(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author); version = publish(catalog, x.h, draft)
    moved = catalog.layout(author, str(uuid4()), {'digest': version['digest'], 'expected_revision': '1',
                                               'layout': {'refund': {'x': '120', 'y': '230'}}})
    assert moved['digest'] == version['digest'] and moved['compiled'] == version['compiled']
    assert moved['layout']['revision'] == '2'
    program = deepcopy(draft['program']); program['name'] = 'A newly reviewed version'
    changed = catalog.draft(author, str(uuid4()), {'draft_id': draft['draft_id'], 'expected_revision': draft['revision'],
                                                 'program': program, 'layout': {}})
    assert changed['base_digest'] == version['digest']
    assert catalog.validate_draft(x.h, changed['draft_id'])['authority_diff']['from_digest'] == version['digest']
    newer = publish(catalog, x.h, changed)
    assert newer['digest'] != version['digest']
    assert catalog.read(author, 'version', version['digest'])['program'] == version['program']
    with psycopg.connect(env['owner']) as conn:
        with pytest.raises(psycopg.errors.RaiseException, match='IMMUTABLE_RECORD'):
            conn.execute('UPDATE steerarco.workflow_versions SET program=%s WHERE tenant_id=%s',
                         (Jsonb({}), x.h['tenant_id']))


def test_concurrent_draft_edits_have_one_revision_winner_and_changed_receipt_conflicts(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author); barrier = Barrier(2)
    def edit(name):
        program = deepcopy(draft['program']); program['name'] = name
        barrier.wait(timeout=10)
        try:
            return catalog.draft(author, str(uuid4()), {'draft_id': draft['draft_id'], 'expected_revision': '1', 'program': program, 'layout': {}})['revision']
        except KernelError as exc:
            return exc.code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(edit, ['one', 'two'])) == ['2', 'VERSION_CHANGED']
    key = str(uuid4()); payload = {'draft_id': str(uuid4()), 'expected_revision': '0', 'program': template('refund_only'), 'layout': {}}
    first = catalog.draft(author, key, payload)
    assert first == catalog.draft(author, key, payload)
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        catalog.draft(author, key, {**payload, 'layout': {'refund': {'x': '1', 'y': '1'}}})


def test_invalid_draft_can_be_edited_but_cannot_publish_or_accept_stale_review(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    p = template('refund_then_notice'); next(n for n in p['nodes'] if n['id'] == 'refund')['outcomes'].pop('unknown')
    draft = save(catalog, author, p)
    with pytest.raises(ContractError, match='MISSING_OUTCOME_HANDLER'):
        publish(catalog, x.h, draft)
    fixed = catalog.draft(author, str(uuid4()), {'draft_id': draft['draft_id'], 'expected_revision': '1',
        'program': template('refund_then_notice'), 'layout': {}})
    report = catalog.validate_draft(x.h, fixed['draft_id'])
    with pytest.raises(ContractError, match='VERSION_CHANGED'):
        catalog.publish(x.h, str(uuid4()), {'draft_id': fixed['draft_id'], 'expected_revision': '1', 'digest': report['compiled']['digest']})
    with pytest.raises(ContractError, match='PUBLICATION_REVIEW_MISMATCH'):
        catalog.publish(x.h, str(uuid4()), {'draft_id': fixed['draft_id'], 'expected_revision': '2', 'digest': '0' * 64})


def test_revocation_is_audited_narrowing_and_cannot_reenable_same_version(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author); version = publish(catalog, x.h, draft)
    runtime = WorkflowCatalog(env['runtime_db']); key = str(uuid4())
    p = {'digest': version['digest'], 'reason': 'Synthetic security revocation'}
    result = runtime.revoke(x.h, key, p)
    assert result == runtime.revoke(x.h, key, p) and result['revocation']['actor_id'] == x.h['principal_id']
    with pytest.raises(KernelError, match='COMMAND_HASH_MISMATCH'):
        runtime.revoke(x.h, key, {**p, 'reason': 'Changed reason'})
    with pytest.raises(KernelError, match='WORKFLOW_REVOKED'):
        publish(catalog, x.h, draft)
    assert runtime.read(x.h, 'versions')[0]['revoked'] is True


def test_old_validation_cannot_bypass_revoked_publisher_capability(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author)
    compiled = catalog.validate_draft(x.h, draft['draft_id'])['compiled']
    with env['runtime_db'].connection(x.h['tenant_id'], x.h['principal_id']) as conn:
        conn.execute("SELECT steerarco.operator_narrow('workflow_role_revoke',%s)",
                     (Jsonb({'principal_id': x.h['principal_id'], 'capability': 'publisher'}),))
    with pytest.raises(KernelError, match='WORKFLOW_ROLE_REQUIRED'):
        catalog._write(x.h, 'publish', str(uuid4()), {'draft_id': draft['draft_id'], 'expected_revision': '1',
                                                   'digest': compiled['digest'], 'compiled': compiled})
    assert catalog.read(x.h, 'versions') == []


def test_catalogue_is_tenant_scoped(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author); version = publish(catalog, x.h, draft)
    other = setup(env, tmp_path)
    with pytest.raises(KernelError, match='NOT_FOUND'):
        catalog.read(other.h, 'version', version['digest'])
    with pytest.raises(KernelError, match='NOT_FOUND'):
        catalog.read(other.h, 'draft', draft['draft_id'])
    assert catalog.read(other.h, 'versions') == []


def test_editing_notification_workflow_shows_removed_obligation_against_previous_publication(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = save(catalog, author); version = publish(catalog, x.h, draft)
    changed = catalog.draft(author, str(uuid4()), {'draft_id': draft['draft_id'], 'expected_revision': '1',
        'program': template('refund_only'), 'layout': {}, 'base_digest': None})
    # An author cannot erase the known prior publication by clearing the base.
    assert changed['base_digest'] == version['digest']
    diff = catalog.validate_draft(x.h, changed['draft_id'])['authority_diff']
    assert diff['removed_obligations'] == ['effect:notice', 'notice.accepted']
    assert 'notify' in diff['removed_nodes'] and diff['authorization'] is False


def test_protected_authority_routes_recompile_and_publish_without_client_supplied_report(env, tmp_path):
    x, authority, author, catalog = authoring(env, tmp_path)
    draft = authority.command(author, 'workflow', 'draft', str(uuid4()), {'draft_id': str(uuid4()),
        'expected_revision': '0', 'program': template('refund_only'), 'layout': {}})
    report = authority.command(x.h, 'workflow', 'validate', str(uuid4()), {'draft_id': draft['draft_id']})
    p = {'draft_id': draft['draft_id'], 'expected_revision': '1', 'digest': report['compiled']['digest']}
    with pytest.raises(ContractError, match='INVALID_SCHEMA'):
        authority.command(x.h, 'workflow', 'publish', str(uuid4()), {**p, 'compiled': {'valid': True}})
    version = authority.command(x.h, 'workflow', 'publish', str(uuid4()), p)
    assert version['digest'] == report['compiled']['digest']
