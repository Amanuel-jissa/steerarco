"""C3: ephemeral execution capability, never a durable command receipt.

Only the trusted broker constructs a permit, after its admission transaction's
commit is acknowledged. This is an accidental-replay boundary inside the trusted
process, not protection against a compromised credential-bearing broker.
"""
from dataclasses import dataclass
from threading import Lock

from .contracts import ContractError


class DispatchPermit:
    """A single use bound to the same live Python invocation and operation."""

    __slots__ = ('_invocation', '_tenant', '_operation', '_used', '_lock')

    def __init__(self, invocation, tenant_id, operation_id):
        self._invocation = invocation
        self._tenant, self._operation = tenant_id, operation_id
        self._used, self._lock = False, Lock()

    def consume(self, invocation, tenant_id, operation_id):
        with self._lock:
            if (invocation is not self._invocation or tenant_id != self._tenant
                    or operation_id != self._operation):
                raise ContractError('DISPATCH_PERMIT_MISMATCH')
            if self._used:
                raise ContractError('DISPATCH_PERMIT_CONSUMED')
            self._used = True

    def __reduce__(self):
        raise TypeError('Dispatch permits cannot be serialized or copied')

    def __copy__(self):
        raise TypeError('Dispatch permits cannot be copied')

    def __deepcopy__(self, memo):
        raise TypeError('Dispatch permits cannot be copied')


@dataclass(frozen=True)
class AdmissionResult:
    status: dict
    permit: DispatchPermit | None = None
