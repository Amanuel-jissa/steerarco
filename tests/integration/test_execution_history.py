"""Terminal report history is read-only evidence, never reopened task authority."""
from __future__ import annotations

from copy import deepcopy
import unittest
from uuid import uuid4

import psycopg

from steerarco.agents import GovernedClient, GovernanceError
from steerarco import fixtures
from tests.integration import test_agent_gateway as gateway


class ExecutionHistoryTests(unittest.TestCase):
    # Reuse lifecycle/helpers explicitly; inheriting AgentGatewayTests would
    # collect its separate acceptance cases a second time.
    launch = classmethod(gateway.AgentGatewayTests.launch.__func__)
    wait_http = classmethod(gateway.AgentGatewayTests.wait_http.__func__)
    tearDownClass = classmethod(gateway.AgentGatewayTests.tearDownClass.__func__)
    owner = classmethod(gateway.AgentGatewayTests.owner.__func__)
    setUp = gateway.AgentGatewayTests.setUp
    tearDown = gateway.AgentGatewayTests.tearDown
    request_envelope = gateway.AgentGatewayTests.request_envelope
    confirmed = gateway.AgentGatewayTests.confirmed
    cleanup_report = gateway.AgentGatewayTests.cleanup_report
    approved = gateway.AgentGatewayTests.approved
    rows = gateway.AgentGatewayTests.rows

    @classmethod
    def setUpClass(cls):
        gateway.AgentGatewayTests.setUpClass.__func__(cls)
        try:
            cls.db.startup_check()
            with psycopg.connect(cls.admin) as conn:
                assert conn.execute("SELECT version FROM steerarco.schema_migrations WHERE version='021_execution_history'").fetchall() == [('021_execution_history',)]
        except Exception:
            cls.tearDownClass()
            raise

    def complete_report(self):
        root, _ = self.confirmed('internal_report', content='Historical approved report '+str(uuid4()))
        prepared = self.client.submit_segment(root, 'report.prepare', {}, key=str(uuid4()))
        self.assertEqual(prepared['status'], 'WAITING_REVIEW')
        stored = self.rows("SELECT plan->'compiled_ir' FROM steerarco.agent_execution_plans WHERE tenant_id=%s AND root_id=%s",
                           (self.human['tenant_id'], root))
        self.assertEqual(len(stored), 1)
        expected = deepcopy(stored[0][0])
        self.assertEqual(self.owner('GET', '/agent/tasks/'+root+'/graph'), expected)
        review, _ = self.approved(root)
        finished = self.client.submit_segment(root, 'report.update', {}, key=str(uuid4()))
        self.assertEqual(finished['status'], 'SUCCEEDED')
        snapshot = self.app.snapshot(self.human, root)
        self.assertEqual(snapshot['roots'][0]['outcome'], 'SUCCEEDED')
        self.assertEqual(snapshot['roots'][0]['lifecycle'], 'QUIESCENT')
        return root, expected, review, snapshot

    def test_completed_report_graph_keeps_exact_ir_and_accounting_without_forward_authority(self):
        root, expected, review, before = self.complete_report()
        for _ in range(2):
            self.assertEqual(self.owner('GET', '/agent/tasks/'+root+'/graph'), expected)
            self.assertEqual(self.client.http.request('GET', '/tasks/'+root+'/graph'), expected)
        after = self.app.snapshot(self.human, root)
        for field in ('roots', 'budgets', 'operations', 'attempts', 'receipts', 'approvals', 'obligations', 'versions'):
            self.assertEqual(after[field], before[field], field)

        # The historical projection cannot authorize new approvals, changed
        # content, another update, or new budget spending on the completed root.
        approval = {field: review[field] for field in ('binding_digest', 'plan_digest', 'challenge')}
        with self.assertRaisesRegex(AssertionError, 'POLICY_DENIED'):
            self.owner('POST', '/agent/tasks/'+root+'/approve', approval)
        for arguments in ({}, {'content': 'Unapproved changed historical payload'}):
            with self.assertRaises(GovernanceError) as denied:
                self.client.submit_segment(root, 'report.update', arguments, key=str(uuid4()))
            self.assertEqual(denied.exception.code, 'POLICY_DENIED')
        final = self.app.snapshot(self.human, root)
        for field in ('roots', 'budgets', 'operations', 'attempts', 'receipts', 'approvals', 'obligations', 'versions'):
            self.assertEqual(final[field], before[field], field)

        with self.db.connection(self.human['tenant_id'], self.human['principal_id']) as conn:
            for privilege in ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE'):
                granted = conn.execute("SELECT has_table_privilege(current_user,'steerarco.agent_execution_plans',%s) AS granted",
                                       (privilege,)).fetchone()['granted']
                self.assertFalse(granted, privilege)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.db.connection(self.human['tenant_id'], self.human['principal_id']) as conn:
                conn.execute('UPDATE steerarco.agent_execution_plans SET plan=plan WHERE root_id=%s', (root,))
        self.traces.append({'test': 'completed_report_execution_history', 'root_id': root,
                            'compiled_ir': expected, 'accounting_unchanged': True, 'forward_authority': False})

    def test_history_checks_current_tenant_and_revoked_reader_permissions(self):
        root, expected, _, before = self.complete_report()
        other_agent = next(i for i in fixtures.identities() if i['token']=='local-agent-b')
        other = GovernedClient(self.base, other_agent['token'])
        with self.assertRaises(GovernanceError) as denied:
            other.http.request('GET', '/tasks/'+root+'/graph')
        self.assertIn(denied.exception.code, {'POLICY_DENIED', 'NOT_FOUND'})
        with self.assertRaisesRegex(psycopg.errors.RaiseException, 'POLICY_DENIED'):
            with self.db.connection(self.other['tenant_id'], self.other['principal_id']) as conn:
                conn.execute('SELECT steerarco.package_execution_history(%s)', (root,))

        # Revoke only this reader and conditionally restore the test mutation;
        # the owner still sees the original historical representation.
        with psycopg.connect(self.admin) as conn:
            revoked = conn.execute('UPDATE steerarco.memberships SET revoked_at=clock_timestamp() WHERE tenant_id=%s AND principal_id=%s AND revoked_at IS NULL RETURNING revoked_at',
                                   (self.agent['tenant_id'], self.agent['principal_id'])).fetchone()[0]
        try:
            with self.assertRaises(GovernanceError) as denied:
                self.client.http.request('GET', '/tasks/'+root+'/graph')
            self.assertEqual(denied.exception.code, 'POLICY_DENIED')
            with self.assertRaisesRegex(psycopg.errors.RaiseException, 'POLICY_DENIED'):
                with self.db.connection(self.agent['tenant_id'], self.agent['principal_id']) as conn:
                    conn.execute('SELECT steerarco.package_execution_history(%s)', (root,))
            self.assertEqual(self.owner('GET', '/agent/tasks/'+root+'/graph'), expected)
            after = self.app.snapshot(self.human, root)
            self.assertEqual(after['budgets'], before['budgets'])
            self.assertEqual(after['operations'], before['operations'])
            self.assertEqual(after['versions'], before['versions'])
        finally:
            with psycopg.connect(self.admin) as conn:
                conn.execute('UPDATE steerarco.memberships SET revoked_at=NULL WHERE tenant_id=%s AND principal_id=%s AND revoked_at=%s',
                             (self.agent['tenant_id'], self.agent['principal_id'], revoked))


if __name__ == '__main__':
    unittest.main()
