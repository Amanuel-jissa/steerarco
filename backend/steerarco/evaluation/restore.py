"""Offline, supervised SIMULATOR restore tools. There is no unfence command.

This export is diagnostic evidence on the same host, not a production journal.
Neither a successful restore nor known-dead local workers establishes that all
effects, restrictions, credentials or other mutators have been accounted for.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

TABLES = ('tenants', 'policy_versions', 'memberships', 'workflow_role_grants',
          'workflow_revocations', 'roots', 'scopes', 'tenant_quotas', 'budgets',
          'financial_limits', 'financial_windows', 'payment_account_state',
          'operations', 'attempts', 'financial_reservations', 'connected_agents')


def private_evidence(path, value):
    path = Path(path)
    raw = (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)
    return hashlib.sha256(raw).hexdigest()


def require_unfenced(directory):
    # lexists also refuses a broken marker symlink.
    if os.path.lexists(Path(directory) / 'RESTORE_FENCED'):
        raise RuntimeError('RESTORE_FENCED: offline investigation required; no automatic resume')


def configuration(directory):
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text())
    if manifest.get('profile') != 'SIMULATOR' or not re.fullmatch(r'evaluation_[0-9a-f]{12}', manifest['database']):
        raise ValueError('Only an owned disposable evaluation database is supported')
    suffix = manifest['database'].removeprefix('evaluation_')
    configs = {role: json.loads((directory / (role + '.json')).read_text()) for role in ('api', 'authority', 'broker')}
    dsns = {role: config['database_url'] for role, config in configs.items()}
    dsns['writer'] = configs['broker']['writer_database_url']
    for role, dsn in dsns.items():
        options = conninfo_to_dict(dsn)
        if (options.get('dbname') != manifest['database'] or options.get('user') != f'eval_{role}_{suffix}'
                or options.get('host') not in ('localhost', '127.0.0.1', '::1')):
            raise ValueError('Configuration does not identify the owned local evaluation')
    return manifest, dsns


def owner_dsn(admin, name):
    options = conninfo_to_dict(admin)
    if options.get('host') not in ('localhost', '127.0.0.1', '::1') or not re.fullmatch(r'evaluation_(?:restored_)?[0-9a-f]{12}', name):
        raise ValueError('Disposable local evaluation database required')
    return make_conninfo(**{**options, 'dbname': name})


def capture(admin, directory, output):
    manifest, _ = configuration(directory)
    value = {'schema_version': 'steerarco.evaluation_restore/1', 'profile': 'SIMULATOR',
             'source_database': manifest['database'], 'tenant_id': manifest['tenant_id'],
             'independent_production_journal': False, 'tables': {}}
    with psycopg.connect(owner_dsn(admin, manifest['database'])) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for table in TABLES:
            value['tables'][table] = [row[0] for row in conn.execute(sql.SQL(
                'SELECT to_jsonb(t) FROM steerarco.{} t WHERE tenant_id=%s ORDER BY to_jsonb(t)::text'
            ).format(sql.Identifier(table)), (manifest['tenant_id'],))]
    return private_evidence(output, value)


def fence_configuration(directory, reason='Supervised evaluation restore; history is incomplete'):
    configuration(directory)
    return private_evidence(Path(directory) / 'RESTORE_FENCED', {'reason': reason, 'writes': 'FENCED'})


def revoke_logins(admin, directory):
    manifest, dsns = configuration(directory)
    # The original private files remain evidence; both new connections and any
    # already-open sessions using exactly these four owned logins are disabled.
    if not os.path.lexists(Path(directory) / 'RESTORE_FENCED'):
        raise ValueError('Fence local startup before revoking old logins')
    logins = [conninfo_to_dict(dsn)['user'] for dsn in dsns.values()]
    with psycopg.connect(owner_dsn(admin, manifest['database']), autocommit=True) as conn:
        for role, login in zip(dsns, logins):
            conn.execute(sql.SQL('ALTER ROLE {} NOLOGIN PASSWORD NULL').format(sql.Identifier(login)))
            conn.execute(sql.SQL('REVOKE {} FROM {}').format(sql.Identifier('steerarco_' + role), sql.Identifier(login)))
        conn.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename=ANY(%s) AND pid<>pg_backend_pid()', (logins,))
    return {'revoked_owned_logins': logins, 'writes': 'FENCED'}


def worker_identity(pid):
    """Record Linux PID plus start time, so PID reuse cannot stand in for a worker."""
    raw = Path(f'/proc/{int(pid)}/stat').read_text()
    fields = raw[raw.rfind(')') + 2:].split()
    return {'pid': int(pid), 'start_ticks': fields[19], 'state': fields[0]}


def worker_stopped(record):
    try: current = worker_identity(record['pid'])
    except FileNotFoundError: return True
    return current['start_ticks'] != record['start_ticks'] or current['state'] == 'Z'


def apply_restrictions(admin, restored_name, evidence):
    """Apply a known subset of restrictions; ALWAYS keep the whole tenant fenced.

    Absent objects and accounting conflicts are recorded, never invented or
    released. The unmodified original database and provider ledger are needed
    for investigation. This deliberately cannot certify restoration or resume.
    """
    raw = Path(evidence).read_bytes(); snapshot = json.loads(raw)
    if snapshot.get('schema_version') != 'steerarco.evaluation_restore/1' or snapshot.get('profile') != 'SIMULATOR':
        raise ValueError('Unsupported restore evidence')
    if not re.fullmatch(r'evaluation_restored_[0-9a-f]{12}', restored_name) or restored_name == snapshot['source_database']:
        raise ValueError('Use a NEW restored evaluation database')
    tenant = snapshot['tenant_id']; unresolved = []
    # Commit the fence first. A malformed/incomplete export or failed narrowing
    # must not roll it back along with the attempted reconstruction.
    with psycopg.connect(owner_dsn(admin, restored_name)) as conn:
        conn.execute('SELECT 1 FROM steerarco.tenants WHERE tenant_id=%s FOR UPDATE', (tenant,))
        conn.execute('INSERT INTO steerarco.evaluation_restore_fences(tenant_id,evidence_digest,reason) VALUES(%s,%s,%s)',
                     (tenant, hashlib.sha256(raw).hexdigest(), 'Incomplete effect and authority history after backup restore'))
        conn.execute('UPDATE steerarco.tenants SET stopped=true WHERE tenant_id=%s', (tenant,))
        conn.execute("UPDATE steerarco.roots SET lifecycle='STOP_REQUESTED' WHERE tenant_id=%s AND lifecycle<>'QUIESCENT'", (tenant,))
        conn.execute('UPDATE steerarco.payment_account_state SET stopped=true,quarantined=true,revision=revision+1 WHERE tenant_id=%s', (tenant,))
    tables = snapshot['tables']
    with psycopg.connect(owner_dsn(admin, restored_name)) as conn:
        for table, keys in (('memberships', ('principal_id', 'role')), ('workflow_role_grants', ('principal_id', 'capability')), ('scopes', ('scope_id',))):
            for row in tables[table]:
                if row['revoked_at'] is None: continue
                predicates = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in keys)
                result = conn.execute(sql.SQL('UPDATE steerarco.{} SET revoked_at=coalesce(revoked_at,%s) WHERE tenant_id=%s AND ').format(sql.Identifier(table)) + predicates,
                                      [row['revoked_at'], tenant, *[row[k] for k in keys]])
                if not result.rowcount: unresolved.append(table + ': missing revoked object')
        for row in tables['workflow_revocations']:
            result = conn.execute('INSERT INTO steerarco.workflow_revocations SELECT %s,%s,%s,%s,%s WHERE EXISTS(SELECT FROM steerarco.workflow_versions WHERE tenant_id=%s AND digest=%s) ON CONFLICT DO NOTHING',
                                  (tenant, row['digest'], row['actor_id'], row['reason'], row['revoked_at'], tenant, row['digest']))
            if not result.rowcount: unresolved.append('workflow revocation already present or version absent')
        for table, keys, ceiling, used in (
            ('tenant_quotas', ('dimension',), 'approved', 'spent+held'),
            ('budgets', ('scope_id', 'dimension'), 'approved', 'spent+held'),
            ('financial_windows', ('dimension_key', 'currency', 'window_id'), 'approved', 'spent+held'),
            ('financial_limits', ('dimension_key', 'currency'), 'liability_ceiling', 'liability')):
            for row in tables[table]:
                predicates = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in keys)
                result = conn.execute(sql.SQL('UPDATE steerarco.{} SET {}=least({},%s) WHERE tenant_id=%s AND ').format(sql.Identifier(table), sql.Identifier(ceiling), sql.Identifier(ceiling)) + predicates + sql.SQL(' AND ' + used + '<=%s'),
                                      [row[ceiling], tenant, *[row[k] for k in keys], row[ceiling]])
                if not result.rowcount: unresolved.append(table + ': absent object or cut conflicts with restored accounting')
        # Revoke every restored agent bearer and pending pairing; old authority
        # cookies are in-memory and disappear with the terminated old server.
        conn.execute("UPDATE steerarco.connected_agents SET status='REVOKED',token_hash=NULL,revision=revision+1 WHERE tenant_id=%s", (tenant,))
        conn.execute("UPDATE steerarco.agent_enrollments SET expires_at=least(expires_at,clock_timestamp()),revision=revision+1 WHERE tenant_id=%s", (tenant,))
        conn.execute("INSERT INTO steerarco.agent_enrollment_events(tenant_id,kind) VALUES(%s,'EVALUATION_RESTORE_REVOKED_ALL')", (tenant,))
    return {'writes': 'FENCED', 'authority_reconstructed': False, 'effects_reconstructed': False,
            'unresolved_restrictions': unresolved, 'automatic_resume': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('capture', 'fence', 'revoke-logins', 'apply-restrictions'))
    parser.add_argument('--directory', type=Path); parser.add_argument('--evidence', type=Path)
    parser.add_argument('--restored-database')
    args = parser.parse_args(); admin = os.environ.get('STEERARCO_TEST_ADMIN_DSN')
    if args.command == 'capture': result = capture(admin, args.directory, args.evidence)
    elif args.command == 'fence': result = fence_configuration(args.directory)
    elif args.command == 'revoke-logins': result = revoke_logins(admin, args.directory)
    else: result = apply_restrictions(admin, args.restored_database, args.evidence)
    print(json.dumps(result, indent=2))


if __name__ == '__main__': main()
