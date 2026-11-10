"""Bounded published-program execution on the existing exact bundle broker.

SQL derives control outcomes, checks the cursor at final admission and retains
every step. This interpreter neither grants authority nor recreates permits.
"""
import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from ..contracts import ContractError
from ..database import KernelError
from .blocks import REGISTRY_DIGEST
from .bundles import BundleBroker
from .workflows import compile_workflow, compiler_digest


def installed_version(execution, identity, workflow):
    if not re.fullmatch(r'published:[0-9a-f]{64}', workflow):
        raise ContractError('UNSUPPORTED_WORKFLOW')
    version = execution._query(identity, 'SELECT steerarco.workflow_read(%s,%s) AS result',
                               ('version', workflow[10:]))
    if version['revocation']:
        raise ContractError('WORKFLOW_REVOKED')
    if version['compiler_digest'] != compiler_digest() or version['registry_digest'] != REGISTRY_DIGEST:
        raise ContractError('WORKFLOW_REPREPARATION_REQUIRED')
    # Independently validate stored meaning too; SQL configuration cannot load
    # executable code, and the client cannot submit a validation certificate.
    compiled = compile_workflow(version['program'])
    if compiled != version['compiled']:
        raise ContractError('PUBLISHED_VALIDATION_MISMATCH')
    return version


class WorkflowRunner:
    def __init__(self, execution, provider):
        self.execution = execution
        self.provider = provider
        self.broker = BundleBroker(execution, provider)

    def step(self, identity, route, bundle_id, revision, *, key=None, **extra):
        return self.execution._query(identity, 'SELECT steerarco.workflow_step(%s,%s,%s) AS result',
            (route, key or str(uuid4()), Jsonb({'bundle_id': bundle_id, 'expected_revision': revision, **extra})))

    def run(self, identity, bundle_id):
        initial = self.execution.snapshot(identity, bundle_id)
        installed_version(self.execution, identity, initial['bundle']['body']['workflow'])
        for _ in range(256):
            snap = self.execution.snapshot(identity, bundle_id)
            run = snap['workflow_run']
            if run['state'] != 'RUNNING':
                return self.execution.view(identity, bundle_id)
            item = snap['workflow_node']; name = item['block']['name']
            key = f"workflow:{bundle_id}:{run['revision']}"
            try:
                if name == 'approval.exact':
                    if not snap['approval'] or any(o['state'] == 'PROPOSED' for o in snap['operations']):
                        return self.execution.view(identity, bundle_id)
                elif name == 'payment.inspect':
                    admission = self.step(identity, 'inspect_admit', bundle_id, run['revision'], key=key)
                    if admission['fresh']:
                        # An acknowledged read admission permits this invocation
                        # to read once. Replayed/lost replies never retry the read.
                        context = snap['bundle']['body']['context']
                        try:
                            observed = self.provider.resolve(context['account'], context['charge'])
                        except (ConnectionError, TimeoutError, ContractError):
                            observed = None
                        self.step(identity, 'inspect_record', bundle_id, run['revision'], key=key, observed=observed)
                elif name in ('refund.create', 'notice.send'):
                    # Worker identity is part of the admitted request. Independent
                    # workers use separate command keys and compete for the same
                    # single right; they do not reuse a differently bound receipt.
                    self.broker.dispatch(identity, bundle_id, 'refund' if name == 'refund.create' else 'notice',
                                         key + ':' + self.broker.worker_id)
                elif name == 'refund.observe':
                    self.broker.observe(identity, bundle_id, key)
                self.step(identity, 'advance', bundle_id, run['revision'], key=key)
            except KernelError as exc:
                if exc.code == 'INSPECTION_PENDING':
                    return self.execution.view(identity, bundle_id)
                if exc.code == 'VERSION_CHANGED' or (exc.code == 'INVOCATION_CONSUMED' and name in ('refund.create', 'notice.send')):
                    continue  # another worker advanced; refresh authoritative state
                raise
        raise ContractError('WORKFLOW_STEP_LIMIT')
