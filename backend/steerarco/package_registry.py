"""Approved package registry and durable, untrusted agent proposals.

The API authenticates tenant/principal identities before calling this class. A
proposal never confirms a root, manufactures evidence, or performs an effect.
Installed executable implementations are selected from the operator's catalog;
package data cannot name arbitrary Python modules or gain SQL privileges.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .contracts import ContractError, canonical, uint63
from .database import Database, KernelError, wire


ENVELOPE_SCHEMA = 'steerarco.task_envelope/1'


def validate_envelope(value: dict) -> dict:
    """Validate shape/payload only; current tenant installation is checked by SQL."""
    from .domains import resolve, package_digest
    if (not isinstance(value, dict) or not {'schema_version', 'package', 'payload'} <= set(value)
            or set(value) - {'schema_version', 'package', 'payload', 'model_policy'}
            or value.get('schema_version') != ENVELOPE_SCHEMA):
        raise ContractError('INVALID_TASK_ENVELOPE')
    reference = value.get('package')
    if not isinstance(reference, dict) or set(reference) != {'name', 'version', 'digest'}:
        raise ContractError('INVALID_PACKAGE_REFERENCE')
    implementation = resolve(reference['name'], reference['version'])
    if reference['digest'] != package_digest(implementation.manifest()):
        raise ContractError('PACKAGE_DIGEST_MISMATCH')
    implementation.validate_payload(value['payload'])
    validate_model_policy(value.get('model_policy'))
    if len(canonical(value)) > 65536:
        raise ContractError('TASK_ENVELOPE_TOO_LARGE')
    return deepcopy(value)


def validate_model_policy(policy: dict | None) -> None:
    """Validate endpoint shape; SQL binds disclosure fields to confirmed scope.

    Absence grants no model egress. Policy is immutable envelope data, and only
    human acceptance of that exact envelope binds it to executable authority.
    """
    if policy is None:
        return
    if not isinstance(policy, dict) or set(policy) != {'endpoint', 'model', 'max_output_bytes', 'source_fields'}:
        raise ContractError('INVALID_MODEL_POLICY')
    endpoint = policy['endpoint']
    if (not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048
            or not endpoint.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in endpoint)):
        raise ContractError('INVALID_MODEL_ENDPOINT')
    try:
        parsed = urlsplit(endpoint)
        valid = (parsed.scheme == 'https' and bool(parsed.hostname) and parsed.username is None
                 and parsed.password is None and not parsed.query and not parsed.fragment
                 and parsed.port != 0)
    except ValueError:
        valid = False
    if not valid:
        raise ContractError('INVALID_MODEL_ENDPOINT')
    model = policy['model']
    if not isinstance(model, str) or not 1 <= len(model) <= 128 or any(ord(c) <= 32 or ord(c) == 127 for c in model):
        raise ContractError('INVALID_MODEL_POLICY')
    if not 1 <= uint63(policy['max_output_bytes']) <= 1048576:
        raise ContractError('INVALID_MODEL_POLICY')
    fields = policy['source_fields']
    if (not isinstance(fields, list) or not 1 <= len(fields) <= 64
            or any(not isinstance(field, str) or not field or len(field) > 128 for field in fields)
            or len(set(fields)) != len(fields)):
        raise ContractError('INVALID_MODEL_POLICY')


class PackageRegistry:
    def __init__(self, database: Database | str | None = None):
        self.db = database if isinstance(database, Database) else Database(database)

    def _call(self, tenant: str, actor: str, function: str, *args: Any) -> Any:
        if function not in ('package_registry_command', 'package_registry_read', 'package_registry_proposals'):
            raise ValueError('UNSUPPORTED_COMMAND')
        try:
            with self.db.connection(str(UUID(str(tenant))), str(UUID(str(actor)))) as conn:
                placeholders = ','.join('%s' for _ in args)
                result = conn.execute(f'SELECT steerarco.{function}({placeholders}) AS result', args).fetchone()
                return wire(result['result'])
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.NumericValueOutOfRange,
                psycopg.errors.InvalidTextRepresentation, psycopg.errors.NotNullViolation) as exc:
            raise KernelError('INVALID_SCHEMA') from exc
        except psycopg.errors.ForeignKeyViolation as exc:
            raise KernelError('NOT_FOUND') from exc
        except psycopg.errors.InsufficientPrivilege as exc:
            raise KernelError('POLICY_DENIED') from exc
        except psycopg.errors.UniqueViolation as exc:
            raise KernelError('STATE_CONFLICT') from exc

    def command(self, tenant: str, actor: str, route: str, key: str, payload: dict) -> dict:
        payload = deepcopy(payload)
        if route == 'install':
            from .domains import validate_manifest, package_digest
            payload['manifest'] = validate_manifest(payload['manifest'])
            digest = package_digest(payload['manifest'])
            if 'digest' in payload and payload['digest'] != digest:
                raise ContractError('PACKAGE_DIGEST_MISMATCH')
            payload['digest'] = digest
        elif route == 'propose':
            payload['envelope'] = validate_envelope(payload['envelope'])
        elif route not in ('enable', 'revoke', 'bind', 'continue', 'model_charge', 'observe'):
            raise KernelError('UNSUPPORTED_COMMAND')
        # The same strict no-number semantic profile is applied in PostgreSQL.
        canonical(payload)
        return self._call(tenant, actor, 'package_registry_command', route, key, Jsonb(payload))

    def install(self, tenant: str, actor: str, manifest: dict, key: str) -> dict:
        return self.command(tenant, actor, 'install', key, {'manifest': manifest})

    def propose(self, tenant: str, actor: str, envelope: dict, key: str) -> dict:
        return self.command(tenant, actor, 'propose', key, {'envelope': envelope})

    def bind(self, tenant: str, actor: str, proposal_id: str, root_id: str,
             contract_digest: str, key: str, max_segments: str = '16') -> dict:
        return self.command(tenant, actor, 'bind', key, {
            'proposal_id': proposal_id, 'root_id': root_id,
            'contract_digest': contract_digest, 'max_segments': max_segments})

    def inspect(self, tenant: str, actor: str, entity_id: str,
                kind: str = 'proposal') -> dict:
        return self._call(tenant, actor, 'package_registry_read', kind, str(entity_id))

    def list(self, tenant: str, actor: str) -> list[dict]:
        return self._call(tenant, actor, 'package_registry_read', 'packages', None)

    def check_active(self, tenant: str, actor: str, root_id: str) -> dict:
        return self.inspect(tenant, actor, root_id, 'active')

    def recent_proposals(self, tenant: str, actor: str, limit: int = 10) -> list[dict]:
        """Newest proposals for a tenant owner/admin (the same people who may
        inspect and accept each one by ID). Envelopes remain untrusted data."""
        if not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError('INVALID_LIMIT')
        return self._call(tenant, actor, 'package_registry_proposals', limit)
