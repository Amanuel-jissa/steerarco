"""Real file effects for config-preserving fixed-root binding; no provider access."""
from contextlib import contextmanager
import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from uuid import uuid4

from steerarco.agents import onboard
from steerarco.enrollment import Enrollment


class AgentBindingTests(unittest.TestCase):
    @contextmanager
    def fixture(self, agent_type='codex', *, root=None):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            with patch.dict('os.environ', {'CODEX_HOME': str(home / '.codex')}):
                credential = home / 'agent' / 'credential.json'
                onboard.private_write(credential, b'{"token":"fixture-never-used"}')
                path = onboard.config_path(agent_type, home)
                original = (b'model = "safe"\n# retain operator whitespace\n'
                            b'[mcp_servers.other]\ncommand = "other"\nargs = []\n')
                if agent_type == 'claude':
                    original = json.dumps({'theme': 'dark', 'mcpServers': {
                        'other': {'command': 'other', 'args': []}}}).encode()
                onboard.private_write(path, original)
                spec = onboard.invocation(credential, artifact=home / 'pinned.pyz', root=root)
                record = onboard.install_config(agent_type, spec, home=home)
                record_path = credential.parent / 'installation.json'
                onboard.private_write(record_path, json.dumps(record).encode())
                yield path, record, record_path, credential

    def add_tools(self, path, *, inside=False):
        settings = ('\n[mcp_servers.steerarco.tools.steerarco_submit_action]\n'
                    'approval_mode = "prompt"\noutput_token_limit = 12000\n')
        text = path.read_text()
        if inside:
            text = text.replace(onboard.END, settings + onboard.END)
        else:
            text += settings
        onboard.private_write(path, text.encode())

    def test_bind_adds_root_and_preserves_unrelated_bytes_and_protected_backup(self):
        with self.fixture() as (path, record, _, credential):
            original = path.read_bytes()
            root = str(uuid4())
            updated = onboard.bind_config(record, root)
            old_array = json.dumps(record['spec']['args']).encode()
            new_array = json.dumps(updated['spec']['args']).encode()
            self.assertEqual(path.read_bytes(), original.replace(old_array, new_array, 1))
            self.assertEqual(updated['spec']['args'][-2:], ['--root', root])
            backup = path.parent / ('.steerarco-backup-' + hashlib.sha256(original).hexdigest())
            self.assertEqual(backup.read_bytes(), original)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertEqual(credential.read_bytes(), b'{"token":"fixture-never-used"}')

    def test_tools_added_after_managed_end_are_preserved_across_rebinding(self):
        with self.fixture(root=str(uuid4())) as (path, record, _, _):
            self.add_tools(path)
            before = tomllib.loads(path.read_text())
            root = str(uuid4())
            updated = onboard.bind_config(record, root)
            expected = copy.deepcopy(before)
            expected['mcp_servers']['steerarco']['args'] = updated['spec']['args']
            self.assertEqual(tomllib.loads(path.read_text()), expected)
            self.assertNotIn('tools', updated['spec'])
            self.assertTrue(path.read_text().endswith('output_token_limit = 12000\n'))
            another = onboard.bind_config(updated, str(uuid4()))
            self.assertEqual(tomllib.loads(path.read_text())['mcp_servers']['steerarco']['tools'],
                             before['mcp_servers']['steerarco']['tools'])
            self.assertEqual(another['spec']['args'].count('--root'), 1)

    def test_tools_added_inside_managed_span_are_preserved(self):
        with self.fixture() as (path, record, _, _):
            self.add_tools(path, inside=True)
            before = path.read_bytes()
            updated = onboard.bind_config(record, str(uuid4()))
            self.assertEqual(path.read_bytes(), before.replace(
                json.dumps(record['spec']['args']).encode(),
                json.dumps(updated['spec']['args']).encode(), 1))

    def test_native_allowlists_timeouts_and_approval_modes_are_preserved(self):
        with self.fixture() as (path, record, _, _):
            text = path.read_text().replace(onboard.END,
                'enabled_tools = ["steerarco_status"]\n'
                'disabled_tools = ["steerarco_submit_action"]\n'
                'default_tools_approval_mode = "prompt"\n'
                'tool_timeout_sec = 45\n' + onboard.END)
            onboard.private_write(path, text.encode())
            before = tomllib.loads(text)['mcp_servers']['steerarco']
            updated = onboard.bind_config(record, str(uuid4()))
            after = tomllib.loads(path.read_text())['mcp_servers']['steerarco']
            self.assertEqual({k: v for k, v in after.items() if k != 'args'},
                             {k: v for k, v in before.items() if k != 'args'})
            self.assertEqual(after['args'], updated['spec']['args'])

    def test_multiline_array_and_quoted_closing_bracket(self):
        with self.fixture() as (path, record, _, _):
            spec = dict(record['spec'], args=record['spec']['args'] + ['path]with-bracket'])
            original = path.read_text().replace(json.dumps(record['spec']['args']),
                '[\n' + ''.join('  ' + json.dumps(v) + ', # preserved source input\n'
                               for v in spec['args']) + '] # retain trailing comment')
            onboard.private_write(path, original.encode())
            record = dict(record, spec=spec)
            updated = onboard.bind_config(record, str(uuid4()))
            self.assertEqual(tomllib.loads(path.read_text())['mcp_servers']['steerarco']['args'],
                             updated['spec']['args'])
            self.assertIn('] # retain trailing comment', path.read_text())

    def test_repeated_bind_is_byte_idempotent(self):
        with self.fixture() as (path, record, _, _):
            self.add_tools(path)
            root = str(uuid4())
            updated = onboard.bind_config(record, root)
            original = path.read_bytes()
            backups = sorted(path.parent.glob('.steerarco-backup-*'))
            self.assertEqual(onboard.bind_config(updated, root), updated)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(sorted(path.parent.glob('.steerarco-backup-*')), backups)

    def test_idempotent_bind_still_requires_managed_markers(self):
        root = str(uuid4())
        with self.fixture(root=root) as (path, record, _, _):
            text = path.read_text().replace(onboard.END, '')
            onboard.private_write(path, text.encode())
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                onboard.bind_config(record, root)
            self.assertEqual(path.read_text(), text)

    def test_changed_command_blocks_without_any_file_effect(self):
        with self.fixture() as (path, record, record_path, _):
            text = path.read_text().replace(json.dumps(record['spec']['command']), '"operator-changed"')
            onboard.private_write(path, text.encode())
            original_record = record_path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                onboard.bind_config(record, str(uuid4()))
            self.assertEqual(path.read_text(), text)
            self.assertEqual(record_path.read_bytes(), original_record)

    def test_changed_credential_argument_blocks_without_adopting_new_invocation(self):
        with self.fixture() as (path, record, _, _):
            arguments = list(record['spec']['args'])
            arguments[-1] = '/other/credential.json'
            text = path.read_text().replace(json.dumps(record['spec']['args']), json.dumps(arguments))
            onboard.private_write(path, text.encode())
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                onboard.bind_config(record, str(uuid4()))
            self.assertEqual(path.read_text(), text)

    def test_changed_old_root_blocks_even_with_added_tools(self):
        with self.fixture(root=str(uuid4())) as (path, record, _, _):
            self.add_tools(path)
            text = path.read_text().replace(record['spec']['args'][-1], str(uuid4()))
            onboard.private_write(path, text.encode())
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                onboard.bind_config(record, str(uuid4()))
            self.assertEqual(path.read_text(), text)

    def test_missing_duplicate_or_reversed_markers_block_without_writes(self):
        for change in ('missing', 'duplicate', 'reversed'):
            with self.subTest(change=change), self.fixture() as (path, record, _, _):
                text = path.read_text()
                if change == 'missing':
                    text = text.replace(onboard.END, '')
                elif change == 'duplicate':
                    text += '\n' + onboard.START + '\n'
                else:
                    text = text.replace(onboard.START, 'SWAP').replace(onboard.END, onboard.START).replace('SWAP', onboard.END)
                onboard.private_write(path, text.encode())
                with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                    onboard.bind_config(record, str(uuid4()))
                self.assertEqual(path.read_text(), text)

    def test_concurrent_newer_configuration_is_preserved(self):
        with self.fixture() as (path, record, _, _):
            newer = path.read_bytes().replace(b'model = "safe"', b'model = "newer"')
            writer = onboard.private_write
            def intervene(target, data):
                writer(target, data)
                if Path(target).name.startswith('.steerarco-backup-'):
                    writer(path, newer)
            with patch.object(onboard, 'private_write', side_effect=intervene):
                with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                    onboard.bind_config(record, str(uuid4()))
            self.assertEqual(path.read_bytes(), newer)

    def test_symlink_configuration_is_rejected_without_changing_target(self):
        with self.fixture() as (path, record, _, _):
            target = path.with_name('operator.toml')
            original = path.read_bytes()
            path.rename(target)
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'SYMLINK_DENIED'):
                onboard.bind_config(record, str(uuid4()))
            self.assertEqual(target.read_bytes(), original)

    def test_claude_native_settings_and_other_servers_survive(self):
        with self.fixture('claude') as (path, record, _, _):
            before = json.loads(path.read_text())
            before['mcpServers']['steerarco']['disabled'] = True
            onboard.private_write(path, json.dumps(before).encode())
            updated = onboard.bind_config(record, str(uuid4()))
            expected = copy.deepcopy(before)
            expected['mcpServers']['steerarco']['args'] = updated['spec']['args']
            self.assertEqual(json.loads(path.read_text()), expected)

    def test_uninstall_still_rejects_native_settings_it_does_not_own(self):
        with self.fixture() as (path, record, _, _):
            self.add_tools(path)
            updated = onboard.bind_config(record, str(uuid4()))
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                onboard.uninstall_config(updated)
            self.assertEqual(path.read_bytes(), original)

    def test_invalid_root_never_changes_configuration_or_credential(self):
        with self.fixture() as (path, record, _, credential):
            original = path.read_bytes()
            secret = credential.read_bytes()
            with self.assertRaises(ValueError):
                onboard.bind_config(record, 'not-a-root')
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(credential.read_bytes(), secret)

    def test_versioned_zipapp_binds_existing_registration_without_credential_read(self):
        with self.fixture() as (path, _, record_path, credential):
            self.add_tools(path)
            # Invalid credential JSON proves binding does not parse or use a token.
            onboard.private_write(credential, b'not-credential-json')
            artifact = credential.parent / 'new-binder.pyz'
            onboard.private_write(artifact, Enrollment(None).artifact_bytes())
            root = str(uuid4())
            for _ in range(2):
                result = subprocess.run([sys.executable, str(artifact), 'bind',
                    '--credential-file', str(credential), '--root', root],
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('MCP process pinned to root ' + root, result.stdout)
                self.assertNotIn('not-credential-json', result.stdout + result.stderr)
            saved = json.loads(record_path.read_text())
            entry = tomllib.loads(path.read_text())['mcp_servers']['steerarco']
            self.assertEqual(entry['args'], saved['spec']['args'])
            self.assertEqual(entry['args'][-2:], ['--root', root])
            self.assertEqual(entry['tools']['steerarco_submit_action']['approval_mode'], 'prompt')
            self.assertEqual(credential.read_bytes(), b'not-credential-json')
            self.assertEqual(record_path.stat().st_mode & 0o777, 0o600)

    def test_unbind_restores_proposal_args_and_preserves_native_settings(self):
        for agent_type in ('codex', 'claude'):
            with self.subTest(agent_type=agent_type), self.fixture(agent_type) as (path, record, _, credential):
                if agent_type == 'codex':
                    self.add_tools(path)
                unbound_args = list(record['spec']['args'])
                bound = onboard.bind_config(record, str(uuid4()))
                native = path.read_text()
                released = onboard.bind_config(bound, None)
                self.assertEqual(released['spec']['args'], unbound_args)
                self.assertNotIn('--root', released['spec']['args'])
                if agent_type == 'codex':
                    entry = tomllib.loads(path.read_text())['mcp_servers']['steerarco']
                    self.assertEqual(entry['tools'], tomllib.loads(native)['mcp_servers']['steerarco']['tools'])
                    self.assertIn('[mcp_servers.other]', path.read_text())
                else:
                    document = json.loads(path.read_text())
                    entry = document['mcpServers']['steerarco']
                    self.assertEqual(document['theme'], 'dark')
                    self.assertIn('other', document['mcpServers'])
                self.assertEqual(entry['args'], unbound_args)
                # Unbinding twice is a no-op, and a later bind works again.
                before = path.read_bytes()
                self.assertEqual(onboard.bind_config(released, None), released)
                self.assertEqual(path.read_bytes(), before)
                again = onboard.bind_config(released, str(uuid4()))
                self.assertEqual(again['spec']['args'].count('--root'), 1)
                self.assertEqual(credential.read_bytes(), b'{"token":"fixture-never-used"}')

    def test_unbind_refuses_changed_root_without_file_effect(self):
        with self.fixture(root=str(uuid4())) as (path, record, _, _):
            text = path.read_text().replace(record['spec']['args'][-1], str(uuid4()))
            onboard.private_write(path, text.encode())
            with self.assertRaisesRegex(ValueError, 'CONFIGURATION_CHANGED'):
                onboard.bind_config(record, None)
            self.assertEqual(path.read_text(), text)

    def test_versioned_zipapp_unbind_returns_to_proposal_tools(self):
        with self.fixture() as (path, record, record_path, credential):
            artifact = credential.parent / 'binder.pyz'
            onboard.private_write(artifact, Enrollment(None).artifact_bytes())
            run = lambda *extra: subprocess.run([sys.executable, str(artifact), *extra,
                '--credential-file', str(credential)], capture_output=True, text=True, timeout=15)
            bound = run('bind', '--root', str(uuid4()))
            self.assertEqual(bound.returncode, 0, bound.stderr)
            result = run('unbind')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('MCP process unbound', result.stdout)
            saved = json.loads(record_path.read_text())
            entry = tomllib.loads(path.read_text())['mcp_servers']['steerarco']
            self.assertEqual(entry['args'], record['spec']['args'])
            self.assertEqual(saved['spec']['args'], record['spec']['args'])

    def test_cli_record_race_is_reported_and_newer_metadata_is_preserved(self):
        with self.fixture() as (_, record, record_path, credential):
            newer = json.dumps(dict(record, operator_note='newer')).encode()
            original_bind = onboard.bind_config
            def intervene(value, root):
                result = original_bind(value, root)
                onboard.private_write(record_path, newer)
                return result
            with patch.object(onboard, 'bind_config', side_effect=intervene), patch('sys.stderr', new_callable=io.StringIO) as output:
                result = onboard.main(['bind', '--credential-file', str(credential), '--root', str(uuid4())])
            self.assertEqual(result, 1)
            self.assertIn('CONFIGURATION_CHANGED', output.getvalue())
            self.assertEqual(record_path.read_bytes(), newer)


if __name__ == '__main__':
    unittest.main()
