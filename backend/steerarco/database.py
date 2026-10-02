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

    @contextmanager
    def connection(self, tenant_id: str, principal_id: str) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("SELECT set_config('steerarco.tenant_id', %s, true), set_config('steerarco.principal_id', %s, true)",
                         (str(tenant_id), str(principal_id)))
            conn.execute('SET LOCAL statement_timeout = 15000')
            yield conn

    transaction = connection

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

    def snapshot(self, tenant_id: str, principal_id: str, root_id: str | None = None) -> dict[str, Any]:
        """Single repeatable read snapshot; no UI inference from partial event streams."""
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute("SELECT set_config('steerarco.tenant_id',%s,true),set_config('steerarco.principal_id',%s,true)",
                         (str(tenant_id), str(principal_id)))
            if not conn.execute('SELECT steerarco.can_read() AS allowed').fetchone()['allowed']:
                raise KernelError('POLICY_DENIED')
            # Row policies also recheck current membership and root/client scope.
            result: dict[str, Any] = {}
            queries = {
                'roots': '''SELECT r.*,c.body AS contract,c.digest AS contract_digest FROM steerarco.roots r JOIN steerarco.contract_revisions c USING(tenant_id,root_id) WHERE c.revision=r.current_revision''',
                'operations': 'SELECT * FROM steerarco.operations',
                'reviews': 'SELECT * FROM steerarco.review_challenges',
                'approvals': 'SELECT * FROM steerarco.approvals',
                'scopes': 'SELECT * FROM steerarco.scopes',
                'budgets': 'SELECT * FROM steerarco.budgets',
                'tenant_quotas': 'SELECT * FROM steerarco.tenant_quotas',
                'attempts': 'SELECT * FROM steerarco.attempts',
                'events': 'SELECT * FROM steerarco.events ORDER BY root_id,sequence',
                'obligations': 'SELECT * FROM steerarco.obligations',
                'documents': 'SELECT * FROM steerarco.documents',
                'versions': 'SELECT * FROM steerarco.versions',
                'resources': 'SELECT * FROM steerarco.dependency_resources',
                'reservations': 'SELECT * FROM steerarco.reservations',
                'pins': 'SELECT * FROM steerarco.dependency_pins',
                'clients': 'SELECT * FROM steerarco.clients',
                'contacts': 'SELECT * FROM steerarco.contacts',
                'invoices': 'SELECT * FROM steerarco.invoice_versions',
                'invoice_pointers': 'SELECT * FROM steerarco.current_invoice_pointer',
                'receipts': 'SELECT * FROM steerarco.receipts',
            }
            for key, query in queries.items():
                result[key] = wire(conn.execute(query).fetchall())
            if root_id is not None:
                result['roots'] = [r for r in result['roots'] if r['root_id'] == str(root_id)]
                if not result['roots']:
                    raise KernelError('NOT_FOUND')
                opids = {r['operation_id'] for r in result['operations'] if r['root_id'] == str(root_id)}
                scopeids = {r['scope_id'] for r in result['scopes'] if r['root_id'] == str(root_id)}
                for key in ('operations', 'events', 'obligations', 'scopes'):
                    result[key] = [r for r in result[key] if r['root_id'] == str(root_id)]
                for key in ('reviews', 'approvals', 'attempts', 'receipts'):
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
            conn.execute('INSERT INTO steerarco.clients VALUES(%s,%s,%s,1) ON CONFLICT DO NOTHING',(t,ids['client'],'Example Client '+name.upper()))
            conn.execute('INSERT INTO steerarco.contacts VALUES(%s,%s,%s,%s,1) ON CONFLICT DO NOTHING',(t,ids['client'],ids['contact'],f'billing-{name}@example.test'))
            conn.execute('INSERT INTO steerarco.invoice_versions VALUES(%s,%s,%s,%s,%s,%s,now(),true) ON CONFLICT DO NOTHING',(t,ids['client'],ids['invoice'],ids['invoice'],Jsonb({'invoice_number':f'INV-{name.upper()}-001','currency':'USD','amount_minor':'12500','client_name':'Example Client '+name.upper(),'description':'Synthetic October consulting'}),'fixture-v1'))
            conn.execute('INSERT INTO steerarco.current_invoice_pointer VALUES(%s,%s,%s,1,%s,true) ON CONFLICT DO NOTHING',(t,ids['client'],ids['invoice'],Jsonb({'client_id':ids['client'],'source':'synthetic-v1'})))
    return identities
