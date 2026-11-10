"""Private loopback broker: no human authority credentials, no dynamic commands."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from ..agents.client import JSONHTTP, GovernanceError
from ..contracts import ContractError
from .bundles import Bundles, BundleBroker, new_challenge
from .workflow_runtime import WorkflowRunner


class BrokerClient:
    def __init__(self, origin, token):
        from urllib.parse import urlsplit
        parsed = urlsplit(origin)
        if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.path:
            raise ValueError('PRIVATE_LOOPBACK_BROKER_REQUIRED')
        self.http = JSONHTTP(origin, token, timeout=60)

    def request(self, tenant_id, request_id):
        try:
            return self.http.request('POST', '/internal/request', {
                'tenant_id': str(UUID(tenant_id)), 'request_id': str(UUID(request_id))})
        except GovernanceError as exc:
            raise ContractError(exc.code) from exc


class EvaluationBroker:
    def __init__(self, database, store, provider, services):
        database.require_process_role('broker')
        self.execution = Bundles(database, store, runtime=provider.runtime)
        self.provider, self.services = provider, services
        self.broker = BundleBroker(self.execution, provider)
        self.runner = WorkflowRunner(self.execution, provider)

    def request(self, tenant_id, request_id):
        service = self.services.get(tenant_id)
        if service is None:
            raise ContractError('NOT_FOUND')
        claimed = self.execution._query(service, 'SELECT steerarco.evaluation_claim(%s) AS result', (request_id,))
        if not claimed['fresh']:
            return {'status': 'STATUS_ONLY'}
        job, action = claimed['job'], claimed['action']
        if action == 'prepare':
            self.execution.prepare(service, job['root_id'], job['scope_id'], job['context'],
                'published:' + job['workflow_digest'], 'prepare:' + request_id, new_challenge())
        else:
            # Expired leases are reconciled as unknown; restart never resends.
            snap = self.execution.snapshot(service, job['bundle_id'])
            for op in snap['operations']:
                expiry = op.get('lease_expires_at')
                if (op['state'] == 'ATTEMPT_STARTED' and expiry
                        and datetime.fromisoformat(expiry.replace('Z', '+00:00')) <= datetime.now(timezone.utc)):
                    self.execution.command(service, 'recover', 'recover:' + request_id + ':' + op['operation_id'],
                        {'bundle_id': job['bundle_id'], 'operation_id': op['operation_id']})
            if action == 'run_workflow':
                self.runner.run(service, job['bundle_id'])
            elif action in ('observe_refund', 'observe_notice', 'refresh_payment'):
                method = 'observe' if action == 'observe_refund' else action
                getattr(self.broker, method)(service, job['bundle_id'], request_id)
            else:
                raise ContractError('UNSUPPORTED_COMMAND')
        return {'status': 'RECORDED'}
