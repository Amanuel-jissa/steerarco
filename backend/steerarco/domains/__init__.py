"""Trusted, versioned domain implementation catalog.

This catalog selects executable code already installed by the operator. Tenant
installation/approval is a separate durable registry gate. Imported manifests
never become Python imports, paths, credentials, or authority assertions.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path
from typing import Protocol

from ..contracts import ContractError, canonical, semantic_digest, validate_record


class DomainImplementation(Protocol):
    def manifest(self) -> dict: ...
    def validate_payload(self, payload: dict) -> dict: ...
    def contract(self, tenant: str, owner: str, root: str, payload: dict) -> dict: ...
    def domain(self) -> dict: ...
    def actions(self) -> list[dict]: ...
    def pddl(self) -> dict: ...


def source_digest(directory: Path) -> str:
    """Pin reviewed implementation assets, excluding runtime caches."""
    records = {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(directory.rglob('*'))
               if p.is_file() and '__pycache__' not in p.parts
               and p.suffix in ('.py', '.pddl', '.json')}
    return semantic_digest('package-source', records)


def resolve(name: str, version: str = '1') -> DomainImplementation:
    # Adding an installed implementation modifies this catalog, never authority,
    # accounting, scheduler or native validator algorithms.
    from . import invoice, internal_report, issue_triage, service_workflow
    implementations = {('invoice', '1'): invoice, ('internal_report', '1'): internal_report,
                       ('issue_triage', '1'): issue_triage, ('service_workflow', '1'): service_workflow}
    if not isinstance(name, str) or not isinstance(version, str):
        raise ContractError('UNREGISTERED_DOMAIN_PACKAGE')
    implementation = implementations.get((name, version))
    if implementation is None:
        raise ContractError('UNREGISTERED_DOMAIN_PACKAGE')
    return implementation


def validate_manifest(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ContractError('INVALID_DOMAIN_PACKAGE')
    expected = resolve(value.get('name'), value.get('version')).manifest()
    if canonical(value) != canonical(expected):
        raise ContractError('UNREVIEWED_DOMAIN_PACKAGE')
    validate_record(value['domain'], 'DomainManifest')
    for action in value['actions']:
        validate_record(action, 'ActionManifest')
    return deepcopy(value)


def package_digest(value: dict) -> str:
    return semantic_digest('domain-package', validate_manifest(value))


def available() -> list[dict]:
    """Candidate package metadata; availability is not tenant approval."""
    return [resolve(name).manifest() for name in ('invoice', 'internal_report', 'issue_triage', 'service_workflow')]


def legacy_projection_queries() -> dict[str, str]:
    """Static installed compatibility declarations, never request-supplied SQL."""
    return resolve('invoice').read_projection_queries()
