"""Compatibility exports for the invoice domain execution verifier.

The generic engine validates typed IR independently; this verifier pins the
versioned invoice rendering and exact fake-provider request contract.
"""
from .domains.invoice.execution import (
    sha256, request_commitment, referenced_blobs, validate_operation_execution,
)
