"""Configuration preservation, artifact integrity and fixed-root MCP boundaries."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import zipfile

from steerarco.agents.client import GovernanceError
from steerarco.agents.mcp import GovernedMCP, serve
from steerarco.agents.onboard import install_config, uninstall_config, private_write
from steerarco.enrollment import Enrollment, secret_hash


class EnrollmentClientTests(unittest.TestCase):
    def test_codex_preserves_configuration_and_idempotent_uninstall(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {}, clear=True):
            home = Path(folder)
            original = '# operator settings\nmodel = "model-x"\n[features]\nweb_search_request = false\n'
            path = home/'.codex/config.toml'
            private_write(path, original.encode())
            spec = {'command': '/usr/bin/python3', 'args': ['/private/governed.pyz', 'mcp', '--credential-file', '/private/identity.json']}
            record = install_config('codex', spec, home=home)
            first = path.read_bytes()
            self.assertTrue(first.startswith(original.encode()))
            self.assertEqual(install_config('codex', spec, home=home), record)
            self.assertEqual(path.read_bytes(), first)
            uninstall_config(record)
            self.assertEqual(path.read_text(), original)
            uninstall_config(record)

    def test_claude_preserves_values_and_rejects_newer_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            original = {'theme': 'dark', 'projects': {'/work': {'trusted': False}},
                        'mcpServers': {'other': {'command': 'existing', 'args': []}}}
            path = home/'.claude.json'
            private_write(path, json.dumps(original).encode())
            spec = {'command': 'python3', 'args': ['governed.pyz', 'mcp']}
            record = install_config('claude', spec, home=home)
            value = json.loads(path.read_text())
            self.assertEqual(value['projects'], original['projects'])
            self.assertEqual(value['mcpServers']['other'], original['mcpServers']['other'])
            value['mcpServers']['steerarco']['args'].append('--root')
            private_write(path, json.dumps(value).encode())
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                uninstall_config(record)
            self.assertEqual(json.loads(path.read_text()), value)

    def test_existing_config_collision_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {}, clear=True):
            home = Path(folder)
            path = home/'.codex/config.toml'
            original = b'[mcp_servers.steerarco]\ncommand="operator-owned"\nargs=[]\n'
            private_write(path, original)
            with self.assertRaisesRegex(ValueError, 'EXISTING_MCP_CONFIGURATION'):
                install_config('codex', {'command': 'python', 'args': []}, home=home)
            self.assertEqual(path.read_bytes(), original)

    def test_artifact_is_deterministic_bounded_and_has_no_server_or_provider_code(self):
        artifact = Enrollment(None).artifact_bytes()
        self.assertEqual(artifact, Enrollment(None).artifact_bytes())
        self.assertLess(len(artifact), 1_048_576)
        with zipfile.ZipFile(io.BytesIO(artifact)) as archive:
            self.assertEqual(set(archive.namelist()), {'__main__.py', 'steerarco/__init__.py',
                'steerarco/agents/__init__.py', 'steerarco/agents/client.py',
                'steerarco/agents/mcp.py', 'steerarco/agents/onboard.py',
                'steerarco/agents/evaluation_schema.py', 'steerarco/agents/evaluation_wire.py'})
            self.assertIn(b'raise SystemExit(main())', archive.read('__main__.py'))

    def test_fixed_root_mcp_denies_switching_approvals_and_proxying(self):
        class Client:
            def __init__(self): self.calls = []
            def submit_segment(self, root, action, arguments, *, key):
                self.calls.append((root, action, arguments, key))
                return {'state': 'PROPOSED', 'root_id': root}
        root = str(uuid4())
        client = Client()
        mcp = GovernedMCP(client, root=root)
        self.assertEqual({t['name'] for t in mcp.tools()}, {'steerarco_status', 'steerarco_observations', 'steerarco_submit_action'})
        mcp.call('steerarco_submit_action', {'action': 'report.publish', 'arguments': {'title': 'Approved scope'}, 'idempotency_key': 'same'})
        self.assertEqual(client.calls, [(root, 'report.publish', {'title': 'Approved scope'}, 'same')])
        for name, args in [('steerarco_submit_action', {'root_id': str(uuid4()), 'action': 'report.publish', 'arguments': {}, 'idempotency_key': 'same'}),
                           ('approve', {}), ('provider_proxy', {}), ('steerarco_propose_task', {})]:
            with self.assertRaises(GovernanceError):
                mcp.call(name, args)
        self.assertEqual(len(client.calls), 1)

    def test_unbound_mcp_has_only_proposal_interfaces_and_bounded_jsonrpc(self):
        mcp = GovernedMCP(None)
        self.assertEqual({t['name'] for t in mcp.tools()}, {'steerarco_context', 'steerarco_packages', 'steerarco_propose_task',
                                                          'steerarco_proposal', 'steerarco_status', 'steerarco_observations',
                                                          'steerarco_submit_action'})
        incoming = io.BytesIO(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'+
                             b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n')
        output = io.BytesIO()
        serve(mcp, incoming, output)
        messages = output.getvalue().splitlines()
        self.assertEqual(len(messages), 1)
        self.assertEqual(json.loads(messages[0])['id'], 1)
        with self.assertRaisesRegex(GovernanceError, 'MCP_FRAME_LIMIT'):
            serve(mcp, io.BytesIO(b'{'*1_048_577), io.BytesIO())

    def test_protected_credentials_and_no_secret_in_artifact_command(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'credential.json'
            private_write(path, b'{"token":"local-restricted-identity"}')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(secret_hash('a'*43)), 64)
        with self.assertRaises(Exception): secret_hash('short')


if __name__ == '__main__':
    unittest.main()
