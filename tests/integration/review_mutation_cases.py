"""Actual broker boundary fault assertions; mix into the existing real fixture suite."""
from copy import deepcopy
import sqlite3
from unittest.mock import patch
from steerarco.broker import Broker
from steerarco.contracts import ContractError
from steerarco.database import Database


class ReviewMutationCases:
    def test_broker_material_mutations_never_start_attempt_or_call_provider(self):
        root, details = self.draft()
        operation = self.approve_start(root, details)
        broker_db = Database(self.dsns['broker'])
        broker = Broker(broker_db, self.store, self.env['FAKE_PROVIDER_URL'])
        read_snapshot = broker_db.snapshot
        cases = [
            ('CC', 'manifest', 'cc', ['other@example.test']),
            ('BCC', 'manifest', 'bcc', ['other@example.test']),
            ('action_version', 'action', 'version', '2'),
            ('approval_attempt_limit', 'approval', 'max_attempts', '0'),
            ('approval_byte_limit', 'approval', 'max_request_bytes', '0'),
            ('approval_retry_cutoff', 'approval', 'retry_until', '2000-01-01T00:00:00.000000Z'),
        ]
        observed = []
        for name, section, field, value in cases:
            with self.subTest(mutation=name):
                # Inject a malformed read projection at the independent broker
                # validator boundary. The actual PostgreSQL records, immutable
                # triggers, approvals, store bytes and provider remain unchanged.
                def corrupted(*args, **kwargs):
                    snapshot = deepcopy(read_snapshot(*args, **kwargs))
                    current = next(row for row in snapshot['operations'] if row['operation_id'] == operation['operation_id'])
                    if section == 'approval':
                        next(row for row in snapshot['approvals'] if row['operation_id'] == operation['operation_id'])[field] = value
                    elif section == 'action':
                        current['binding']['action'][field] = value
                    else:
                        current[section][field] = value
                    return snapshot
                with patch.object(broker_db, 'snapshot', side_effect=corrupted):
                    with self.assertRaises(ContractError) as rejection:
                        broker.dispatch(operation['tenant_id'], operation['operation_id'])
                actual = self.app.details(self.human, root)
                self.assertEqual(actual['attempts'], [])
                self.assertEqual(actual['operations'][0]['binding'], operation['binding'])
                self.assertEqual(actual['operations'][0]['state'], 'DISPATCH_COMMITTED')
                with sqlite3.connect(self.env['FAKE_PROVIDER_DB']) as connection:
                    effects, calls = connection.execute('SELECT count(*),coalesce(sum(calls),0) FROM effects WHERE provider_key=?', (operation['provider_key'],)).fetchone()
                self.assertEqual((effects, calls), (0, 0))
                observed.append({'mutation': name, 'reason': rejection.exception.code, 'durable_attempts': '0', 'provider_effects': '0', 'provider_calls': '0'})
        self.traces.append({'test': 'broker_material_binding_mutations', 'root_id': root, 'operation_id': operation['operation_id'], 'fault_boundary': 'broker database read projection; immutable storage rows preserved', 'checks': observed})
        from tests.integration.test_workflow import envelope
        self.command('/tasks/' + root + '/cancel', envelope({'recovery_choice': 'REVOKE_RESTORE', 'reason': 'End the isolated rejected-mutation fixture without dispatch.'}))
