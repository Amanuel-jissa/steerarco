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
        return self._post('/internal/request',tenant_id,request_id)

    def fixture(self, tenant_id, request_id):
        return self._post('/internal/fixture',tenant_id,request_id)

    def fixture_stats(self, tenant_id):
        return self._post('/internal/fixture-stats',tenant_id,None)

    def _post(self,path,tenant_id,request_id):
        try:
            return self.http.request('POST', path, {
                'tenant_id': str(UUID(tenant_id)), 'request_id': str(UUID(request_id)) if request_id else None})
        except GovernanceError as exc:
            raise ContractError(exc.code) from exc


class EvaluationBroker:
    def __init__(self, database, store, provider, services):
        database.require_process_role('broker')
        if len(services)!=1: raise ValueError('ONE_TENANT_PER_SIMULATOR_STORE')
        self.execution = Bundles(database, store, runtime=provider.runtime)
        self.provider, self.services = provider, services
        self.broker = BundleBroker(self.execution, provider)
        self.runner = WorkflowRunner(self.execution, provider)

    def fixture_stats(self,tenant_id):
        from ..database import wire
        if tenant_id not in self.services: raise ContractError('NOT_FOUND')
        return wire({'schema_version':'steerarco.simulator/2','profile':'SIMULATOR',
            'physical_mutations':self.provider.counts(),'reads':self.provider.read_counts(),
            'external_test':'NOT_QUALIFIED','production':'DISABLED'})

    def fixture(self,tenant_id,request_id):
        service=self.services.get(tenant_id)
        if service is None: raise ContractError('NOT_FOUND')
        request=self.execution._query(service,'SELECT steerarco.evaluation_fixture_claim(%s) AS result',(request_id,))
        if not request['fresh']: return {'status':'STATUS_ONLY'}
        action,p=request['action'],request['payload']
        if action=='refresh_cases':
            for case in p['cases']:
                c=case['context']
                self.execution.record_case(service,self.provider.inspect_case(c['case_id'],c['eligibility_revision']))
                self.execution.record_resolution(service,self.provider.resolve(c['account'],c['charge']))
        elif action=='fault': self.provider.fault(p['operation_id'],p['mode'])
        elif action=='read_availability': self.provider.read_availability(p['operation_id'],p['available'])
        elif action=='processing': self.provider.processing(p['operation_id'],p['state'])
        elif action=='payment_balance':
            self.provider.payment_state(p['context']['account'],p['context']['charge'],refundable_minor=p['refundable_minor'])
        else: raise ContractError('UNSUPPORTED_COMMAND')
        return {'status':'FIXTURE_UPDATED'}

    def request(self, tenant_id, request_id):
        service = self.services.get(tenant_id)
        if service is None:
            raise ContractError('NOT_FOUND')
        claimed = self.execution._query(service, 'SELECT steerarco.evaluation_claim(%s) AS result', (request_id,))
        if not claimed['fresh']:
            return {'status': 'STATUS_ONLY'}
        job, action = claimed['job'], claimed['action']
        if action == 'prepare':
            if job.get('replaces_bundle') and not job['bundle_id']:
                payload=self.execution.prepare_payload(service,job['root_id'],job['scope_id'],job['context'],
                    'published:'+job['workflow_digest'],new_challenge())
                self.execution.command(service,'reprepare','prepare:'+request_id,{**payload,'old_bundle_id':job['replaces_bundle']})
            else:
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
