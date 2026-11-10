"""Immutable simulator verifier v1. Retain this file for already-started work."""
from ..contracts import canonical


def matches(request, record, provider_id=None):
    return (record is not None and record['request_bytes'] == canonical(request)
            and (provider_id is None or record['provider_id'] == provider_id))


def observation(request, record):
    if not matches(request, record):
        return None
    return {'provider_id': record['provider_id'], 'state': record['state'],
        'sequence': record['sequence'], 'event_id': record['provider_id'] + ':' + record['sequence'],
        'fee_minor': '0', 'no_remaining_liability': record['state'] == 'FAILED'}
