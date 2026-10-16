#!/usr/bin/env python3
"""Recover one existing self-hosted tenant from a trusted local operator host.

No provider execution, task approval, quota update, tenant creation or binding
replacement. PostgreSQL superuser access and stopped application services are
required. New Google login aliases require fresh signed identity verification
and explicit administrator confirmation; immutable old bindings are retained.
"""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
from uuid import UUID, uuid4
from urllib.parse import urlsplit, unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from psycopg import sql
from steerarco.contracts import strict_loads
from steerarco.database import DIMENSIONS, fixture_ids
from steerarco.services.connections import CredentialBox
from steerarco import live_settings

GOOGLE = runpy.run_path(str(ROOT / 'scripts/google-setup.py'))


class RecoveryError(ValueError):
    """Only fixed messages leave the administrator boundary."""


SNAPSHOT = """
SELECT jsonb_build_object(
 'tenants', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT * FROM steerarco.tenants ORDER BY tenant_id LIMIT 2) x),
 'memberships', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT * FROM steerarco.memberships ORDER BY tenant_id,principal_id,role LIMIT 101) x),
 'bindings', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT * FROM steerarco.oidc_identities ORDER BY issuer,subject LIMIT 101) x),
 'quotas', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT * FROM steerarco.tenant_quotas ORDER BY tenant_id,dimension LIMIT 11) x),
 'clients', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT * FROM steerarco.clients ORDER BY tenant_id,client_id LIMIT 101) x),
 'contacts', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT * FROM steerarco.contacts ORDER BY tenant_id,contact_id LIMIT 101) x),
 'policy', (SELECT coalesce(jsonb_agg(to_jsonb(p)), '[]') FROM
   steerarco.policy_versions p JOIN steerarco.tenants t
   ON p.tenant_id=t.tenant_id AND p.epoch=t.policy_epoch),
 'credentials', (SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]') FROM
   (SELECT tenant_id,connection_id,revision,ciphertext FROM
    steerarco.service_connection_versions ORDER BY tenant_id,connection_id,revision LIMIT 1001) x),
 'roots', (SELECT count(*) FROM steerarco.roots),
 'operations', (SELECT count(*) FROM steerarco.operations)
)
""".strip()


def checked_run(arguments, *, data=None, output=None, timeout=30):
    try:
        result = subprocess.run(arguments, input=data, stdout=output or subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, check=False)
        if result.returncode:
            if b'RECOVERY_STATE_CHANGED' in (result.stderr or b''):
                raise RecoveryError('RECOVERY_STATE_CHANGED')
            raise RecoveryError('LOCAL_ADMIN_COMMAND_FAILED')
        return result.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RecoveryError('LOCAL_ADMIN_COMMAND_FAILED') from None


class LocalDatabase:
    def __init__(self, project):
        if not re.fullmatch(r'steerarco-live[a-z0-9_-]*', project):
            raise RecoveryError('INVALID_LIVE_PROJECT')
        self.project, self.container = project, project + '-postgres-1'

    def check_host(self):
        labels = json.loads(checked_run(['docker', 'inspect', '--format',
                                        '{{json .Config.Labels}}', self.container]))
        if (labels.get('com.docker.compose.project') != self.project
                or labels.get('com.docker.compose.service') != 'postgres'):
            raise RecoveryError('WRONG_DATABASE_CONTAINER')
        services = checked_run(['docker', 'ps', '--filter',
            'label=com.docker.compose.project=' + self.project,
            '--format', '{{.Label "com.docker.compose.service"}}']).decode().splitlines()
        if not services or any(service != 'postgres' for service in services):
            raise RecoveryError('STOP_APPLICATION_SERVICES_BEFORE_RECOVERY')
        if self.query('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').strip() != b't':
            raise RecoveryError('LOCAL_DATABASE_ADMIN_REQUIRED')

    def query(self, statement):
        if not isinstance(statement, str):
            statement = statement.as_string()
        return checked_run(['docker', 'exec', '-i', '-u', 'postgres', self.container,
            'psql', '-X', '-q', '-A', '-t', '-U', 'postgres', '-d', 'steerarco_live',
            '-v', 'ON_ERROR_STOP=1'], data=('SET statement_timeout=10000;\n' + statement + '\n').encode())

    def snapshot(self):
        raw = self.query("SELECT jsonb_build_object('state',s.value,'fingerprint',"
            "encode(sha256(convert_to(s.value::text,'UTF8')),'hex')) FROM ("
            + SNAPSHOT + ') s(value);')
        if len(raw) > 16 * 1024 * 1024:
            raise RecoveryError('RECOVERY_SNAPSHOT_LIMIT')
        result = strict_loads(raw, allow_numbers=True)
        return {**result['state'], '_fingerprint': result['fingerprint']}

    def assert_unchanged(self, before, binding=None):
        # Compare server-generated metadata fingerprints under the migration lock.
        # Historical ciphertext is never embedded in SQL/error/log text.
        # A conditional failure rolls back; a lost response is never retried.
        fingerprint = before.get('_fingerprint', '')
        if not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
            raise RecoveryError('RECOVERY_FINGERPRINT_REQUIRED')
        expected = sql.Literal(fingerprint).as_string()
        commands = [
            'BEGIN ISOLATION LEVEL SERIALIZABLE;',
            'SELECT pg_advisory_xact_lock(709438281);',
            f"SELECT steerarco.fail('RECOVERY_STATE_CHANGED') WHERE encode(sha256(convert_to(({SNAPSHOT})::text,'UTF8')),'hex') IS DISTINCT FROM {expected};",
        ]
        if binding:
            commands.append(sql.SQL('INSERT INTO steerarco.oidc_identities '
                '(issuer,subject,tenant_id,principal_id,display_name) VALUES ({},{},{}::uuid,{}::uuid,{});')
                .format(*(sql.Literal(binding[k]) for k in
                    ('issuer', 'subject', 'tenant_id', 'principal_id', 'display_name'))).as_string())
        commands += ['COMMIT;']
        self.query('\n'.join(commands))

    def backup(self, target):
        with target.open('xb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            checked_run(['docker', 'exec', '-u', 'postgres', self.container,
                'pg_dump', '-U', 'postgres', '-d', 'steerarco_live', '-Fc'], output=stream, timeout=120)
            stream.flush()
            os.fsync(stream.fileno())
        with target.open('rb') as stream:
            if stream.read(5) != b'PGDMP':
                raise RecoveryError('DATABASE_BACKUP_INVALID')

    def sync_admin_password(self, password):
        # psql encrypts the password before ALTER ROLE. No plaintext SQL, argv,
        # docker environment flag or returned diagnostic contains the secret.
        checked_run(['docker', 'exec', '-i', '-u', 'postgres', self.container,
            'psql', '-X', '-q', '-U', 'postgres', '-d', 'steerarco_live',
            '-v', 'ON_ERROR_STOP=1', '-c', r'\password postgres'],
            data=(password + '\n' + password + '\n').encode())
        result = checked_run(['docker', 'exec', '-i', '-u', 'postgres', self.container,
            'sh', '-c', 'IFS= read -r STEERARCO_REPAIR_PASSWORD; '
            'export PGPASSWORD="$STEERARCO_REPAIR_PASSWORD"; '
            'exec psql -X -q -w -h 127.0.0.1 -U postgres -d steerarco_live -A -t -c "SELECT 1"'],
            data=(password + '\n').encode())
        if result.strip() != b'1':
            raise RecoveryError('ADMIN_PASSWORD_VERIFICATION_FAILED')

    def retained_keys(self):
        for service in ('api', 'connected-broker'):
            try:
                raw = checked_run(['docker', 'inspect', '--format',
                    '{{json .Config.Env}}', self.project + '-' + service + '-1'])
                values = dict(item.split('=', 1) for item in json.loads(raw) if '=' in item)
                if values.get('STEERARCO_CONNECTION_KEY'):
                    yield values['STEERARCO_CONNECTION_KEY']
            except RecoveryError:
                continue


def read_bundle(root):
    names = ('operator-config.json', 'credentials.json', 'postgres.env', 'init.env',
             'api.env', 'broker.env', 'writer.env', 'janitor.env')
    raw = {name: GOOGLE['protected_read'](root/name, secret=name != 'operator-config.json')[0]
           for name in names}
    config = strict_loads(raw['operator-config.json'])
    expected = {'tenant_id', 'principal_id', 'issuer', 'subject', 'display_name', 'client_id',
                'client_name', 'contact_id', 'service_principal_id', 'quotas', 'live_connectors'}
    if not isinstance(config, dict) or set(config) != expected:
        raise RecoveryError('INVALID_OPERATOR_CONFIGURATION')
    credentials = strict_loads(raw['credentials.json'])
    environments = {name: GOOGLE['read_environment'](raw[name])
                    for name in names if name.endswith('.env')}
    return raw, config, credentials, environments


def saved_admin_password(credentials, environments):
    password = credentials.get('postgres', '')
    dsn = urlsplit(environments['init.env'].get('STEERARCO_ADMIN_DATABASE_URL', ''))
    if (not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', password)
            or environments['postgres.env'].get('POSTGRES_PASSWORD') != password
            or unquote(dsn.password or '') != password
            or dsn.scheme not in ('postgres', 'postgresql') or dsn.hostname != 'postgres'
            or dsn.username != 'postgres' or dsn.path != '/steerarco_live'):
        raise RecoveryError('SAVED_ADMIN_CREDENTIALS_MUST_AGREE')
    return password


def recovery_config(snapshot, supplied):
    if len(snapshot['tenants']) != 1:
        raise RecoveryError('RECOVERY_REQUIRES_ONE_UNAMBIGUOUS_TENANT')
    tenant = str(UUID(snapshot['tenants'][0]['tenant_id']))
    if tenant in {fixture_ids(name)['tenant'] for name in ('a', 'b')}:
        raise RecoveryError('FIXTURE_LIVE_DENIED')
    for name, maximum in (('memberships', 100), ('bindings', 100), ('clients', 100),
                          ('contacts', 100), ('credentials', 1000)):
        if len(snapshot[name]) > maximum:
            raise RecoveryError('RECOVERY_SNAPSHOT_LIMIT')
    active = [m for m in snapshot['memberships'] if m['tenant_id'] == tenant
              and m['revoked_at'] is None and not m['entitlement'].get('fixture_only', False)]
    humans = [m for m in active if m['principal_kind'] == 'HUMAN' and m['role'] == 'owner']
    services = [m for m in active if m['principal_kind'] == 'SERVICE' and m['role'] == 'service']
    if len(humans) != 1 or len(services) != 1:
        raise RecoveryError('RECOVERY_REQUIRES_UNAMBIGUOUS_EXISTING_OWNER_AND_SERVICE')
    human, service = humans[0], services[0]
    clients = [c for c in snapshot['clients'] if c['tenant_id'] == tenant
               and c['client_id'] in human['entitlement'].get('client_ids', [])
               and c['client_id'] in service['entitlement'].get('client_ids', [])]
    if len(clients) != 1:
        raise RecoveryError('RECOVERY_SCOPE_AMBIGUOUS')
    client = clients[0]
    contacts = [c for c in snapshot['contacts'] if c['tenant_id'] == tenant
                and c['client_id'] == client['client_id'] and c['mailbox'] == '']
    if len(contacts) != 1 or len(snapshot['policy']) != 1:
        raise RecoveryError('RECOVERY_SCOPE_AMBIGUOUS')
    quotas = {q['dimension']: str(q['approved']) for q in snapshot['quotas'] if q['tenant_id'] == tenant}
    if set(quotas) != set(DIMENSIONS):
        raise RecoveryError('RECOVERY_QUOTAS_INVALID')
    if supplied.get('issuer') != GOOGLE['ISSUER'] or not supplied.get('subject'):
        raise RecoveryError('CONFIGURED_GOOGLE_IDENTITY_REQUIRED')
    live_connectors = snapshot['policy'][0]['body'].get('live_connectors', False)
    if type(live_connectors) is not bool:
        raise RecoveryError('RECOVERY_POLICY_INVALID')
    return {**supplied, 'tenant_id': tenant, 'principal_id': human['principal_id'],
            'service_principal_id': service['principal_id'], 'client_id': client['client_id'],
            'client_name': client['name'], 'contact_id': contacts[0]['contact_id'],
            'quotas': quotas, 'live_connectors': live_connectors}


def matching_binding(snapshot, config):
    matches = [b for b in snapshot['bindings'] if b['issuer'] == config['issuer'] and b['subject'] == config['subject']]
    if matches and any(b['tenant_id'] != config['tenant_id'] or b['principal_id'] != config['principal_id'] for b in matches):
        raise RecoveryError('GOOGLE_IDENTITY_ALREADY_BOUND_ELSEWHERE')
    return bool(matches)


def recover_key(snapshot, candidates):
    for key in candidates:
        try:
            box = CredentialBox(key)
            for record in snapshot['credentials']:
                box.open(record['tenant_id'], record['connection_id'], record['ciphertext'])
            return key
        except Exception:
            continue
    raise RecoveryError('ORIGINAL_CONNECTION_ENCRYPTION_KEY_REQUIRED')


def new_google_binding(config, api, *, prompt=input):
    print('This adds a Google login alias to the EXISTING human owner. Old bindings remain immutable.')
    print('Existing tenant:', config['tenant_id'])
    print('Existing human owner:', config['principal_id'])
    if prompt('Type ADD VERIFIED GOOGLE LOGIN to authorize this administrator change: ') != 'ADD VERIFIED GOOGLE LOGIN':
        raise RecoveryError('GOOGLE_LOGIN_ALIAS_NOT_AUTHORIZED')
    client_id, secret = GOOGLE['credentials'](api)
    state, verifier, nonce = (GOOGLE['secrets'].token_urlsafe(32) for _ in range(3))
    print('Opening Google. Select the SAME operator account verified during your completed Google setup.')
    code = GOOGLE['LoopbackCallback'](state).receive(GOOGLE['authorization_url'](client_id, state, verifier, nonce))
    subject = GOOGLE['verified_subject'](GOOGLE['exchange'](code, verifier, client_id, secret), client_id, nonce)
    if subject != config['subject']:
        raise RecoveryError('GOOGLE_OPERATOR_ACCOUNT_MISMATCH')
    return {key: config[key] for key in ('issuer', 'subject', 'tenant_id', 'principal_id', 'display_name')}


def prepare_files(raw, config, credentials, key):
    updated = dict(raw)
    updated['operator-config.json'] = (json.dumps(config, indent=2) + '\n').encode()
    updated['credentials.json'] = (json.dumps({**credentials, 'connection_key': key}, sort_keys=True) + '\n').encode()
    updated['api.env'] = GOOGLE['updated_environment'](raw['api.env'], {'STEERARCO_CONNECTION_KEY': key})
    updated['broker.env'] = GOOGLE['updated_environment'](raw['broker.env'], {
        'STEERARCO_CONNECTION_KEY': key,
        'STEERARCO_CONNECTED_SERVICE_ACTORS': json.dumps({config['tenant_id']: config['service_principal_id']}, separators=(',', ':'))})
    return updated


def assert_bundle_unchanged(root, before):
    for name in before:
        if GOOGLE['protected_read'](root/name, secret=name != 'operator-config.json')[0] != before[name]:
            raise RecoveryError('CONFIGURATION_CHANGED_DURING_RECOVERY')


def restore_files(root, before, after):
    staged = []
    try:
        for name, data in after.items():
            if data == before[name]:
                continue
            fd, temporary = tempfile.mkstemp(prefix='.live-recover-', dir=root)
            staged.append((name, Path(temporary)))
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o644 if name == 'operator-config.json' else 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        assert_bundle_unchanged(root, before)
        for name, temporary in staged:
            if GOOGLE['protected_read'](root/name, secret=name != 'operator-config.json')[0] != before[name]:
                raise RecoveryError('CONFIGURATION_CHANGED_DURING_RECOVERY')
            os.replace(temporary, root/name)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except RecoveryError:
        raise
    except (OSError, KeyboardInterrupt):
        raise RecoveryError('PARTIAL_CONFIGURATION_RECOVERY_REVIEW_REQUIRED') from None
    finally:
        for _name, temporary in staged:
            temporary.unlink(missing_ok=True)


def run(root, database, *, apply=False, prompt=input):
    with GOOGLE['configuration_lock'](root):
        raw, supplied, credentials, env = read_bundle(root)
        password = saved_admin_password(credentials, env)
        database.check_host()
        snapshot = database.snapshot()
        config = recovery_config(snapshot, supplied)
        api = env['api.env']
        if (api.get('STEERARCO_OIDC_ISSUER') != GOOGLE['ISSUER']
                or api.get('STEERARCO_OIDC_AUDIENCE') != api.get('STEERARCO_GOOGLE_CLIENT_ID')
                or api.get('STEERARCO_OIDC_JWKS_URL') != GOOGLE['JWKS_URL']
                or api.get('STEERARCO_PUBLIC_URL') != GOOGLE['PUBLIC_URL']):
            raise RecoveryError('COMPLETED_GOOGLE_CONFIGURATION_REQUIRED')
        if not api.get('STEERARCO_GOOGLE_CLIENT_ID') or not api.get('STEERARCO_GOOGLE_CLIENT_SECRET'):
            raise RecoveryError('COMPLETED_GOOGLE_CONFIGURATION_REQUIRED')
        GOOGLE['credentials'](api, environment={})
        binding_exists = matching_binding(snapshot, config)
        key = recover_key(snapshot, [env['api.env'].get('STEERARCO_CONNECTION_KEY'),
                                   env['broker.env'].get('STEERARCO_CONNECTION_KEY'),
                                   credentials.get('connection_key'), *database.retained_keys()])
        print('Existing tenant:', config['tenant_id'])
        print('Existing task roots:', snapshot['roots'])
        print('Existing operations:', snapshot['operations'])
        print('Historical credential versions verified:', len(snapshot['credentials']))
        print('Configured Google login already bound:', binding_exists)
        print('Existing provider connectors enabled:', config['live_connectors'])
        print('Stored permissions, policies, spent budgets and held budgets will be retained.')
        print('Administrator network password will match the existing protected configuration.')
        if not apply:
            print('Inspection complete. No database or configuration changes made.')
            return
        if prompt('Type RECOVER EXISTING INSTALLATION to continue: ') != 'RECOVER EXISTING INSTALLATION':
            raise RecoveryError('RECOVERY_NOT_CONFIRMED')
        backup = root / ('recovery-backup-' + uuid4().hex)
        backup.mkdir(mode=0o700)
        for name, data in raw.items():
            with (backup/name).open('xb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        with (backup/'verified-connection-key.json').open('x') as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump({'connection_key': key}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        database.backup(backup/'database.dump')
        binding = None if binding_exists else new_google_binding(config, api, prompt=prompt)
        assert_bundle_unchanged(root, raw)
        database.assert_unchanged(snapshot, binding)
        database.sync_admin_password(password)
        restore_files(root, raw, prepare_files(raw, config, credentials, key))
        # Readback checks prove identity restoration, not external execution.
        current = database.snapshot()
        if not matching_binding(current, config) or recovery_config(current, config) != config:
            raise RecoveryError('RECOVERY_READBACK_FAILED')
        print('Existing installation configuration recovered. Database backup:', backup/'database.dump')
        print('No tenants, roles, tasks, approvals, quotas, operations or ledger records were created or reset.')
        print('A new immutable Google login alias was added.' if binding else 'Existing login binding retained.')
        print('Start the SAME Compose project and configuration directory. Reconciliation/history remain in its existing volumes.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config-dir', type=Path, default=None)
    parser.add_argument('--project', default=None)
    parser.add_argument('--version', action='version', version='Steerarco live recovery 1')
    parser.add_argument('--recover', action='store_true', help='Back up and recover after explicit administrator confirmation')
    args = parser.parse_args(argv)
    try:
        try:
            settings = live_settings.resolve(ROOT)
        except live_settings.SettingsError as exc:
            print('Recovery stopped: ' + exc.code + '. ' + exc.message)
            return 1
        args.config_dir = args.config_dir or Path(settings['STEERARCO_LIVE_CONFIG_DIR'])
        args.project = args.project or settings['STEERARCO_LIVE_PROJECT']
        if settings['STEERARCO_LIVE_PORT'] != '18020':
            raise RecoveryError('LOCAL_RUNTIME_PORT_18020_REQUIRED')
        run(args.config_dir, LocalDatabase(args.project), apply=args.recover)
        return 0
    except (GOOGLE['SetupError'], RecoveryError) as exc:
        print('Recovery stopped:', str(exc), 'No secret values are logged. See docs/LIVE_RECOVERY.md.')
    except (KeyboardInterrupt, EOFError):
        print('Recovery interrupted. Keep backups and review before restarting.')
    except Exception:
        print('Recovery stopped: INVALID_LOCAL_RECOVERY_STATE. No secret values are logged.')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
