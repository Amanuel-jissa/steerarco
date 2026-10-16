"""Actual PostgreSQL pairing races and enrolled-identity governed invoice effects."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import sqlite3
import subprocess
import time
import unittest
from uuid import uuid4

import psycopg

from steerarco.agents import GovernedClient, GovernanceError
from steerarco.contracts import ContractError
from steerarco.enrollment import Enrollment
from tests.integration import test_agent_gateway as gateway


class EnrollmentTests(unittest.TestCase):
    launch = classmethod(gateway.AgentGatewayTests.launch.__func__)
    wait_http = classmethod(gateway.AgentGatewayTests.wait_http.__func__)
    tearDownClass = classmethod(gateway.AgentGatewayTests.tearDownClass.__func__)
    owner = classmethod(gateway.AgentGatewayTests.owner.__func__)
    setUp = gateway.AgentGatewayTests.setUp
    tearDown = gateway.AgentGatewayTests.tearDown
    request_envelope = gateway.AgentGatewayTests.request_envelope
    confirmed = gateway.AgentGatewayTests.confirmed
    approved = gateway.AgentGatewayTests.approved
    rows = gateway.AgentGatewayTests.rows

    @classmethod
    def setUpClass(cls):
        gateway.AgentGatewayTests.setUpClass.__func__(cls)
        cls.enrollment = Enrollment(cls.app)

    def issue(self, *, agent_type='http', identity=None):
        owner = identity or self.human
        result = self.enrollment.mutate(owner, '/enrollment', str(uuid4()),
                                       {'name': 'Qualified test agent', 'agent_type': agent_type, 'server_url': self.base})
        return result, shlex.split(result['command'])[-1]

    def paired(self):
        issued, claim = self.issue()
        device = secrets.token_urlsafe(32)
        requested = self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
        approved = self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                                         {'device_fingerprint': requested['device_fingerprint'], 'expected_revision': requested['revision']})
        identity = self.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
        return issued, claim, device, identity

    def test_pairing_requires_independent_owner_and_redeems_once(self):
        issued, claim = self.issue()
        device = secrets.token_urlsafe(32)
        waiting = self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
        with self.assertRaisesRegex(ContractError, 'PAIRING_APPROVAL_REQUIRED'):
            self.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
        with self.assertRaises(ContractError):
            self.enrollment.mutate(self.agent, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                                   {'device_fingerprint': waiting['device_fingerprint'], 'expected_revision': waiting['revision']})
        with self.assertRaisesRegex(ContractError, 'PAIRING_MISMATCH'):
            self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                                   {'device_fingerprint': '0'*64, 'expected_revision': waiting['revision']})
        self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                               {'device_fingerprint': waiting['device_fingerprint'], 'expected_revision': waiting['revision']})
        identity = self.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
        self.assertTrue(identity['token'].startswith('sa_agent_'))
        self.assertEqual(Enrollment(self.app).authenticate(identity['token'])['principal_id'], identity['agent_id'])
        with self.assertRaisesRegex(ContractError, 'ENROLLMENT_USED'):
            self.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
        membership = self.rows('SELECT principal_kind,role,entitlement FROM steerarco.memberships WHERE principal_id=%s', (identity['agent_id'],))[0]
        self.assertEqual(membership, ('AGENT', 'agent', {'client_ids': [], 'send': False, 'docs': False}))
        hashes = self.rows('SELECT token_hash FROM steerarco.connected_agents WHERE agent_id=%s', (identity['agent_id'],))[0][0]
        self.assertEqual(hashes, hashlib.sha256(identity['token'].encode()).hexdigest())
        self.assertNotIn(identity['token'], json.dumps(self.enrollment.read(self.human, '/agents')))

    def test_expiry_wrong_tenant_and_device_race(self):
        issued, claim = self.issue()
        with self.assertRaisesRegex(ContractError, 'NOT_FOUND'):
            self.enrollment.read(self.other, '/enrollment/'+issued['enrollment_id'])
        devices = [secrets.token_urlsafe(32), secrets.token_urlsafe(32)]
        def attempt(device):
            try:
                return self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
            except ContractError as exc:
                return exc.code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, devices))
        self.assertEqual(sum(isinstance(v, dict) for v in outcomes), 1)
        self.assertIn('PAIRING_MISMATCH', outcomes)
        with psycopg.connect(self.admin) as conn:
            conn.execute("UPDATE steerarco.agent_enrollments SET expires_at=clock_timestamp()-interval '1 second' WHERE enrollment_id=%s", (issued['enrollment_id'],))
        with self.assertRaisesRegex(ContractError, 'ENROLLMENT_EXPIRED'):
            attempt_result = self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': devices[0]})
        self.assertEqual(self.enrollment.read(self.human, '/enrollment/'+issued['enrollment_id'])['state'], 'EXPIRED')

    def test_atomic_redemption_race_has_one_membership_and_no_budget(self):
        issued, claim = self.issue()
        device = secrets.token_urlsafe(32)
        waiting = self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
        self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                               {'device_fingerprint': waiting['device_fingerprint'], 'expected_revision': waiting['revision']})
        def redeem(_):
            try: return self.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
            except ContractError as exc: return exc.code
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(redeem, range(4)))
        self.assertEqual(sum(isinstance(v, dict) for v in results), 1)
        self.assertEqual(results.count('ENROLLMENT_USED'), 3)
        identity = next(v for v in results if isinstance(v, dict))
        self.assertEqual(self.rows('SELECT count(*) FROM steerarco.memberships WHERE principal_id=%s', (identity['agent_id'],))[0][0], 1)
        self.assertEqual(self.rows('SELECT count(*) FROM steerarco.scopes WHERE principal_id=%s', (identity['agent_id'],))[0][0], 0)
        self.assertEqual(self.rows('SELECT count(*) FROM steerarco.agent_enrollment_events WHERE enrollment_id=%s AND kind=\'redeemed\'', (issued['enrollment_id'],))[0][0], 1)

    def test_claim_expiring_during_membership_lock_wait_rolls_back_registration(self):
        issued, claim = self.issue()
        device = secrets.token_urlsafe(32)
        waiting = self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
        self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                               {'device_fingerprint': waiting['device_fingerprint'], 'expected_revision': waiting['revision']})
        with psycopg.connect(self.admin, autocommit=True) as controller:
            controller.execute("SELECT pg_advisory_lock(hashtextextended(%s||'enrolled-membership',0))", (self.human['tenant_id'],))
            try:
                controller.execute("UPDATE steerarco.agent_enrollments SET expires_at=clock_timestamp()+interval '300 milliseconds' WHERE enrollment_id=%s", (issued['enrollment_id'],))
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(self.enrollment.public, '/enrollment/redeem', {'claim': claim, 'device_secret': device})
                    time.sleep(.5)
                    controller.execute("SELECT pg_advisory_unlock(hashtextextended(%s||'enrolled-membership',0))", (self.human['tenant_id'],))
                    with self.assertRaisesRegex(ContractError, 'ENROLLMENT_EXPIRED'):
                        pending.result(timeout=5)
            finally:
                controller.execute("SELECT pg_advisory_unlock(hashtextextended(%s||'enrolled-membership',0))", (self.human['tenant_id'],))
        self.assertEqual(self.rows('SELECT agent_id FROM steerarco.agent_enrollments WHERE enrollment_id=%s', (issued['enrollment_id'],))[0][0], None)
        self.assertEqual(self.rows("SELECT count(*) FROM steerarco.agent_enrollment_events WHERE enrollment_id=%s AND kind='redeemed'", (issued['enrollment_id'],))[0][0], 0)

    def test_revocation_persists_across_restart_and_does_not_erase_history(self):
        _issued, _claim, _device, identity = self.paired()
        with self.assertRaisesRegex(ContractError, 'NOT_FOUND'):
            self.enrollment.mutate(self.other, '/agents/'+identity['agent_id']+'/revoke', str(uuid4()), {'expected_revision': identity['revision']})
        revoked = self.enrollment.mutate(self.human, '/agents/'+identity['agent_id']+'/revoke', str(uuid4()), {'expected_revision': identity['revision']})
        self.assertEqual(revoked['status'], 'REVOKED')
        with self.assertRaisesRegex(ContractError, 'UNAUTHENTICATED'):
            Enrollment(self.app).authenticate(identity['token'])
        with self.assertRaisesRegex(ContractError, 'AGENT_REVOKED'):
            self.enrollment.mutate(self.human, '/agents/'+identity['agent_id']+'/reconnect', str(uuid4()), {'expected_revision': revoked['revision'], 'server_url': self.base})
        self.assertEqual(self.rows('SELECT count(*) FROM steerarco.connected_agents WHERE agent_id=%s', (identity['agent_id'],))[0][0], 1)

    def test_suspend_reconnect_rotates_token_without_resetting_root_scope_or_budgets(self):
        _issued, _claim, _device, identity = self.paired()
        self.client = GovernedClient(self.base, identity['token'])
        root, _ = self.confirmed('invoice')
        before = self.app.snapshot(self.human, root)
        suspended = self.enrollment.mutate(self.human, '/agents/'+identity['agent_id']+'/suspend', str(uuid4()), {'expected_revision': identity['revision']})
        with self.assertRaisesRegex(ContractError, 'UNAUTHENTICATED'):
            self.enrollment.authenticate(identity['token'])
        issued = self.enrollment.mutate(self.human, '/agents/'+identity['agent_id']+'/reconnect', str(uuid4()),
                                        {'expected_revision': suspended['revision'], 'server_url': self.base})
        claim = shlex.split(issued['command'])[-1]
        device = secrets.token_urlsafe(32)
        waiting = self.enrollment.public('/enrollment/device', {'claim': claim, 'device_secret': device})
        self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                               {'device_fingerprint': waiting['device_fingerprint'], 'expected_revision': waiting['revision']})
        reconnected = self.enrollment.public('/enrollment/redeem', {'claim': claim, 'device_secret': device})
        self.assertEqual(reconnected['agent_id'], identity['agent_id'])
        self.assertNotEqual(reconnected['token'], identity['token'])
        with self.assertRaisesRegex(ContractError, 'UNAUTHENTICATED'):
            self.enrollment.authenticate(identity['token'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            authenticated = list(pool.map(lambda _: self.enrollment.authenticate(reconnected['token']), range(8)))
        self.assertTrue(all(v['principal_id'] == identity['agent_id'] for v in authenticated))
        self.assertEqual(GovernedClient(self.base, reconnected['token']).status(root)['root_id'], root)
        after = self.app.snapshot(self.human, root)
        self.assertEqual(after['budgets'], before['budgets'])
        self.assertEqual(after['scopes'], before['scopes'])

    def test_one_command_installer_verifies_artifact_pairs_and_tolerates_repetition(self):
        issued, claim = self.issue()
        home = Path(self.temp.name)/('installer-'+uuid4().hex)
        environment = {**self.env, 'STEERARCO_AGENT_HOME': str(home)}
        process = subprocess.Popen(shlex.split(issued['command']), env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            until = time.monotonic()+10
            while time.monotonic() < until:
                status = self.enrollment.read(self.human, '/enrollment/'+issued['enrollment_id'])
                if status['state'] == 'WAITING_APPROVAL':
                    break
                if process.poll() is not None:
                    stdout, stderr = process.communicate(timeout=2)
                    self.fail('bootstrap exited before pairing: '+stderr+' '+stdout)
                time.sleep(.05)
            self.assertEqual(status['state'], 'WAITING_APPROVAL')
            self.enrollment.mutate(self.human, '/enrollment/'+issued['enrollment_id']+'/approve', str(uuid4()),
                                   {'device_fingerprint': status['device_fingerprint'], 'expected_revision': status['revision']})
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertIn('REGISTERED', stdout)
            artifact = home/'.local/share/steerarco/artifacts'/(issued['artifact']['sha256']+'.pyz')
            self.assertEqual(hashlib.sha256(artifact.read_bytes()).hexdigest(), issued['artifact']['sha256'])
            credential = next((home/'.local/share/steerarco/agents').glob('*/credential.json'))
            record = json.loads(credential.read_bytes())
            self.assertNotIn(record['token'], stdout+stderr)
            self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
            again = subprocess.run(shlex.split(issued['command']), env=environment, capture_output=True, text=True, timeout=10)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(json.loads(credential.read_bytes())['agent_id'], record['agent_id'])
            self.assertEqual(self.rows('SELECT count(*) FROM steerarco.connected_agents WHERE agent_id=%s', (record['agent_id'],))[0][0], 1)
            rpc = subprocess.run([os.sys.executable, str(artifact), 'mcp', '--credential-file', str(credential)], env=environment,
                                 input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', capture_output=True, text=True, timeout=10)
            self.assertEqual(rpc.returncode, 0, rpc.stderr)
            names = {tool['name'] for tool in json.loads(rpc.stdout)['result']['tools']}
            self.assertEqual(names, {'steerarco_context', 'steerarco_packages', 'steerarco_propose_task', 'steerarco_proposal',
                                     'steerarco_status', 'steerarco_observations', 'steerarco_submit_action'})
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)

    def test_new_identity_executes_actual_invoice_only_after_confirmation_and_review(self):
        _issued, _claim, _device, identity = self.paired()
        self.client = GovernedClient(self.base, identity['token'])
        # Merely registering creates no task scope, operation, approval or ledger.
        root, _ = self.confirmed('invoice')
        prepared = self.client.submit_segment(root, 'invoice.prepare', {}, key='prepare-'+root)
        self.assertEqual(prepared['status'], 'WAITING_REVIEW')
        pending = self.client.submit_segment(root, 'invoice.dispatch', {}, key='before-review-'+root)
        self.assertEqual(pending['status'], 'WAITING_REVIEW')
        snapshot = self.app.snapshot(self.human, root)
        self.assertEqual(len(snapshot['approvals']), 0)
        self.assertEqual(len(snapshot['attempts']), 0)
        with self.assertRaises(GovernanceError):
            self.client.http.request('POST', '/tasks/'+root+'/approve', {}, key='self-approval')
        self.approved(root)
        self.client.submit_segment(root, 'invoice.dispatch', {}, key='dispatch-'+root)
        final = self.client.wait_for_review(root, timeout=15, poll_interval=.1)
        self.assertEqual(final['status'], 'SUCCEEDED')
        snapshot = self.app.snapshot(self.human, root)
        op = snapshot['operations'][0]
        with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as conn:
            count, calls = conn.execute('SELECT count(*),max(calls) FROM effects WHERE provider_key=?', (op['provider_key'],)).fetchone()
        self.assertEqual((count, calls), (1, 1))
        self.assertEqual(len(snapshot['attempts']), 1)
        self.assertEqual(len(snapshot['receipts']), 1)
        root_scope = snapshot['roots'][0]['root_scope_id']
        self.assertEqual(next(b['spent'] for b in snapshot['budgets'] if b['scope_id'] == root_scope and b['dimension'] == 'send_ops'), '1')
        agent_scopes = [s['scope_id'] for s in snapshot['scopes'] if s['principal_id'] == identity['agent_id']]
        self.assertEqual(len(agent_scopes), 1)
        self.assertEqual(next(b['spent'] for b in snapshot['budgets'] if b['scope_id'] == agent_scopes[0] and b['dimension'] == 'send_ops'), '1')
        self.traces.append({'test': 'enrolled_agent_invoice', 'root_id': root, 'agent_id': identity['agent_id'], 'provider_effects': '1', 'provider_calls': '1', 'execution': 'LOCAL_FIXTURE_NOT_LIVE'})


if __name__ == '__main__':
    unittest.main()
