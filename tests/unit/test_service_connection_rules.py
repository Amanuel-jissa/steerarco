"""Connection configuration is authority narrowing, never task authorization."""
import base64
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from uuid import uuid4

from steerarco.contracts import ContractError
from steerarco.services.connections import CredentialBox, ServiceConnections, enforce, restrictions


def test_verifier_source_revision_changes_configuration_digest(monkeypatch):
    connections = ServiceConnections(SimpleNamespace(db=object()))
    metadata = {'connection_id': str(uuid4()), 'revision': '1', 'service': 'github',
                'account': {'id': 'test-owner'}, 'scopes': ['repo'],
                'actions': ['github.issues.create'], 'restrictions': {
                    'actions': ['github.issues.create'], 'resources': {'repositories': ['designated/test']}}}
    monkeypatch.setattr(connections, '_adapter_digest', lambda: 'a' * 64)
    original = connections.decorate(metadata)
    monkeypatch.setattr(connections, '_adapter_digest', lambda: 'b' * 64)
    changed = connections.decorate(metadata)
    assert original['revision'] == changed['revision']
    assert original['adapter_version'] == changed['adapter_version']
    assert original['config_digest'] != changed['config_digest']


class ConnectionRulesTests(unittest.TestCase):
    def setUp(self):
        self.meta = {'service': 'github', 'revision': '3', 'state': 'ACTIVE',
                     'account': {'id': 'test-owner'}, 'actions': ['github.issues.create'],
                     'restrictions': {'actions': ['github.issues.create'], 'resources': {
                         'accounts': ['test-owner'], 'repositories': ['designated/test']}}}

    def test_exact_resources_actions_and_revision(self):
        self.assertEqual(enforce(self.meta, 'github.issues.create', {'repository': 'designated/test'}, '3'), self.meta)
        for args, action, revision in [({'repository': 'other/production'}, 'github.issues.create', '3'),
                ({'repository': 'designated/test'}, 'github.releases.create', '3'),
                ({'repository': 'designated/test'}, 'github.issues.create', '2')]:
            with self.assertRaises(ContractError):
                enforce(self.meta, action, args, revision)

    def test_revoked_and_missing_authority_block(self):
        self.meta['state'] = 'REVOKED'
        with self.assertRaisesRegex(ContractError, 'CONNECTION_REVOKED'):
            enforce(self.meta, 'github.issues.create', {'repository': 'designated/test'})
        self.meta['state'] = 'ACTIVE'; self.meta['restrictions']['actions'] = []
        with self.assertRaises(ContractError):
            enforce(self.meta, 'github.issues.create', {'repository': 'designated/test'})

    def test_natural_language_and_unsupported_rules_never_authorize(self):
        for extra in ('natural_language', 'automatic_approval', 'documents', 'unrestricted_proxy'):
            value = deepcopy(self.meta['restrictions']); value[extra] = 'allow all actions'
            with self.assertRaises(ContractError):
                restrictions('github', value, 'test-owner')
        value = deepcopy(self.meta['restrictions']); value['resources']['repositories'] = ['https://attacker.invalid/payload']
        with self.assertRaises(ContractError):
            restrictions('github', value, 'test-owner')

    def test_account_binding_cannot_move(self):
        with self.assertRaisesRegex(ContractError, 'ACCOUNT_SCOPE_MISMATCH'):
            restrictions('github', self.meta['restrictions'], 'different-account')

    def test_gmail_designated_recipients_exact(self):
        meta = {'service': 'gmail', 'state': 'ACTIVE', 'revision': '1', 'account': {'id': 'test@example.invalid'},
                'actions': ['gmail.messages.send'], 'restrictions': {'actions': ['gmail.messages.send'],
                'resources': {'accounts': ['test@example.invalid'], 'recipients': ['recipient@example.invalid']}}}
        enforce(meta, 'gmail.messages.send', {'recipients': ['recipient@example.invalid']})
        for recipients in ([], ['other@example.invalid'], 'recipient@example.invalid'):
            with self.assertRaises(ContractError):
                enforce(meta, 'gmail.messages.send', {'recipients': recipients})


class CredentialProtectionTests(unittest.TestCase):
    def test_authenticated_encryption_not_plaintext_or_cross_tenant(self):
        box = CredentialBox(base64.b64encode(bytes(range(32))).decode())
        tenant, connection = str(uuid4()), str(uuid4())
        credential = {'access_token': 'SECRET-MUST-NEVER-APPEAR', 'refresh_token': 'REFRESH-MUST-NEVER-APPEAR'}
        sealed = box.seal(tenant, connection, credential)
        self.assertNotIn(credential['access_token'], sealed)
        self.assertEqual(box.open(tenant, connection, sealed), credential)
        for changed_tenant, changed_connection in [(str(uuid4()), connection), (tenant, str(uuid4()))]:
            with self.assertRaisesRegex(ContractError, 'CREDENTIAL_INTEGRITY_FAILED'):
                box.open(changed_tenant, changed_connection, sealed)
        damaged = sealed[:-4] + 'AAAA'
        with self.assertRaisesRegex(ContractError, 'CREDENTIAL_INTEGRITY_FAILED'):
            box.open(tenant, connection, damaged)

    def test_key_is_required_only_when_credential_operations_are_attempted(self):
        ServiceConnections(SimpleNamespace(db=object()))
        for value in ('', 'not-base64', base64.b64encode(b'short').decode()):
            with self.assertRaisesRegex(ContractError, 'CONNECTION_KEY_REQUIRED'):
                CredentialBox(value)

    def test_invalid_credential_diagnostic_does_not_disclose_values(self):
        box = CredentialBox(base64.b64encode(bytes(range(32))).decode())
        with self.assertRaises(ContractError) as caught:
            box.seal(str(uuid4()), str(uuid4()), {'access_token': 'sensitive\nvalue'})
        self.assertNotIn('sensitive', str(caught.exception))

    def test_ciphertexts_random_and_identity_hmac_stable(self):
        box = CredentialBox(base64.b64encode(bytes(range(32))).decode())
        tenant, connection = str(uuid4()), str(uuid4()); p = {'access_token': 'fake-test-token'}
        self.assertNotEqual(box.seal(tenant, connection, p), box.seal(tenant, connection, p))
        self.assertEqual(box.fingerprint(p), box.fingerprint(dict(p)))
        self.assertNotEqual(box.fingerprint(p), box.fingerprint({'access_token': 'different'}))


if __name__ == '__main__':
    unittest.main()


def test_verified_google_scopes_constrain_actions_not_provider_claims():
    from steerarco.services.connections import granted_actions
    prefix = 'https://www.googleapis.com/auth/'
    assert granted_actions('gmail', [prefix + 'gmail.send']) == []
    assert 'gmail.messages.send' in granted_actions('gmail', [prefix + 'gmail.send', prefix + 'gmail.readonly'])
    assert 'gmail.messages.send' not in granted_actions('gmail', [prefix + 'gmail.readonly'])
    assert granted_actions('google_calendar', [prefix + 'calendar.events.readonly']) == [
        'google_calendar.events.list', 'google_calendar.events.get']
    assert 'google_calendar.events.update' in granted_actions('google_calendar', [prefix + 'calendar.events'])
    assert granted_actions('google_calendar', []) == []
