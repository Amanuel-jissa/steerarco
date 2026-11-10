"""Protected credential entry and current connection restrictions.

This extension uses the existing database identity, command deduplication and
operation gates. It neither issues approvals nor maintains an alternate ledger.
Only a trusted server runtime decrypts credentials; HTTP projections omit them.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from uuid import UUID, uuid5

import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg.types.json import Jsonb

from ..contracts import ContractError, canonical, semantic_digest, uint63
from ..database import KernelError, fixture_ids, wire

SERVICE_NAMES = {'gmail': 'Gmail', 'google_calendar': 'Google Calendar', 'github': 'GitHub'}
ACTIONS = {
    'gmail': ('gmail.messages.list', 'gmail.messages.get', 'gmail.drafts.create', 'gmail.messages.send'),
    'google_calendar': ('google_calendar.events.list', 'google_calendar.events.get',
                        'google_calendar.events.create', 'google_calendar.events.update'),
    'github': ('github.repositories.get', 'github.issues.list', 'github.issues.get',
               'github.issues.create', 'github.issues.update'),
}
DOCS = {
    'gmail': ('https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send',
              'https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/create'),
    'google_calendar': ('https://developers.google.com/workspace/calendar/api/v3/reference/events/insert',
                        'https://developers.google.com/workspace/calendar/api/v3/reference/events/update'),
    'github': ('https://docs.github.com/en/rest/issues/issues',
               'https://docs.github.com/en/rest/authentication/authenticating-to-the-rest-api'),
}
RESOURCE_KEYS = ('accounts', 'repositories', 'calendars', 'recipients')


def _shape(p, required, optional=()):
    if not isinstance(p, dict) or set(p) - set(required) - set(optional) or set(required) - set(p):
        raise ContractError('INVALID_SCHEMA')


def _uuid(v):
    try:
        return str(UUID(v))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ContractError('INVALID_SCHEMA') from exc


def validate_credential(p):
    _shape(p, ('access_token',), ('refresh_token', 'client_id', 'client_secret'))
    for k, v in p.items():
        if not isinstance(v, str) or not v or len(v.encode()) > 8192 or '\x00' in v or '\n' in v or '\r' in v:
            raise ContractError('INVALID_CREDENTIAL')
    return dict(p)


def restrictions(service, p, account_id=None):
    """Exact allowlists only. Unsupported rule keys fail closed."""
    if service not in ACTIONS:
        raise ContractError('UNSUPPORTED_SERVICE')
    _shape(p, ('actions', 'resources'))
    if not isinstance(p['actions'], list) or not p['actions'] or len(p['actions']) > 16:
        raise ContractError('INVALID_SCHEMA')
    if any(not isinstance(a, str) or a not in ACTIONS[service] for a in p['actions']):
        raise ContractError('UNSUPPORTED_ACTION')
    _shape(p['resources'], (), RESOURCE_KEYS)
    result = {'actions': sorted(set(p['actions'])), 'resources': {}}
    for kind in RESOURCE_KEYS:
        values = p['resources'].get(kind, [])
        if not isinstance(values, list) or len(values) > 64:
            raise ContractError('INVALID_SCHEMA')
        if any(not isinstance(v, str) or not v or len(v.encode()) > 512 or any(c in v for c in '\r\n\x00') for v in values):
            raise ContractError('INVALID_SCHEMA')
        if kind == 'repositories' and any(not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', v) or '..' in v for v in values):
            raise ContractError('INVALID_RESOURCE')
        if kind == 'recipients' and any(not re.fullmatch(r'[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+', v) for v in values):
            raise ContractError('INVALID_RECIPIENT')
        result['resources'][kind] = sorted(set(values))
    # The authenticated account is fixed by the connection, never an agent claim.
    accounts = result['resources']['accounts']
    if account_id is not None:
        if accounts and accounts != [account_id]:
            raise ContractError('ACCOUNT_SCOPE_MISMATCH')
        result['resources']['accounts'] = [account_id]
    required_resource = {'gmail': 'accounts', 'github': 'repositories', 'google_calendar': 'calendars'}[service]
    if not result['resources'][required_resource] and account_id is not None:
        raise ContractError('DESIGNATED_RESOURCE_REQUIRED')
    if service == 'gmail' and any(a in result['actions'] for a in ('gmail.drafts.create', 'gmail.messages.send')) and not result['resources']['recipients']:
        raise ContractError('DESIGNATED_RECIPIENT_REQUIRED')
    irrelevant = {'gmail': ('repositories', 'calendars'), 'github': ('calendars', 'recipients'), 'google_calendar': ('repositories', 'recipients')}[service]
    if any(result['resources'][k] for k in irrelevant):
        raise ContractError('UNSUPPORTED_RESOURCE')
    return result


def granted_actions(service, scopes):
    """Only verified provider scopes qualify known Google action support.

    GitHub fine-grained tokens have no general scope-introspection endpoint;
    their permissions remain explicitly unqualified until resource tests.
    """
    if service == 'github':
        return list(ACTIONS[service])
    granted = set(scopes)
    prefix = 'https://www.googleapis.com/auth/'
    if service == 'gmail':
        broad = 'https://mail.google.com/' in granted or prefix + 'gmail.modify' in granted
        read = broad or prefix + 'gmail.readonly' in granted
        result = list(ACTIONS[service][:2]) if read else []
        if read and (broad or prefix + 'gmail.compose' in granted):
            result.append('gmail.drafts.create')
        if read and (broad or prefix + 'gmail.send' in granted or prefix + 'gmail.compose' in granted):
            result.append('gmail.messages.send')
        return result
    write = bool(granted & {prefix + s for s in ('calendar', 'calendar.events', 'calendar.events.owned')})
    read = write or bool(granted & {prefix + s for s in ('calendar.readonly', 'calendar.events.readonly', 'calendar.events.owned.readonly')})
    return list(ACTIONS[service][:2]) if read and not write else list(ACTIONS[service]) if write else []


def enforce(metadata, action, args, expected_revision=None):
    if metadata['state'] != 'ACTIVE':
        raise ContractError('CONNECTION_REVOKED')
    if expected_revision is not None and metadata['revision'] != str(expected_revision):
        raise ContractError('CONNECTION_VERSION_CHANGED')
    r = restrictions(metadata['service'], metadata['restrictions'], metadata['account']['id'])
    if action not in metadata['actions'] or action not in r['actions']:
        raise ContractError('CONNECTION_SCOPE_DENIED')
    if not isinstance(args, dict):
        raise ContractError('INVALID_SCHEMA')
    resources = r['resources']
    if metadata['service'] == 'github' and args.get('repository') not in resources['repositories']:
        raise ContractError('CONNECTION_SCOPE_DENIED')
    if metadata['service'] == 'google_calendar' and args.get('calendar_id') not in resources['calendars']:
        raise ContractError('CONNECTION_SCOPE_DENIED')
    if metadata['service'] == 'gmail' and action in ('gmail.drafts.create', 'gmail.messages.send'):
        recipients = args.get('recipients')
        if not isinstance(recipients, list) or not recipients or any(v not in resources['recipients'] for v in recipients):
            raise ContractError('CONNECTION_SCOPE_DENIED')
    return metadata


class CredentialBox:
    """AES-GCM ciphertext authenticated to the tenant and connection identifier."""
    def __init__(self, encoded):
        try:
            key = base64.b64decode(encoded or '', validate=True)
        except (ValueError, TypeError) as exc:
            raise ContractError('CONNECTION_KEY_REQUIRED') from exc
        if len(key) != 32:
            raise ContractError('CONNECTION_KEY_REQUIRED')
        self._key = key

    def seal(self, tenant, connection, credential):
        data = json.dumps(validate_credential(credential), separators=(',', ':'), sort_keys=True).encode()
        nonce = secrets.token_bytes(12)
        aad = UUID(tenant).bytes + UUID(connection).bytes + b'steerarco.connection/1'
        return 'aes-gcm/1:' + base64.b64encode(nonce + AESGCM(self._key).encrypt(nonce, data, aad)).decode()

    def open(self, tenant, connection, ciphertext):
        try:
            if not ciphertext.startswith('aes-gcm/1:'):
                raise ValueError()
            raw = base64.b64decode(ciphertext.split(':', 1)[1], validate=True)
            aad = UUID(tenant).bytes + UUID(connection).bytes + b'steerarco.connection/1'
            data = AESGCM(self._key).decrypt(raw[:12], raw[12:], aad)
            return validate_credential(json.loads(data))
        except Exception as exc:
            # No provider values or crypto-library diagnostics reach responses/logs.
            raise ContractError('CREDENTIAL_INTEGRITY_FAILED') from exc

    def fingerprint(self, credential):
        return hmac.new(self._key, canonical(credential), hashlib.sha256).hexdigest()


class ServiceConnections:
    # Renewed Google access tokens are reused until this many seconds before
    # the lifetime Google reported. They live only in this process.
    RENEWAL_MARGIN_SECONDS = 300
    MAX_RENEWALS = 256

    def __init__(self, app, *, adapter_factory=None, credential_key=None, clock=time.monotonic):
        self.app = app
        self.db = app.db
        self.adapter_factory = adapter_factory
        self.credential_key = credential_key
        self._clock = clock
        self._renewals = {}
        self._renewal_lock = threading.Lock()

    @property
    def box(self):
        return CredentialBox(self.credential_key or os.environ.get('STEERARCO_CONNECTION_KEY'))

    def adapter(self, service):
        if service not in ACTIONS:
            raise ContractError('UNSUPPORTED_SERVICE')
        if self.adapter_factory:
            return self.adapter_factory(service)
        from .adapters import adapter_for
        return adapter_for(service)

    def _call(self, identity, query, params):
        try:
            with self.db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                return wire(conn.execute(query, params).fetchone()['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation, psycopg.errors.NotNullViolation):
            raise KernelError('INVALID_SCHEMA') from None
        except psycopg.errors.InsufficientPrivilege:
            raise KernelError('POLICY_DENIED') from None
        except psycopg.errors.UniqueViolation:
            raise KernelError('STATE_CONFLICT') from None

    def _read(self, identity, kind, connection=None):
        return self._call(identity, 'SELECT steerarco.service_connection_read(%s,%s) AS result', (kind, connection))

    def _command(self, identity, route, key, p):
        return self._call(identity, 'SELECT steerarco.service_connection_command(%s,%s,%s) AS result', (route, key, Jsonb(p)))

    def _live(self, identity):
        mode = getattr(self.app, 'mode', os.environ.get('STEERARCO_MODE'))
        if mode != 'live-tenant' or identity['tenant_id'] in {fixture_ids(x)['tenant'] for x in ('a', 'b')}:
            raise ContractError('FIXTURE_LIVE_DENIED')
        return self._read(identity, 'manage')

    def decorate(self, metadata):
        values = dict(metadata)
        values['adapter_version'] = 'steerarco.service_adapter/1'
        values['adapter_digest'] = self._adapter_digest()
        config = {k: values[k] for k in ('connection_id', 'revision', 'service', 'account', 'scopes', 'actions', 'restrictions', 'adapter_version', 'adapter_digest')}
        values['config_digest'] = semantic_digest('service-connection-config', config)
        return values

    def _adapter_digest(self):
        # Bind verifier-only changes too, even when primary request bytes and
        # the public adapter version happen to remain identical.
        return hashlib.sha256(Path(__file__).with_name('adapters.py').read_bytes()).hexdigest()

    def read(self, identity, path):
        # Catalog access still requires authenticated current tenant membership.
        if path == '/services':
            self._read(identity, 'list')
            return {'services': [{'id': service, 'name': SERVICE_NAMES[service], 'actions': list(ACTIONS[service]),
                 'credential_entry': 'protected-server', 'implemented': True, 'live_qualified': False,
                 'oauth_browser': service in ('gmail', 'google_calendar') and bool(
                     getattr(self.app, 'google', None) and self.app.google.enabled()),
                 'qualification': 'NOT_LIVE_QUALIFIED', 'adapter_version': 'steerarco.service_adapter/1',
                 'docs': list(DOCS[service])} for service in SERVICE_NAMES]}
        if path == '/connections':
            return {'connections': [self.decorate(m) for m in self._read(identity, 'list')]}
        m = re.fullmatch(r'/connections/([0-9a-f-]+)(/history)?', path)
        if m:
            connection = _uuid(m[1])
            result = self._read(identity, 'history' if m[2] else 'get', connection)
            return {'history': result} if m[2] else self.decorate(result)
        raise ContractError('NOT_FOUND')

    def mutate(self, identity, path, key, p):
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,128}', key):
            raise ContractError('INVALID_COMMAND_KEY')
        create = path == '/connections'
        m = re.fullmatch(r'/connections/([0-9a-f-]+)/(restrict|reconnect|refresh|revoke|disconnect)', path)
        if not create and not m:
            raise ContractError('NOT_FOUND')
        route = 'create' if create else m[2]
        if route in ('create', 'restrict', 'reconnect', 'refresh'):
            self.app.db.require_authority(identity)
        connection = str(uuid5(UUID(identity['tenant_id']), 'service-connection:' + identity['principal_id'] + ':' + key)) if create else _uuid(m[1])
        # Authorization precedes cache reads and network calls. Cached connection
        # setup is not a usable execution approval; current dispatch gates recheck.
        if create or route in ('refresh', 'reconnect'):
            manager = self._live(identity)
        else:
            manager = self._read(identity, 'admin')
        if create:
            _shape(p, ('service', 'credential', 'restrictions', 'designated_test'))
        elif route == 'restrict':
            _shape(p, ('expected_revision', 'restrictions'))
        elif route == 'reconnect':
            _shape(p, ('expected_revision', 'credential', 'designated_test'), ('restrictions',))
        else:
            _shape(p, ('expected_revision',))
        if not create:
            uint63(p['expected_revision'])
        if create or route == 'reconnect':
            if p['designated_test'] is not True:
                raise ContractError('DESIGNATED_TEST_REQUIRED')
        # Hash only an HMAC of credentials in the durable command identity.
        request = dict(p)
        if 'credential' in request:
            validate_credential(request['credential'])
            request['credential'] = {'fingerprint': self.box.fingerprint(request['credential'])}
        wire_digest = semantic_digest('connection-api-command', request)
        cached = self.db.check_api_command(identity['tenant_id'], identity['principal_id'], path, key, wire_digest)
        if cached is not None:
            return self.decorate(cached)
        durable = self._call(identity, 'SELECT steerarco.service_connection_cached(%s,%s,%s) AS result',
                             (route, key, Jsonb(request)))
        if durable is None and route == 'refresh':
            durable = self._call(identity, 'SELECT steerarco.service_connection_cached(%s,%s,%s) AS result',
                                 ('refresh_start', key, Jsonb(request)))
        if durable is not None:
            # A lost provider-revocation response is conservatively UNKNOWN.
            # Cached local authority revocation never issues it a second time.
            self.db.check_api_command(identity['tenant_id'], identity['principal_id'], path, key, wire_digest, durable)
            return self.decorate(durable)
        current = None if create else self._read(identity, 'get', connection)
        if current is not None and current['owner_id'] != identity['principal_id'] and manager['role'] != 'admin':
            raise ContractError('POLICY_DENIED')
        if current is not None and current['revision'] != p['expected_revision']:
            raise ContractError('VERSION_CHANGED')
        service = p['service'] if create else current['service']
        payload = {'request': request, 'connection_id': connection}
        if not create:
            payload['expected_revision'] = p['expected_revision']
        if create or route in ('refresh', 'reconnect'):
            credential = validate_credential(p['credential']) if create or route == 'reconnect' else self.credentials(identity, connection, current['revision'])
            adapter = self.adapter(service)
            if route == 'refresh' and credential.get('refresh_token'):
                # Refresh may rotate provider secrets. Durable admission before
                # I/O prevents repeating a possibly committed refresh on replay.
                started = self._command(identity, 'refresh_start', key, payload)
                admitted = started.pop('provider_dispatch_allowed', False)
                if not admitted:
                    self.db.check_api_command(identity['tenant_id'], identity['principal_id'], path, key, wire_digest, started)
                    return self.decorate(started)
                payload['expected_revision'] = started['revision']
                try:
                    credential = validate_credential(adapter.refresh(credential))
                    metadata = adapter.connect(credential)
                except Exception:
                    self.db.check_api_command(identity['tenant_id'], identity['principal_id'], path, key, wire_digest, started)
                    return self.decorate(started)
            else:
                metadata = adapter.connect(credential)
            _shape(metadata, ('account', 'scopes', 'health'), ('grant_source', 'permission_qualification'))
            _shape(metadata['account'], ('id', 'display_name'), ('email', 'login'))
            r = restrictions(service, p.get('restrictions', current['restrictions'] if current else None), metadata['account']['id'])
            actions = granted_actions(service, metadata['scopes'])
            if any(action not in actions for action in r['actions']):
                raise ContractError('PROVIDER_SCOPE_INSUFFICIENT')
            payload.update(service=service, account=metadata['account'], scopes=metadata['scopes'], actions=actions,
                           restrictions=r, health=metadata['health'], grant_source=metadata.get('grant_source', 'unavailable'),
                           permission_qualification=metadata.get('permission_qualification', 'DESIGNATED_RESOURCE_TEST_REQUIRED'), designated_test=True,
                           ciphertext=self.box.seal(identity['tenant_id'], connection, credential))
        elif route == 'restrict':
            payload['restrictions'] = restrictions(service, p['restrictions'], current['account']['id'])
        revoke_credential = None
        if route == 'revoke' and service in ('gmail', 'google_calendar') and current['state'] == 'ACTIVE' and getattr(self.app, 'mode', os.environ.get('STEERARCO_MODE')) == 'live-tenant':
            # Capture only while active; durable local revoke is committed first.
            # Policy/owner revocation cannot prevent the local connection block.
            try:
                self._live(identity)
                revoke_credential = self.credentials(identity, connection, current['revision'])
            except (ContractError, KernelError):
                pass
        result = self._command(identity, route, key, payload)
        provider_admitted = result.pop('provider_dispatch_allowed', False)
        if route == 'revoke' and provider_admitted and result['provider_revocation'] == 'UNKNOWN' and revoke_credential is not None:
            remote_state = 'UNKNOWN'
            try:
                remote = self.adapter(service).revoke(revoke_credential)
                remote_state = 'REVOKED' if remote.get('provider_revoked') is True else 'OPERATOR_REQUIRED'
            except Exception:
                # Local authority remains revoked. No error body/token is logged.
                pass
            final_request = {'connection_id': connection, 'provider_revocation': remote_state, 'revoke_key': key}
            result = self._command(identity, 'revocation_result', 'revoke-result-' + hashlib.sha256(key.encode()).hexdigest(),
                {'connection_id': connection, 'expected_revision': result['revision'],
                 'provider_revocation': remote_state, 'request': final_request})
        self.db.check_api_command(identity['tenant_id'], identity['principal_id'], path, key, wire_digest, result)
        return self.decorate(result)

    def preflight(self, identity, connection_id, action, args, expected_revision=None):
        metadata = self._read(identity, 'get', _uuid(connection_id))
        revision = metadata['revision'] if expected_revision is None else str(expected_revision)
        enforce(metadata, action, args, revision)
        self._call(identity, 'SELECT to_jsonb(steerarco.require_service_connection(%s,%s,%s,%s,%s)) AS result',
                   (identity['tenant_id'], connection_id, int(revision), action, Jsonb(args)))
        return self.decorate(metadata)

    def credentials(self, identity, connection_id, expected_revision, *, reconciliation_operation=None):
        encrypted = self._call(identity, 'SELECT steerarco.service_connection_secret(%s,%s,%s) AS result',
                    (_uuid(connection_id), int(expected_revision), reconciliation_operation))
        return self.box.open(identity['tenant_id'], connection_id, encrypted)

    def renewed(self, identity, connection_id, revision, service, credential):
        """Return (credential, renewed) with a current Google access token.

        Google access tokens last about an hour. Operators previously had to
        use "Refresh health", which creates a new connection revision and so
        stops every task pinned to the old one (CONNECTION_VERSION_CHANGED).
        The stored refresh token of the same grant now renews access in this
        trusted process only: nothing is persisted and the connection revision,
        scopes, restrictions and every authority check are unchanged. Other
        services, and grants without a refresh token, are returned unchanged.
        """
        if service not in ('gmail', 'google_calendar') or not all(
                isinstance(credential.get(name), str) and credential.get(name)
                for name in ('refresh_token', 'client_id', 'client_secret')):
            return credential, False
        key = (identity['tenant_id'], str(connection_id), str(revision),
               hashlib.sha256(credential['refresh_token'].encode()).hexdigest())
        now = self._clock()
        with self._renewal_lock:
            cached = self._renewals.get(key)
            if cached is not None and cached[1] > now:
                return {**credential, 'access_token': cached[0]}, True
        fresh, lifetime = self.adapter(service).renew_access(credential)
        validate_credential(fresh)
        with self._renewal_lock:
            for stale in [k for k, (_, until) in self._renewals.items() if until <= now]:
                del self._renewals[stale]
            while len(self._renewals) >= self.MAX_RENEWALS:
                del self._renewals[min(self._renewals, key=lambda k: self._renewals[k][1])]
            self._renewals[key] = (fresh['access_token'], now + max(0, lifetime - self.RENEWAL_MARGIN_SECONDS))
        return fresh, True

    def dispatch(self, identity, connection_id, action, args, operation_id, expected_revision, *, permit=None, invocation=None):
        """Trusted broker entry after *existing* durable admission and charge.

        No HTTP route exposes this function. A loss after possible commitment is
        UNKNOWN; callers retain the original operation/holds and never retry it
        blindly. Trusted outcome observations, not planned effects, settle it.
        """
        from ..dispatch_permit import DispatchPermit
        if not isinstance(permit, DispatchPermit):
            raise ContractError('DISPATCH_PERMIT_REQUIRED')
        # A persisted attempt or cached SQL receipt cannot authorize this entry.
        # Consume before credentials, token renewal, or any provider transport.
        permit.consume(invocation, identity['tenant_id'], operation_id)
        from .adapters import ProviderError
        try:
            metadata = self.preflight(identity, connection_id, action, args, expected_revision)
            self._call(identity, 'SELECT to_jsonb(steerarco.service_connection_dispatch(%s,%s,%s,%s,%s)) AS result',
                       (connection_id, int(expected_revision), action, Jsonb(args), _uuid(operation_id)))
            adapter = self.adapter(metadata['service'])
            prepared = adapter.prepare_request(action, args, operation_id).to_dict()
            self._call(identity, 'SELECT to_jsonb(steerarco.service_connection_request_match(%s,%s,%s)) AS result',
                       (operation_id, Jsonb(prepared), metadata['config_digest']))
            credential = self.credentials(identity, connection_id, expected_revision)
            # Renewal happens before any request to the provider's data API, so a
            # failed renewal is a known no-effect outcome like the checks above.
            credential, _ = self.renewed(identity, connection_id, expected_revision, metadata['service'], credential)
        except Exception as exc:
            # The attempt was admitted and charged, but current authority,
            # connection state, the stored credential or the database refused it
            # before any provider request: nothing in this block performs provider
            # I/O. That is a known no-effect outcome; reporting it as UNKNOWN
            # would hold budget forever with nothing to reconcile. Only the trusted
            # SERVICE broker settles attempts; any other caller sees the refusal.
            if identity.get('kind') != 'SERVICE':
                raise
            return self._not_sent(action, operation_id, exc)
        def before_primary():
            # An update's provider preflight GET is not standing authority to
            # mutate afterward. Recheck current task/policy/connection at the
            # primary-call boundary; post-write verification must still finish.
            self._call(identity, 'SELECT to_jsonb(steerarco.service_connection_dispatch(%s,%s,%s,%s,%s)) AS result',
                       (connection_id, int(expected_revision), action, Jsonb(args), operation_id))
            current = self.preflight(identity, connection_id, action, args, expected_revision)
            self._call(identity, 'SELECT to_jsonb(steerarco.service_connection_request_match(%s,%s,%s)) AS result',
                       (operation_id, Jsonb(prepared), current['config_digest']))
        try:
            return adapter.execute(action, args, credential, operation_id, before_primary=before_primary)
        except ProviderError as exc:
            # execute() classifies every failure after its pure argument and
            # credential checks itself; only those pre-I/O checks can raise here.
            if identity.get('kind') != 'SERVICE':
                raise
            return self._not_sent(action, operation_id, exc)

    @staticmethod
    def _not_sent(action, operation_id, exc):
        from .adapters import Outcome
        code = getattr(exc, 'code', None)
        return Outcome('NO_EFFECT', evidence={
            'schema_version': 'steerarco.provider_observation/1', 'observer': 'server_http',
            'action': action, 'operation_id': operation_id,
            'reason': code if isinstance(code, str) else 'DISPATCH_PRECONDITION_FAILED',
            'primary_request_sent': False, 'retry_permitted': False})

    def reconcile(self, identity, connection_id, action, args, operation_id, expected_revision, provider_id=None):
        """Trusted read-only observer after separately charged kernel admission.

        Connection revocation permits this existing-operation observation, not
        another dispatch. Provider identity comes from durable trusted receipts;
        an agent-supplied similar issue or email cannot establish attribution.
        """
        context = self._call(identity,
            'SELECT steerarco.service_connection_reconcile_context(%s,%s,%s,%s,%s) AS result',
            (connection_id, int(expected_revision), action, Jsonb(args), _uuid(operation_id)))
        if provider_id is not None and provider_id != context['provider_id']:
            raise ContractError('RECONCILIATION_PROVIDER_ID_MISMATCH')
        # Historical credentials do not authorize a newly changed verifier to
        # settle old effects. Keep the original outcome/holds until its exact
        # approved adapter source is available again.
        if self.decorate(context['metadata'])['config_digest'] != context['adapter_config_digest']:
            raise ContractError('APPROVED_ADAPTER_CONFIG_CHANGED')
        historical = self.credentials(identity, connection_id, expected_revision, reconciliation_operation=operation_id)
        # The historical grant's own refresh token renews its access in memory
        # (same grant, so continuity needs no further proof). If Google refuses,
        # fall back to the stored token or a proven newer version as before.
        try:
            credential, renewed = self.renewed(identity, connection_id, expected_revision, context['service'], historical)
        except Exception:
            credential, renewed = historical, False
        if renewed:
            credential_revision = str(expected_revision)
        else:
            credential, credential_revision = self._reconciliation_credentials(
                identity, connection_id, action, args, context['metadata'], historical, expected_revision)
        outcome = self.adapter(context['service']).reconcile(
            action, args, credential, operation_id, provider_id=context['provider_id'])
        from dataclasses import replace
        return replace(outcome, evidence={**outcome.evidence,
            'historical_connection_revision': str(expected_revision),
            'credential_revision_used': str(credential_revision),
            'access_renewed': renewed})

    def _reconciliation_credentials(self, identity, connection_id, action, args,
                                    historical_metadata, historical, expected_revision):
        """Observe one admitted operation with a proven renewal of its grant.

        Used when in-memory renewal of the historical grant is unavailable. This
        does not alter immutable versions/bindings, admit a forward action or
        perform provider I/O. An already verified, active newer version may
        supply its access token when account/owner/scopes, OAuth client and
        refresh token prove continuity. Rotation/reconnection without that proof
        stays on the historical credential and may remain uncertain.
        """
        fallback = (historical, str(expected_revision))
        if (historical_metadata['service'] not in ('gmail', 'google_calendar')
                or not historical.get('client_id') or not historical.get('refresh_token')):
            return fallback
        try:
            current = self._read(identity, 'get', connection_id)
            if (int(current['revision']) <= int(expected_revision)
                    or current.get('state') != 'ACTIVE' or current.get('health') != 'HEALTHY'
                    or any(current.get(field) != historical_metadata.get(field)
                           for field in ('tenant_id', 'connection_id', 'service', 'owner_id'))
                    or current['account']['id'] != historical_metadata['account']['id']
                    or set(current['scopes']) != set(historical_metadata['scopes'])):
                return fallback
            # A newer grant cannot bypass current owner/resource/action gates.
            # Disconnection/revocation still permits the original historical
            # observation; it never permits borrowing newer credentials.
            self.preflight(identity, connection_id, action, args,
                           expected_revision=current['revision'])
            candidate = self.credentials(identity, connection_id, current['revision'])
        except (ContractError, KernelError):
            return fallback
        for field in ('client_id', 'refresh_token'):
            value = candidate.get(field)
            if (not isinstance(value, str) or not value
                    or not hmac.compare_digest(historical[field].encode(), value.encode())):
                return fallback
        return candidate, str(current['revision'])
