"""Short PostgreSQL transactions. Network/provider calls must occur after return.

Runtime callers use process-specific restricted DSNs. Authenticated identities are
supplied only by the API/broker, never by an untrusted request body. Fixture seed
requires a separate administrative connection and refuses non-local mode.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterator
from uuid import UUID, uuid5, NAMESPACE_DNS

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

DIMENSIONS = ('read_calls', 'write_ops', 'send_ops', 'attempt_calls', 'app_egress_bytes')


class KernelError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def wire(value: Any) -> Any:
    """Durable bigint quantities never become JSON/JavaScript numbers."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, Decimal, UUID)):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: wire(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [wire(v) for v in value]
    return value


def fixture_ids(tenant: str = 'a') -> dict[str, str]:
    if tenant not in ('a', 'b'):
        raise ValueError('Only local fixture tenants a and b exist')
    ids = {kind: str(uuid5(NAMESPACE_DNS, f'steerarco.fixture:{tenant}:{kind}'))
           for kind in ('tenant', 'human', 'agent', 'service')}
    for kind, label in [('client','client'),('contact','contact'),('invoice','invoice-version'),('connector','connector')]:
        ids[kind] = str(uuid5(UUID(ids['tenant']), label))
    return ids


class Database:
    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or os.environ['DATABASE_URL']

    def startup_check(self) -> dict[str, str]:
        """Fail closed before workers acquire attempts; no startup repair or resend."""
        before = datetime.now(timezone.utc)
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            info = conn.execute("SELECT current_setting('server_version_num') AS version, current_setting('fsync') AS fsync, current_setting('synchronous_commit') AS synchronous_commit, clock_timestamp() AS server_time").fetchone()
            installed = {r['version'] for r in conn.execute('SELECT version FROM steerarco.schema_migrations')}
        after = datetime.now(timezone.utc)
        if not 180000 <= int(info['version']) < 190000 or info['fsync'] != 'on' or info['synchronous_commit'] not in ('on', 'remote_apply'):
            raise KernelError('AUTHORITY_UNAVAILABLE')
        if not {'002_kernel','003_recovery','004_kernel_hardening','005_read_projections','006_contract_digests','007_binding_pins','008_recovery_sequencing','009_fixed_execution','010_api_command_identity','011_cancel_recovery_choice','012_security_search_path','013_validation_ready_guard','014_domain_packages','015_delegated_documents','016_service_connections','017_agent_enrollment','018_scope_rules','019_connected_execution','020_live_authentication','021_execution_history','022_settlement_storage_hardening','023_operator_proposal_list','024_dispatch_permits'} <= installed:
            raise KernelError('SCHEMA_VERSION_MISMATCH')
        if not before.timestamp()-2 <= info['server_time'].timestamp() <= after.timestamp()+2:
            raise KernelError('CLOCK_SKEW')
        if '029_authority_boundary' not in installed:
            raise KernelError('SCHEMA_VERSION_MISMATCH')
        return wire(info)

    @contextmanager
    def connection(self, tenant_id: str, principal_id: str) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("SELECT set_config('steerarco.tenant_id', %s, true), set_config('steerarco.principal_id', %s, true)",
                         (str(tenant_id), str(principal_id)))
            conn.execute('SET LOCAL statement_timeout = 15000')
            yield conn

    transaction = connection

    def require_authority(self, identity):
        """Check the independent login before credential access or provider I/O."""
        try:
            with self.connection(identity['tenant_id'], identity['principal_id']) as conn:
                conn.execute('SELECT steerarco.require_authority()')
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc

    def require_process_role(self, role):
        if role not in ('api', 'authority', 'broker'):
            raise ValueError('Unsupported process role')
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute("""SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,
                pg_has_role(session_user,'steerarco_api','member'),
                pg_has_role(session_user,'steerarco_authority','member'),
                pg_has_role(session_user,'steerarco_broker','member')
                FROM pg_roles WHERE rolname=session_user""").fetchone()
        api, authority, broker = row[4:]
        allowed = {'api': api and not authority and not broker,
                   'authority': authority and not broker,
                   'broker': broker and not authority and not api}[role]
        if any(row[:4]) or not allowed:
            raise KernelError('PROCESS_ROLE_MISMATCH')

    def command(self, tenant_id: str, principal_id: str, route: str,
                command_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with self.connection(tenant_id, principal_id) as conn:
                row = conn.execute('SELECT steerarco.kernel_command(%s,%s,%s) AS result',
                                   (route, command_key, Jsonb(payload))).fetchone()
                return wire(row['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.NumericValueOutOfRange,
                psycopg.errors.InvalidTextRepresentation, psycopg.errors.NotNullViolation) as exc:
            raise KernelError('INVALID_SCHEMA') from exc
        except (psycopg.errors.ForeignKeyViolation, psycopg.errors.InsufficientPrivilege) as exc:
            raise KernelError('NOT_FOUND' if isinstance(exc, psycopg.errors.ForeignKeyViolation) else 'POLICY_DENIED') from exc
        except psycopg.errors.UniqueViolation as exc:
            raise KernelError('STATE_CONFLICT') from exc

    def recovery(self, tenant_id: str, principal_id: str, route: str,
                 command_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self.connection(tenant_id, principal_id) as conn:
            row = conn.execute('SELECT steerarco.recovery_command(%s,%s,%s) AS result',
                               (route, command_key, Jsonb(payload))).fetchone()
            return wire(row['result'])

    def check_api_command(self, tenant_id: str, principal_id: str, route: str,
                          key: str, wire_digest: str, result: dict | None = None) -> dict | None:
        try:
            with self.connection(tenant_id, principal_id) as conn:
                row = conn.execute('SELECT steerarco.record_api_request(%s,%s,%s,%s) AS result',
                                   (route, key, wire_digest, Jsonb(result) if result is not None else None)).fetchone()
                return wire(row['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc

    def pending_outbox(self, tenant_id: str, principal_id: str, batch_size: int = 100) -> list[dict]:
        with self.connection(tenant_id, principal_id) as conn:
            return wire(conn.execute('SELECT steerarco.pending_outbox(%s) AS result', (batch_size,)).fetchone()['result'])

    def acknowledge_outbox(self, tenant_id: str, principal_id: str, event_id: str) -> None:
        with self.connection(tenant_id, principal_id) as conn:
            conn.execute('SELECT steerarco.acknowledge_outbox(%s)', (event_id,))

    def read_index(self, tenant_id: str, principal_id: str, kind: str,
                   entity_id: str | None = None) -> list[dict]:
        """Small authenticated indexes; list/lookup never materializes tenant history."""
        queries = {
            'roots': 'SELECT root_id,lifecycle,outcome,current_revision FROM steerarco.roots ORDER BY root_id',
            'clients': 'SELECT client_id FROM steerarco.clients',
            'operation': 'SELECT root_id FROM steerarco.operations WHERE operation_id=%s',
            'review': '''SELECT o.root_id FROM steerarco.review_challenges r
                JOIN steerarco.operations o USING(tenant_id,operation_id) WHERE r.review_id=%s''',
            'eligible_operations': '''SELECT operation_id,state,replay_requested FROM steerarco.operations
                WHERE state IN ('ATTEMPT_STARTED','DISPATCH_COMMITTED')
                OR (state='OUTCOME_UNKNOWN' AND replay_requested) ORDER BY root_id,operation_id''',
            # Connected attempts whose lease expired at least `entity_id` seconds
            # ago. Only the kernel 'recover' route changes their state.
            'expired_connected_leases': '''SELECT operation_id,fence FROM steerarco.operations
                WHERE state='ATTEMPT_STARTED' AND manifest->>'schema_version'='steerarco.connected_action/1'
                AND lease_expires_at <= clock_timestamp() - make_interval(secs => %s::double precision)
                ORDER BY lease_expires_at,operation_id LIMIT 100''',
        }
        if kind not in queries:
            raise ValueError('Unsupported read index')
        with self.connection(tenant_id, principal_id) as conn:
            if not conn.execute('SELECT steerarco.can_read() AS allowed').fetchone()['allowed']:
                raise KernelError('POLICY_DENIED')
            parameterized = kind in ('operation', 'review', 'expired_connected_leases')
            return wire(conn.execute(queries[kind], (entity_id,) if parameterized else ()).fetchall())

    def scope_anchors(self, tenant_id: str, principal_id: str) -> list[dict]:
        """Opaque client/contact anchor IDs for task envelopes (see migration 023)."""
        try:
            with self.connection(tenant_id, principal_id) as conn:
                return wire(conn.execute('SELECT steerarco.agent_scope_anchors() AS result').fetchone()['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc

    def snapshot(self, tenant_id: str, principal_id: str, root_id: str | None = None) -> dict[str, Any]:
        """Single repeatable read snapshot; no UI inference from partial event streams."""
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute("SELECT set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",
                         (str(tenant_id), str(principal_id)))
            if not conn.execute('SELECT steerarco.can_read() AS allowed').fetchone()['allowed']:
                raise KernelError('POLICY_DENIED')
            # Row policies also recheck current membership and root/client scope.
            from .domains import legacy_projection_queries
            result: dict[str, Any] = {}
            queries = {
                'roots': '''SELECT r.*,c.body AS contract,c.digest AS contract_digest FROM steerarco.roots r JOIN steerarco.contract_revisions c USING(tenant_id,root_id) WHERE c.revision=r.current_revision''',
                'operations': 'SELECT * FROM steerarco.operations',
                'reviews': 'SELECT * FROM steerarco.review_challenges',
                'approvals': 'SELECT * FROM steerarco.approvals',
                'scopes': 'SELECT * FROM steerarco.scopes',
                'nodes': 'SELECT * FROM steerarco.node_executions',
                'semantic_manifests': 'SELECT * FROM steerarco.semantic_manifests',
                'validation_reports': 'SELECT * FROM steerarco.validation_reports',
                'budgets': 'SELECT * FROM steerarco.budgets',
                'tenant_quotas': 'SELECT * FROM steerarco.tenant_quotas',
                'attempts': 'SELECT * FROM steerarco.attempts',
                'events': 'SELECT * FROM steerarco.events ORDER BY root_id,sequence',
                'obligations': 'SELECT * FROM steerarco.obligations',
                'documents': 'SELECT * FROM steerarco.documents',
                'versions': 'SELECT * FROM steerarco.versions',
                'reservations': 'SELECT * FROM steerarco.reservations',
                'pins': 'SELECT * FROM steerarco.dependency_pins',
                'resources': 'SELECT * FROM steerarco.dependency_resources',
                'clients': 'SELECT * FROM steerarco.clients',
                'contacts': 'SELECT * FROM steerarco.contacts',
                **legacy_projection_queries(),
                'receipts': 'SELECT * FROM steerarco.receipts',
                'evidence': 'SELECT body FROM steerarco.evidence WHERE invalidated_at IS NULL AND expires_at>clock_timestamp()',
            }
            for key, query in queries.items():
                parameters = ()
                if root_id is not None:
                    # Apply indexed scope predicates before RLS evaluates each row.
                    # RLS still independently enforces current tenant/entitlement.
                    column = None
                    if key in ('roots','operations','scopes','events','obligations','semantic_manifests'):
                        column, values = 'root_id', [str(root_id)]
                    elif key in ('reviews','approvals','attempts','receipts','nodes'):
                        column, values = 'operation_id', [o['operation_id'] for o in result['operations']]
                    elif key in ('budgets','reservations'):
                        column, values = 'scope_id', [s['scope_id'] for s in result['scopes']]
                    elif key in ('documents','versions'):
                        column, values = 'document_id', result['roots'][0]['contract']['scope']['document_ids']
                    elif key == 'validation_reports':
                        column, values = 'semantic_digest', [m['digest'] for m in result['semantic_manifests']]
                    elif key == 'pins':
                        opids=[o['operation_id'] for o in result['operations']]
                        obids=[o['obligation_id'] for o in result['obligations']]
                        query += ' WHERE operation_id=ANY(%s::uuid[]) OR obligation_id=ANY(%s::uuid[])'
                        parameters=(opids,obids)
                    elif key == 'resources':
                        values={p['resource_id'] for p in result['pins']}
                        values.update(v['blob_resource_id'] for v in result['versions'])
                        values.update(o['payload_resource_id'] for o in result['operations'])
                        for obligation in result['obligations']:
                            values.update((obligation['snapshot_resource_id'],obligation['key_resource_id']))
                        column, values = 'resource_id', sorted(v for v in values if v)
                    elif key == 'evidence':
                        ids=sorted({eid for o in result['operations'] for eid in o['manifest'].get('label',{}).get('provenance',[])})
                        query += ' AND evidence_id=ANY(%s::uuid[])'
                        parameters=(ids,)
                    if column:
                        cast='text[]' if column=='semantic_digest' else 'uuid[]'
                        query=f'SELECT * FROM ({query}) AS scoped WHERE {column}=ANY(%s::{cast})'
                        parameters=(values,)
                result[key] = wire(conn.execute(query,parameters).fetchall())
                if key=='roots' and root_id is not None and not result[key]:
                    raise KernelError('NOT_FOUND')
            result['evidence'] = [row['body'] for row in result['evidence']]
            if root_id is not None:
                result['roots'] = [r for r in result['roots'] if r['root_id'] == str(root_id)]
                if not result['roots']:
                    raise KernelError('NOT_FOUND')
                opids = {r['operation_id'] for r in result['operations'] if r['root_id'] == str(root_id)}
                scopeids = {r['scope_id'] for r in result['scopes'] if r['root_id'] == str(root_id)}
                for key in ('operations', 'events', 'obligations', 'scopes'):
                    result[key] = [r for r in result[key] if r['root_id'] == str(root_id)]
                for key in ('reviews', 'approvals', 'attempts', 'receipts', 'nodes'):
                    result[key] = [r for r in result[key] if r['operation_id'] in opids]
                for key in ('budgets', 'reservations'):
                    result[key] = [r for r in result[key] if r['scope_id'] in scopeids]
            result['server_time'] = wire(conn.execute('SELECT clock_timestamp() AS ts').fetchone()['ts'])
            result['as_of_seq'] = str(max((int(r['sequence']) for r in result['events']), default=0))
            return result

    @staticmethod
    def seed_fixture(admin_dsn: str) -> dict[str, dict[str, str]]:
        return seed_fixture(admin_dsn)


def seed_fixture(admin_dsn: str) -> dict[str, dict[str, str]]:
    if os.environ.get('STEERARCO_MODE') != 'local-fixture':
        raise RuntimeError('Fixture seed is prohibited outside explicit fixture mode')
    identities = {name: fixture_ids(name) for name in ('a', 'b')}
    with psycopg.connect(admin_dsn) as conn:
        for name, ids in identities.items():
            t = ids['tenant']
            conn.execute("INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1) ON CONFLICT DO NOTHING", (t,))
            conn.execute("INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,now()) ON CONFLICT DO NOTHING", (t,Jsonb({'mode':'fixture','live_connectors':False,'docs':True,'send':True}),hashlib.sha256(b'fixture policy v1').hexdigest()))
            for kind, role in [('human','owner'),('agent','agent'),('service','service')]:
                conn.execute("INSERT INTO steerarco.memberships VALUES(%s,%s,%s,%s,%s,1,NULL) ON CONFLICT DO NOTHING", (t,ids[kind],kind.upper(),role,Jsonb({'fixture_only':True,'docs':True,'send':True,'client_ids':[ids['client']]})))
            for dim in DIMENSIONS:
                conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(t,dim,10**12))
            conn.execute('INSERT INTO steerarco.connector_configs VALUES(%s,%s,1,%s,%s,%s,%s,true) ON CONFLICT DO NOTHING',
                         (t,ids['connector'],hashlib.sha256(b'{"profile":"qualified_fake","provider":"fixture-v1"}').hexdigest(),hashlib.sha256(b'fake-adapter-v1').hexdigest(),Jsonb({'safe_ambiguity_replay':True,'window_seconds':'86400','profile':'QUALIFIED_FAKE_ONLY'}),'fixture://broker-token'))
            conn.execute('INSERT INTO steerarco.connector_configs VALUES(%s,%s,2,%s,%s,%s,%s,true) ON CONFLICT DO NOTHING',
                         (t,ids['connector'],hashlib.sha256(b'{"profile":"conservative_fake","provider":"fixture-v1"}').hexdigest(),hashlib.sha256(b'fake-adapter-v1').hexdigest(),Jsonb({'safe_ambiguity_replay':False,'window_seconds':'0','profile':'CONSERVATIVE_FAKE_ONLY'}),'fixture://broker-token'))
            # Administrative local fixture setup invokes trusted package hooks.
            # No HTTP/agent-controlled name or package can grant entitlements.
            from .domains import resolve
            resolve('invoice').seed_resources(conn, t, ids, name)
            for package_name in ('internal_report',):
                resources = resolve(package_name).seed_resources(conn, t)
                conn.execute("""UPDATE steerarco.memberships SET
                    entitlement=jsonb_set(entitlement,'{client_ids}',
                      (entitlement->'client_ids') || to_jsonb(%s::text)),revision=revision+1
                    WHERE tenant_id=%s AND principal_id=ANY(%s::uuid[])
                      AND entitlement->>'fixture_only'='true' AND revoked_at IS NULL
                      AND NOT (entitlement->'client_ids' ? %s)""",
                    (resources['client_id'], t, [ids[k] for k in ('human', 'agent', 'service')], resources['client_id']))
    return identities
