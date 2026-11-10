"""Re-pairing on a machine that was paired before: stale entries, --replace,
foreign entries, orphan markers and the Python 3.12 selector."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tomllib

import pytest

from steerarco.agents import onboard
from steerarco.enrollment import Enrollment, PYTHON_SELECTOR

PREFIX = '# operator settings\nmodel = "model-x"\n[features]\nweb_search_request = false\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / '.codex'))
    return tmp_path


def spec_for(home, name, *, exists=True):
    credential = home / name / 'credential.json'
    if exists:
        onboard.private_write(credential, b'{"token":"fixture-never-used"}')
    return onboard.invocation(credential, artifact=home / (name + '.pyz'))


def codex_text(home):
    return (home / '.codex/config.toml').read_text()


def test_stale_codex_entry_is_replaced_and_everything_else_is_kept(home):
    onboard.private_write(home / '.codex/config.toml', PREFIX.encode())
    old = spec_for(home, 'old')
    onboard.install_config('codex', old, home=home)
    tools = '\n[mcp_servers.steerarco.tools.steerarco_submit_action]\napproval_mode = "prompt"\n'
    onboard.private_write(home / '.codex/config.toml', (codex_text(home) + tools).encode())
    (home / 'old/credential.json').unlink()  # The earlier pairing was wiped.
    before = (home / '.codex/config.toml').read_bytes()
    new = spec_for(home, 'new')
    record = onboard.install_config('codex', new, home=home)
    assert record['replaced'] == 'stale'
    parsed = tomllib.loads(codex_text(home))
    entry = parsed['mcp_servers']['steerarco']
    assert (entry['command'], entry['args']) == (new['command'], new['args'])
    assert entry['tools']['steerarco_submit_action']['approval_mode'] == 'prompt'
    assert codex_text(home).startswith(PREFIX) and codex_text(home).count(onboard.START) == 1
    backups = list((home / '.codex').glob('.steerarco-backup-*'))
    assert any(path.read_bytes() == before for path in backups)
    # The replaced entry is a normal managed pairing again: bind/unbind still work.
    bound = onboard.bind_config(record, '11111111-1111-4111-8111-111111111111')
    assert onboard.bind_config(bound, None)['spec']['args'] == new['args']


def test_working_pairing_is_kept_unless_replace_is_requested(home):
    old = spec_for(home, 'old')
    onboard.install_config('codex', old, home=home)
    before = codex_text(home)
    new = spec_for(home, 'new')
    with pytest.raises(ValueError, match='EXISTING_STEERARCO_PAIRING'):
        onboard.install_config('codex', new, home=home)
    assert codex_text(home) == before
    record = onboard.install_config('codex', new, home=home, replace=True)
    assert record['replaced'] == 'previous'
    assert tomllib.loads(codex_text(home))['mcp_servers']['steerarco']['args'] == new['args']


def test_same_pairing_is_idempotent_even_after_binding_and_tool_settings(home):
    spec = spec_for(home, 'agent')
    record = onboard.install_config('codex', spec, home=home)
    bound = onboard.bind_config(record, '11111111-1111-4111-8111-111111111111')
    onboard.private_write(home / '.codex/config.toml',
                          (codex_text(home) + '\n[mcp_servers.steerarco.tools.x]\napproval_mode = "approve"\n').encode())
    before = codex_text(home)
    again = onboard.install_config('codex', spec, home=home)
    assert codex_text(home) == before and 'replaced' not in again
    assert again['spec'] == bound['spec']  # Records the bound arguments actually installed.


def test_foreign_entries_are_never_touched_even_with_replace(home):
    foreign = b'[mcp_servers.steerarco]\ncommand = "operator-owned"\nargs = []\n'
    onboard.private_write(home / '.codex/config.toml', foreign)
    for replace in (False, True):
        with pytest.raises(ValueError, match='EXISTING_MCP_CONFIGURATION'):
            onboard.install_config('codex', spec_for(home, 'new'), home=home, replace=replace)
    assert (home / '.codex/config.toml').read_bytes() == foreign


def test_orphan_markers_left_by_codex_mcp_remove_are_cleaned_up(home):
    onboard.private_write(home / '.codex/config.toml',
                          (PREFIX + '\n' + onboard.START + '\n' + onboard.END + '\n[profiles.x]\nmodel = "y"\n').encode())
    spec = spec_for(home, 'new')
    record = onboard.install_config('codex', spec, home=home)
    text = codex_text(home)
    assert text.count(onboard.START) == 1 and text.count(onboard.END) == 1
    parsed = tomllib.loads(text)
    assert parsed['profiles'] == {'x': {'model': 'y'}} and parsed['model'] == 'model-x'
    assert onboard.bind_config(record, '11111111-1111-4111-8111-111111111111')


def test_claude_stale_entry_is_replaced_but_foreign_entry_is_kept(home):
    path = home / '.claude.json'
    old = spec_for(home, 'old', exists=False)
    onboard.private_write(path, json.dumps({'theme': 'dark', 'mcpServers': {
        'steerarco': {**old, 'type': 'stdio', 'env': {}}, 'other': {'command': 'x', 'args': []}}}).encode())
    new = spec_for(home, 'new')
    record = onboard.install_config('claude', new, home=home)
    value = json.loads(path.read_text())
    assert record['replaced'] == 'stale' and value['theme'] == 'dark' and value['mcpServers']['other']['command'] == 'x'
    assert value['mcpServers']['steerarco'] == {**new, 'type': 'stdio', 'env': {}}
    onboard.private_write(path, json.dumps({'mcpServers': {'steerarco': {'command': 'node', 'args': ['server.js'], 'type': 'stdio'}}}).encode())
    with pytest.raises(ValueError, match='EXISTING_MCP_CONFIGURATION'):
        onboard.install_config('claude', new, home=home, replace=True)


def test_pairing_command_prefers_python_312_and_passes_extra_arguments(tmp_path):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'sh').symlink_to('/bin/sh')  # Only sh and the fake interpreters are on PATH.
    record = tmp_path / 'chosen'
    for name, version in (('python3', (3, 9)), ('python3.12', (3, 12))):
        script = bin_dir / name
        script.write_text('#!/bin/sh\n'
                          'case "$2" in *version_info*) exit ' + ('1' if version < (3, 12) else '0') + ' ;; esac\n'
                          'printf "%s\\n" "' + name + '" "$@" > ' + shlex.quote(str(record)) + '\n')
        script.chmod(0o755)
    command = ' '.join(shlex.quote(v) for v in ('sh', '-c', PYTHON_SELECTOR, 'steerarco-pair', '-c', 'BOOT', 'URL', 'SHA', 'SERVER', 'CLAIM'))
    result = subprocess.run(command + ' --replace', shell=True, env={'PATH': str(bin_dir)},
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert record.read_text().split('\n')[:8] == ['python3.12', '-c', 'BOOT', 'URL', 'SHA', 'SERVER', 'CLAIM', '--replace']


def test_pairing_command_explains_missing_python(tmp_path):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'sh').symlink_to('/bin/sh')  # Only sh and the fake interpreters are on PATH.
    old = bin_dir / 'python3'
    old.write_text('#!/bin/sh\nexit 1\n')
    old.chmod(0o755)
    command = ' '.join(shlex.quote(v) for v in ('sh', '-c', PYTHON_SELECTOR, 'steerarco-pair', '-c', 'BOOT'))
    result = subprocess.run(command, shell=True, env={'PATH': str(bin_dir)},
                            capture_output=True, text=True)
    assert result.returncode == 1 and 'needs Python 3.12 or newer' in result.stderr


def test_generated_command_keeps_the_claim_last_and_has_no_python3_prefix():
    enrollment = Enrollment(None)
    issued = enrollment._issued({}, 'C' * 43, 'http://localhost:18020')
    words = shlex.split(issued['command'])
    assert words[:2] == ['sh', '-c'] and words[-1] == 'C' * 43 and words[3] == 'steerarco-pair'
    assert issued['artifact']['version'] == onboard.VERSION == '0.6.0'


def test_blocked_pairing_explains_how_to_continue(home, capsys, monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError('EXISTING_STEERARCO_PAIRING')
    monkeypatch.setattr(onboard, 'pair', refuse)
    assert onboard.main(['pair', '--server', 'http://localhost:18020', '--claim', 'x' * 43]) == 1
    error = capsys.readouterr().err
    assert 'EXISTING_STEERARCO_PAIRING' in error and '--replace' in error and 'Traceback' not in error
