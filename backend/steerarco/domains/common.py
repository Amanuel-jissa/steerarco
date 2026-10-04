"""Stable local identities and time helpers shared by domain fixtures."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, NAMESPACE_DNS, uuid5

# Existing qualified recovery action identities shared by controlled document
# domains. Their execution remains the original transactional RecoveryService.
RECOVERY_ACTION_REFS = (
    {'name': 'docs.prepare_recovery', 'version': '1',
     'digest': '2cf01d7f9da84e7bd09d296ab05d57e4edaa9a4d7c5adbe9f4e167697209595b'},
    {'name': 'docs.restore', 'version': '1',
     'digest': '6464488b39d76879f185dfb7284779fb02064f86090c7d78af76a6c8d047a4a6'},
)

def fixture_id(tenant: str, kind: str) -> str:
    return str(uuid5(NAMESPACE_DNS, f'steerarco.fixture:{tenant}:{kind}'))

def child_id(parent: str, kind: str) -> str:
    return str(uuid5(UUID(parent), kind))

def now_plus(seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')

def identities() -> list[dict]:
    return [dict(name=f'Tenant {name.upper()} {kind}', token=f'local-{kind}-{name}',
                 tenant_id=fixture_id(name, 'tenant'), principal_id=fixture_id(name, kind),
                 kind='HUMAN' if kind == 'human' else 'AGENT')
            for name in ('a', 'b') for kind in ('human', 'agent')]
