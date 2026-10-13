"""Recovery fixtures verify retained identities, ciphertext and refusal paths."""
import base64
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('live_recovery', ROOT/'scripts/live-recover.py')
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


@pytest.fixture(autouse=True)
def _no_remembered_installation(tmp_path, monkeypatch):
    """A developer's remembered live installation must not leak into these tests."""
    monkeypatch.setattr(recovery, 'ROOT', tmp_path / 'checkout-without-remembered-settings')
    for key in ('STEERARCO_LIVE_PROJECT', 'STEERARCO_LIVE_CONFIG_DIR', 'STEERARCO_LIVE_PORT'):
        monkeypatch.delenv(key, raising=False)


def uid():
    return str(uuid4())


@pytest.fixture
def snapshot():
    tenant, owner, service, client, contact = (uid() for _ in range(5))
    entitlements = {'fixture_only': False, 'client_ids': [client], 'send': False}
    return {'tenants': [{'tenant_id': tenant, 'policy_epoch': 2, 'stopped': True}],
        'memberships': [
            {'tenant_id': tenant, 'principal_id': owner, 'principal_kind': 'HUMAN', 'role': 'owner',
             'revoked_at': None, 'entitlement': deepcopy(entitlements)},
            {'tenant_id': tenant, 'principal_id': service, 'principal_kind': 'SERVICE', 'role': 'service',
             'revoked_at': None, 'entitlement': deepcopy(entitlements)}],
        'bindings': [{'issuer': recovery.GOOGLE['ISSUER'], 'subject': 'fixture-google-subject',
                      'tenant_id': tenant, 'principal_id': owner, 'display_name': 'Fixture owner'}],
        'quotas': [{'tenant_id': tenant, 'dimension': d, 'approved': 100, 'spent': 7, 'held': 3}
                   for d in recovery.DIMENSIONS],
        'clients': [{'tenant_id': tenant, 'client_id': client, 'name': 'Existing scope'}],
        'contacts': [{'tenant_id': tenant, 'client_id': client, 'contact_id': contact, 'mailbox': ''}],
        'policy': [{'body': {'live_connectors': False}}], 'credentials': [], 'roots': 9, 'operations': 14}


def supplied():
    return {'tenant_id': uid(), 'principal_id': uid(), 'issuer': recovery.GOOGLE['ISSUER'],
            'subject': 'fixture-google-subject', 'display_name': 'Recovered fixture owner',
            'client_id': uid(), 'client_name': 'Wrong new scope', 'contact_id': uid(),
            'service_principal_id': uid(), 'quotas': {d: '99999' for d in recovery.DIMENSIONS},
            'live_connectors': True}


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path/'protected'
    root.mkdir(mode=0o700)
    key = base64.b64encode(os.urandom(32)).decode()
    environments = {
        'api.env': {'STEERARCO_CONNECTION_KEY': key, 'STEERARCO_OIDC_ISSUER': recovery.GOOGLE['ISSUER'],
                    'STEERARCO_OIDC_AUDIENCE': 'fixture.apps.googleusercontent.com',
                    'STEERARCO_OIDC_JWKS_URL': recovery.GOOGLE['JWKS_URL'],
                    'STEERARCO_GOOGLE_CLIENT_ID': 'fixture.apps.googleusercontent.com',
                    'STEERARCO_GOOGLE_CLIENT_SECRET': 'fixture-secret-never-printed',
                    'STEERARCO_PUBLIC_URL': recovery.GOOGLE['PUBLIC_URL']},
        'broker.env': {'STEERARCO_CONNECTION_KEY': key, 'STEERARCO_CONNECTED_SERVICE_ACTORS': '{}'},
        'postgres.env': {'POSTGRES_PASSWORD': 'f' * 64},
        'init.env': {'STEERARCO_ADMIN_DATABASE_URL': 'postgresql://postgres:' + 'f' * 64 + '@postgres/steerarco_live'},
        'writer.env': {'DATABASE_URL': 'fixture-only'}, 'janitor.env': {'DATABASE_URL': 'fixture-only'}}
    for name, entries in environments.items():
        (root/name).write_text(''.join(k+'='+v+'\n' for k,v in entries.items()))
        (root/name).chmod(0o600)
    (root/'credentials.json').write_text(json.dumps({'connection_key': key, 'postgres': 'f' * 64}))
    (root/'credentials.json').chmod(0o600)
    (root/'operator-config.json').write_text(json.dumps(supplied()))
    (root/'operator-config.json').chmod(0o644)
    return root, key


class FixtureDatabase:
    def __init__(self, state):
        self.state, self.mutations, self.backups = deepcopy(state), [], []
    def check_host(self):
        pass
    def snapshot(self):
        return deepcopy(self.state)
    def sync_admin_password(self, password):
        assert password == 'f' * 64
    def retained_keys(self):
        return []
    def backup(self, path):
        path.write_bytes(b'clearly-labeled-local-fixture-dump')
        path.chmod(0o600)
        self.backups.append(path)
    def assert_unchanged(self, before, binding=None):
        assert before == self.state
        self.mutations.append(binding)
        if binding:
            self.state['bindings'].append(deepcopy(binding))


def capture_files(root):
    return {p.name: p.read_bytes() for p in root.iterdir() if p.is_file() and not p.name.startswith('.')}


def test_reconstruct_retains_exact_existing_identity_scope_and_accounting(snapshot):
    before = deepcopy(snapshot)
    result = recovery.recovery_config(snapshot, supplied())
    assert result['tenant_id'] == snapshot['tenants'][0]['tenant_id']
    assert result['principal_id'] == snapshot['memberships'][0]['principal_id']
    assert result['service_principal_id'] == snapshot['memberships'][1]['principal_id']
    assert result['client_id'] == snapshot['clients'][0]['client_id']
    assert result['contact_id'] == snapshot['contacts'][0]['contact_id']
    assert result['quotas'] == {d: '100' for d in recovery.DIMENSIONS}
    assert result['live_connectors'] is False
    assert snapshot == before


@pytest.mark.parametrize('change', ['multiple-tenants', 'no-owner', 'revoked-owner', 'fixture-owner',
    'multiple-owners', 'no-service', 'multiple-services', 'missing-quota', 'ambiguous-client',
    'ambiguous-contact', 'designated-contact', 'missing-policy'])
def test_ambiguous_or_missing_authority_blocks_before_effects(snapshot, change):
    if change == 'multiple-tenants': snapshot['tenants'].append({'tenant_id': uid()})
    if change == 'no-owner': snapshot['memberships'] = snapshot['memberships'][1:]
    if change == 'revoked-owner': snapshot['memberships'][0]['revoked_at'] = 'revoked'
    if change == 'fixture-owner': snapshot['memberships'][0]['entitlement']['fixture_only'] = True
    if change == 'multiple-owners': snapshot['memberships'].append(deepcopy(snapshot['memberships'][0]))
    if change == 'no-service': snapshot['memberships'] = snapshot['memberships'][:1]
    if change == 'multiple-services': snapshot['memberships'].append(deepcopy(snapshot['memberships'][1]))
    if change == 'missing-quota': snapshot['quotas'].pop()
    if change == 'ambiguous-client': snapshot['clients'].append(deepcopy(snapshot['clients'][0]))
    if change == 'ambiguous-contact': snapshot['contacts'].append(deepcopy(snapshot['contacts'][0]))
    if change == 'designated-contact': snapshot['contacts'][0]['mailbox'] = 'fixture@example.invalid'
    if change == 'missing-policy': snapshot['policy'] = []
    with pytest.raises(recovery.RecoveryError):
        recovery.recovery_config(snapshot, supplied())


@pytest.mark.parametrize('name', ['a', 'b'])
def test_fixture_tenant_never_promoted(snapshot, name):
    snapshot['tenants'][0]['tenant_id'] = recovery.fixture_ids(name)['tenant']
    with pytest.raises(recovery.RecoveryError, match='FIXTURE_LIVE_DENIED'):
        recovery.recovery_config(snapshot, supplied())


def test_all_historical_credential_revisions_must_decrypt(snapshot):
    key, wrong = (base64.b64encode(os.urandom(32)).decode() for _ in range(2))
    tenant, connection = snapshot['tenants'][0]['tenant_id'], uid()
    box = recovery.CredentialBox(key)
    for revision in range(1, 4):
        cipher = box.seal(tenant, connection, {'access_token': 'fixture-only-' + str(revision)})
        snapshot['credentials'].append({'tenant_id': tenant, 'connection_id': connection,
                                        'revision': revision, 'ciphertext': cipher})
    assert recovery.recover_key(snapshot, [wrong, key]) == key
    snapshot['credentials'][1]['connection_id'] = uid()
    with pytest.raises(recovery.RecoveryError, match='ORIGINAL_CONNECTION_ENCRYPTION_KEY_REQUIRED'):
        recovery.recover_key(snapshot, [key])


@pytest.mark.parametrize('field', ['tenant_id', 'principal_id'])
def test_existing_google_identity_cannot_be_transferred(snapshot, field):
    config = recovery.recovery_config(snapshot, supplied())
    snapshot['bindings'][0][field] = uid()
    with pytest.raises(recovery.RecoveryError, match='GOOGLE_IDENTITY_ALREADY_BOUND_ELSEWHERE'):
        recovery.matching_binding(snapshot, config)


def test_inspect_is_side_effect_free_and_redacted(snapshot, bundle, capsys):
    root, key = bundle
    before = capture_files(root)
    database = FixtureDatabase(snapshot)
    recovery.run(root, database)
    assert before == capture_files(root)
    assert database.mutations == database.backups == []
    output = capsys.readouterr().out
    assert key not in output and 'fixture-secret-never-printed' not in output


def test_recovery_restores_configuration_and_retains_entire_database(snapshot, bundle, capsys):
    root, key = bundle
    database = FixtureDatabase(snapshot)
    before = deepcopy(database.state)
    recovery.run(root, database, apply=True, prompt=lambda _: 'RECOVER EXISTING INSTALLATION')
    config = json.loads((root/'operator-config.json').read_bytes())
    assert config['tenant_id'] == before['tenants'][0]['tenant_id']
    broker = recovery.GOOGLE['read_environment']((root/'broker.env').read_bytes())
    assert json.loads(broker['STEERARCO_CONNECTED_SERVICE_ACTORS']) == {
        config['tenant_id']: config['service_principal_id']}
    assert database.state == before
    assert database.mutations == [None]
    assert len(database.backups) == 1
    assert all(p.stat().st_mode & 0o077 == 0 for p in database.backups[0].parent.iterdir())
    assert (root/'api.env').stat().st_mode & 0o077 == 0
    assert key not in capsys.readouterr().out
    # Repetition uses the same identities and leaves all stored state intact.
    recovery.run(root, database, apply=True, prompt=lambda _: 'RECOVER EXISTING INSTALLATION')
    assert database.state == before


def test_unconfirmed_recovery_changes_nothing(snapshot, bundle):
    root, _ = bundle
    before = capture_files(root)
    database = FixtureDatabase(snapshot)
    with pytest.raises(recovery.RecoveryError, match='RECOVERY_NOT_CONFIRMED'):
        recovery.run(root, database, apply=True, prompt=lambda _: '')
    assert capture_files(root) == before
    assert database.mutations == database.backups == []


def test_new_google_alias_requires_independent_verification(snapshot, bundle, monkeypatch):
    root, _ = bundle
    snapshot['bindings'][0]['issuer'] = 'https://oidc.example.invalid'
    database = FixtureDatabase(snapshot)
    answers = iter(['RECOVER EXISTING INSTALLATION', 'ADD VERIFIED GOOGLE LOGIN'])
    calls = []
    class Callback:
        def __init__(self, state): calls.append(('state', state))
        def receive(self, url): return 'fixture-one-use-code'
    monkeypatch.setitem(recovery.GOOGLE, 'LoopbackCallback', Callback)
    monkeypatch.setitem(recovery.GOOGLE, 'exchange', lambda *a: 'fixture-token')
    monkeypatch.setitem(recovery.GOOGLE, 'verified_subject', lambda *a: calls.append(('verified', a)) or 'fixture-google-subject')
    before = deepcopy(database.state)
    recovery.run(root, database, apply=True, prompt=lambda _: next(answers))
    assert len(database.state['bindings']) == 2
    assert database.state['bindings'][0] == before['bindings'][0]
    assert database.state['bindings'][1]['principal_id'] == before['memberships'][0]['principal_id']
    assert any(c[0] == 'verified' for c in calls)
    assert {k:v for k,v in database.state.items() if k != 'bindings'} == {k:v for k,v in before.items() if k != 'bindings'}


@pytest.mark.parametrize('failure', ['denied-confirmation', 'wrong-subject', 'forged-token', 'backup-failed', 'state-changed'])
def test_failed_alias_or_precondition_retains_database_and_files(snapshot, bundle, monkeypatch, failure):
    root, _ = bundle
    snapshot['bindings'][0]['issuer'] = 'https://oidc.example.invalid'
    database = FixtureDatabase(snapshot)
    before_files, before_db = capture_files(root), deepcopy(database.state)
    answers = iter(['RECOVER EXISTING INSTALLATION', '' if failure == 'denied-confirmation' else 'ADD VERIFIED GOOGLE LOGIN'])
    class Callback:
        def __init__(self, _): pass
        def receive(self, _): return 'fixture-code'
    monkeypatch.setitem(recovery.GOOGLE, 'LoopbackCallback', Callback)
    monkeypatch.setitem(recovery.GOOGLE, 'exchange', lambda *a: 'fixture-token')
    def verify(*args):
        if failure == 'forged-token': raise recovery.GOOGLE['SetupError']('GOOGLE_IDENTITY_VERIFICATION_FAILED')
        return 'wrong-subject' if failure == 'wrong-subject' else 'fixture-google-subject'
    monkeypatch.setitem(recovery.GOOGLE, 'verified_subject', verify)
    def failed(*args): raise recovery.RecoveryError('fixture-failure')
    if failure == 'backup-failed': database.backup = failed
    if failure == 'state-changed': database.assert_unchanged = failed
    with pytest.raises((recovery.RecoveryError, recovery.GOOGLE['SetupError'])):
        recovery.run(root, database, apply=True, prompt=lambda _: next(answers))
    assert database.state == before_db
    assert capture_files(root) == before_files
    assert database.mutations == []


def test_newer_configuration_edit_is_preserved(bundle, monkeypatch):
    root, key = bundle
    before, config, credentials, env = recovery.read_bundle(root)
    after = recovery.prepare_files(before, config, credentials, key)
    after['operator-config.json'] += b'\n'
    (root/'api.env').write_bytes(before['api.env'] + b'# newer edit\n')
    with pytest.raises(recovery.RecoveryError, match='CONFIGURATION_CHANGED_DURING_RECOVERY'):
        recovery.restore_files(root, before, after)
    assert (root/'api.env').read_bytes().endswith(b'# newer edit\n')
    assert (root/'operator-config.json').read_bytes() == before['operator-config.json']


def test_partial_write_failure_never_overwrites_newer_configuration(bundle, monkeypatch):
    root, key = bundle
    before, config, credentials, env = recovery.read_bundle(root)
    config['client_name'] = 'Existing recovered name'
    after = recovery.prepare_files(before, config, credentials, key)
    after['api.env'] += b'# recovery edit\n'
    original = recovery.os.replace
    def replace(source, target):
        if Path(target).name == 'api.env':
            (root/'operator-config.json').write_text('{"newer":"operator-edit"}')
            raise OSError('fixture-error-not-printed')
        original(source, target)
    monkeypatch.setattr(recovery.os, 'replace', replace)
    with pytest.raises(recovery.RecoveryError, match='PARTIAL_CONFIGURATION_RECOVERY_REVIEW_REQUIRED'):
        recovery.restore_files(root, before, after)
    assert (root/'operator-config.json').read_text() == '{"newer":"operator-edit"}'
    assert not list(root.glob('.live-recover-*'))


@pytest.mark.parametrize('violation', ['secret-mode', 'symlink', 'root-mode'])
def test_unsafe_local_configuration_refused_before_database_access(snapshot, bundle, violation):
    root, _ = bundle
    if violation == 'secret-mode': (root/'api.env').chmod(0o644)
    if violation == 'root-mode': root.chmod(0o755)
    if violation == 'symlink':
        (root/'api.env').rename(root/'api-original.env')
        (root/'api.env').symlink_to(root/'api-original.env')
    with pytest.raises(recovery.GOOGLE['SetupError']):
        recovery.run(root, FixtureDatabase(snapshot))


def test_cli_help_works_without_source_path_environment():
    environment = dict(os.environ)
    environment.pop('PYTHONPATH', None)
    result = subprocess.run([os.sys.executable, str(ROOT/'scripts/live-recover.py'), '--help'],
                            capture_output=True, text=True, env=environment)
    assert result.returncode == 0
    assert '--recover' in result.stdout


@pytest.mark.parametrize('project', ['main', 'steerarco-live;echo bad', '../steerarco-live', 'steerarco-live\n'])
def test_wrong_project_name_never_reaches_docker(project):
    with pytest.raises(recovery.RecoveryError, match='INVALID_LIVE_PROJECT'):
        recovery.LocalDatabase(project)


@pytest.mark.parametrize('failure', ['wrong-label', 'running-api', 'not-superuser'])
def test_local_database_boundary_checks(failure, monkeypatch):
    database = recovery.LocalDatabase('steerarco-live-fixture')
    labels = {'com.docker.compose.project': database.project, 'com.docker.compose.service': 'postgres'}
    if failure == 'wrong-label': labels['com.docker.compose.project'] = 'another-project'
    def command(args, **kwargs):
        if args[1] == 'inspect': return json.dumps(labels).encode()
        if args[1] == 'ps': return b'postgres\napi\n' if failure == 'running-api' else b'postgres\n'
        return b'f\n' if failure == 'not-superuser' else b't\n'
    monkeypatch.setattr(recovery, 'checked_run', command)
    with pytest.raises(recovery.RecoveryError): database.check_host()


def test_doctor_rejects_lost_key_before_backups_or_identity_changes(snapshot, bundle):
    root, _ = bundle
    original_key = base64.b64encode(os.urandom(32)).decode()
    tenant, connection = snapshot['tenants'][0]['tenant_id'], uid()
    snapshot['credentials'] = [{'tenant_id': tenant, 'connection_id': connection, 'revision': 1,
        'ciphertext': recovery.CredentialBox(original_key).seal(tenant, connection, {'access_token': 'fixture-only'})}]
    database = FixtureDatabase(snapshot)
    before = capture_files(root)
    with pytest.raises(recovery.RecoveryError, match='ORIGINAL_CONNECTION_ENCRYPTION_KEY_REQUIRED'):
        recovery.run(root, database, apply=True)
    assert before == capture_files(root)
    assert database.mutations == database.backups == []


def test_original_key_recovered_from_retained_server_environment(snapshot, bundle):
    root, _ = bundle
    original_key = base64.b64encode(os.urandom(32)).decode()
    tenant, connection = snapshot['tenants'][0]['tenant_id'], uid()
    snapshot['credentials'] = [{'tenant_id': tenant, 'connection_id': connection, 'revision': 1,
        'ciphertext': recovery.CredentialBox(original_key).seal(tenant, connection, {'access_token': 'fixture-only'})}]
    database = FixtureDatabase(snapshot)
    database.retained_keys = lambda: [original_key]
    recovery.run(root, database, apply=True, prompt=lambda _: 'RECOVER EXISTING INSTALLATION')
    assert json.loads((root/'credentials.json').read_bytes())['connection_key'] == original_key
    assert recovery.GOOGLE['read_environment']((root/'api.env').read_bytes())['STEERARCO_CONNECTION_KEY'] == original_key
    assert recovery.GOOGLE['read_environment']((root/'broker.env').read_bytes())['STEERARCO_CONNECTION_KEY'] == original_key
    assert database.state == snapshot


def test_sql_binds_json_and_identity_without_dollar_quoted_interpolation(snapshot, monkeypatch):
    database = recovery.LocalDatabase('steerarco-live-fixture')
    statements = []
    monkeypatch.setattr(database, 'query', lambda statement: statements.append(statement))
    binding = {'issuer': recovery.GOOGLE['ISSUER'], 'subject': "fixture'; SELECT 'x' -- $recovery$",
               'tenant_id': snapshot['tenants'][0]['tenant_id'],
               'principal_id': snapshot['memberships'][0]['principal_id'], 'display_name': 'Fixture'}
    snapshot['_fingerprint'] = 'f' * 64
    database.assert_unchanged(snapshot, binding)
    statement = statements[0]
    assert 'SERIALIZABLE' in statement and 'IS DISTINCT FROM' in statement
    assert "fixture''; SELECT ''x'' -- $recovery$" in statement
    assert 'DO $' not in statement and '\\if' not in statement
    assert statement.endswith('COMMIT;')


def test_command_errors_report_only_fixed_categories(monkeypatch):
    class Result:
        returncode = 1
        stdout = b''
        stderr = b'RECOVERY_STATE_CHANGED private-provider-token-never-printed'
    monkeypatch.setattr(recovery.subprocess, 'run', lambda *args, **kwargs: Result())
    with pytest.raises(recovery.RecoveryError, match='^RECOVERY_STATE_CHANGED$') as error:
        recovery.checked_run(['fixture-command'])
    assert 'private-provider-token' not in str(error.value)


def test_concurrent_local_edit_blocks_alias_before_database_commit(snapshot, bundle, monkeypatch):
    root, _ = bundle
    snapshot['bindings'][0]['issuer'] = 'https://oidc.example.invalid'
    database = FixtureDatabase(snapshot)
    before = deepcopy(database.state)
    def verified(config, api, **kwargs):
        (root/'api.env').write_bytes((root/'api.env').read_bytes() + b'# newer operator edit\n')
        return {key: config[key] for key in ('issuer', 'subject', 'tenant_id', 'principal_id', 'display_name')}
    monkeypatch.setattr(recovery, 'new_google_binding', verified)
    with pytest.raises(recovery.RecoveryError, match='CONFIGURATION_CHANGED_DURING_RECOVERY'):
        recovery.run(root, database, apply=True, prompt=lambda _: 'RECOVER EXISTING INSTALLATION')
    assert database.state == before
    assert database.mutations == []
    assert (root/'api.env').read_bytes().endswith(b'# newer operator edit\n')


def test_password_synchronization_uses_only_protected_input(monkeypatch):
    password = 'f' * 64
    calls = []
    def command(arguments, **kwargs):
        calls.append((arguments, kwargs))
        assert all(password not in arg for arg in arguments)
        assert '-e' not in arguments
        return b'1\n'
    monkeypatch.setattr(recovery, 'checked_run', command)
    recovery.LocalDatabase('steerarco-live-fixture').sync_admin_password(password)
    assert len(calls) == 2
    assert calls[0][0][-1] == r'\password postgres'
    assert calls[0][1]['data'] == (password + '\n' + password + '\n').encode()
    assert calls[1][1]['data'] == (password + '\n').encode()


@pytest.mark.parametrize('violation', ['weak', 'file-mismatch', 'dsn-mismatch', 'wrong-host'])
def test_mismatched_saved_passwords_block_before_any_database_mutation(bundle, violation):
    root, _ = bundle
    raw, config, credentials, env = recovery.read_bundle(root)
    if violation == 'weak': credentials['postgres'] = 'weak'
    if violation == 'file-mismatch': env['postgres.env']['POSTGRES_PASSWORD'] = 'e' * 64
    if violation == 'dsn-mismatch': env['init.env']['STEERARCO_ADMIN_DATABASE_URL'] = 'postgresql://postgres:' + 'e' * 64 + '@postgres/steerarco_live'
    if violation == 'wrong-host': env['init.env']['STEERARCO_ADMIN_DATABASE_URL'] = 'postgresql://postgres:' + 'f' * 64 + '@other-host/steerarco_live'
    with pytest.raises(recovery.RecoveryError, match='SAVED_ADMIN_CREDENTIALS_MUST_AGREE'):
        recovery.saved_admin_password(credentials, env)


def test_failed_password_verification_never_reports_success(monkeypatch):
    calls = []
    def command(*args, **kwargs):
        calls.append(args)
        return b'not-verified\n'
    monkeypatch.setattr(recovery, 'checked_run', command)
    with pytest.raises(recovery.RecoveryError, match='ADMIN_PASSWORD_VERIFICATION_FAILED'):
        recovery.LocalDatabase('steerarco-live-fixture').sync_admin_password('f' * 64)
    assert len(calls) == 2
