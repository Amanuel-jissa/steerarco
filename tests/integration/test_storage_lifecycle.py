"""Dependency-aware garbage collection and storage allocation on real PG18 bytes."""
import psycopg
import pytest

from steerarco.storage import collect_garbage, run_janitor
from tests.integration.test_recovery import env, prepared, rows, sqlrun


def allocated(env):
    return int(rows(env, 'select allocated from steerarco.storage_quotas where tenant_id=%s', (env['ids']['tenant'],))[0]['allocated'])


def closure(env, blob):
    return rows(env, '''select resource_id,kind,state,byte_length,storage_generation from steerarco.dependency_resources
        where resource_id=%s or resource_id in (select dependency_id from steerarco.resource_dependencies where resource_id=%s)''', (blob, blob))


def expire(env, resources):
    sqlrun(env, "update steerarco.dependency_resources set retain_until=now()-interval '1 minute' where resource_id=any(%s::uuid[])", (resources,))


def test_garbage_collection_reclaims_only_unprotected_expired_resources(env):
    ids, store = env['ids'], env['store']
    _, _, ob = prepared(env)
    pinned = [r['resource_id'] for r in rows(env, 'select resource_id from steerarco.dependency_pins where obligation_id=%s and active', (ob['obligation_id'],))]
    assert len(pinned) == 4
    orphan = store.register_bytes(ids['tenant'], b'abandoned staging bytes')
    fresh = store.register_bytes(ids['tenant'], b'fresh staging bytes')
    staged = allocated(env)
    orphaned = closure(env, orphan['blob_id'])
    reclaimable = sum(int(r['byte_length']) + (28 if r['kind'] == 'BLOB' else 0) for r in orphaned)
    expire(env, [r['resource_id'] for r in orphaned] + pinned)
    # The BLOB goes first; its key, metadata and decoder become eligible after it.
    for _ in range(2):
        collect_garbage(env['janitor'])
        run_janitor(store.root, env['janitor'], once=True)
    assert {r['state'] for r in closure(env, orphan['blob_id'])} == {'DELETED'}
    assert not any(store._path(ids['tenant'], r['storage_generation']).exists() for r in orphaned)
    assert {r['state'] for r in rows(env, 'select state from steerarco.dependency_resources where resource_id=any(%s::uuid[])', (pinned,))} == {'LIVE'}
    assert store.read(ids['tenant'], fresh['blob_id']) == b'fresh staging bytes'
    # Audit finding I02: completed deletions return their bytes to the quota.
    assert allocated(env) == staged - reclaimable
    assert collect_garbage(env['janitor']) == 0


def test_refused_registration_leaves_no_orphaned_files(env):
    # Audit finding I07: STORAGE_QUOTA_EXCEEDED left four unregistered files that
    # no janitor job could ever find.
    ids, store = env['ids'], env['store']
    store.register_bytes(ids['tenant'], b'ensure tenant directory')
    tenant_dir = store.root / ids['tenant']
    before = sorted(p.name for p in tenant_dir.iterdir())
    sqlrun(env, 'update steerarco.storage_quotas set approved=allocated+10 where tenant_id=%s', (ids['tenant'],))
    try:
        with pytest.raises(psycopg.Error, match='STORAGE_QUOTA_EXCEEDED'):
            store.register_bytes(ids['tenant'], b'x' * 4096)
    finally:
        sqlrun(env, 'update steerarco.storage_quotas set approved=67108864 where tenant_id=%s', (ids['tenant'],))
    assert sorted(p.name for p in tenant_dir.iterdir()) == before


def test_only_the_janitor_may_list_collection_candidates(env):
    with psycopg.connect(env['api']) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute('select * from steerarco.garbage_collection_candidates(10)')
