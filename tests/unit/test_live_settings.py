"""Remembered live-installation settings: Python rules, Bash parity and doctor.

The live test on 2026-10-12 lost an evening to settings typed into every new
terminal: merged paste lines produced `steerarco-live-codex-testexport`, a
second, empty installation, port clashes and Docker running out of network
address space. These tests pin the replacement behaviour.
"""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

import pytest

from steerarco import live_settings

ROOT = Path(__file__).resolve().parents[2]
KEYS = live_settings.KEYS


def initialised(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name in live_settings.REQUIRED_FILES:
        (folder / name).write_text('fixture\n')
    return folder


# ---------------------------------------------------------------- Python rules

def test_defaults_without_environment_or_remembered_file(tmp_path):
    value = live_settings.resolve(tmp_path, {})
    assert value['STEERARCO_LIVE_PROJECT'] == 'steerarco-live-test'
    assert value['STEERARCO_LIVE_CONFIG_DIR'] == str(tmp_path / '.local/live')
    assert value['STEERARCO_LIVE_PORT'] == '18020'
    assert set(value['source'].values()) == {'default'}


def test_remembered_settings_apply_in_a_fresh_terminal(tmp_path):
    folder = initialised(tmp_path / '.local/live-codex-test')
    live_settings.remember(tmp_path, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-codex-test',
                                      'STEERARCO_LIVE_CONFIG_DIR': '.local/live-codex-test',
                                      'STEERARCO_LIVE_PORT': '18020'})
    value = live_settings.resolve(tmp_path, {})
    assert value['STEERARCO_LIVE_CONFIG_DIR'] == str(folder)
    assert set(value['source'].values()) == {'remembered'}
    assert stat.S_IMODE((tmp_path / live_settings.FILE).stat().st_mode) == 0o600


def test_explicit_value_that_disagrees_with_remembered_installation_is_refused(tmp_path):
    initialised(tmp_path / '.local/live-codex-testexport')
    live_settings.remember(tmp_path, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-codex-testx',
                                      'STEERARCO_LIVE_CONFIG_DIR': '.local/live-codex-testexport',
                                      'STEERARCO_LIVE_PORT': '18020'})
    with pytest.raises(live_settings.SettingsError) as error:
        live_settings.resolve(tmp_path, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-codex-test'})
    assert error.value.code == 'LIVE_SETTINGS_CONFLICT'
    assert 'unset' in error.value.message
    # Repeating the remembered value is fine.
    same = live_settings.resolve(tmp_path, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-codex-testx'})
    assert same['source']['STEERARCO_LIVE_PROJECT'] == 'environment'


@pytest.mark.parametrize('key,value,code', [
    ('STEERARCO_LIVE_PORT', '18020export', 'INVALID_LIVE_PORT'),
    ('STEERARCO_LIVE_PORT', '80', 'INVALID_LIVE_PORT'),
    ('STEERARCO_LIVE_PORT', '70000', 'INVALID_LIVE_PORT'),
    ('STEERARCO_LIVE_PROJECT', 'other-project', 'INVALID_LIVE_PROJECT'),
    ('STEERARCO_LIVE_PROJECT', 'steerarco-live-$(touch pwned)', 'INVALID_LIVE_PROJECT'),
    ('STEERARCO_LIVE_CONFIG_DIR', 'dir\x7fwith-control', 'INVALID_LIVE_SETTING'),
])
def test_malformed_values_are_rejected_with_a_clear_code(tmp_path, key, value, code):
    with pytest.raises(live_settings.SettingsError) as error:
        live_settings.resolve(tmp_path, {key: value})
    assert error.value.code == code


def test_remember_adopts_existing_folders_and_refuses_uninitialised_ones(tmp_path):
    # The 2026-10-12 installation really is named ...testexport: adopting it must work.
    initialised(tmp_path / '.local/live-codex-testexport')
    adopted = live_settings.remember(tmp_path, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-codex-testexport',
                                                'STEERARCO_LIVE_CONFIG_DIR': '.local/live-codex-testexport',
                                                'STEERARCO_LIVE_PORT': '18020'})
    assert adopted['STEERARCO_LIVE_PROJECT'] == 'steerarco-live-codex-testexport'
    (tmp_path / live_settings.FILE).unlink()
    with pytest.raises(live_settings.SettingsError) as error:
        live_settings.remember(tmp_path, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-a',
                                          'STEERARCO_LIVE_CONFIG_DIR': '.local/empty',
                                          'STEERARCO_LIVE_PORT': '18020'})
    assert error.value.code == 'LIVE_CONFIG_MISSING'
    assert not (tmp_path / live_settings.FILE).exists()


@pytest.mark.parametrize('body', [
    'STEERARCO_LIVE_PROJECT=steerarco-live-a\n',  # incomplete
    'STEERARCO_LIVE_PROJECT=steerarco-live-a\nSTEERARCO_LIVE_PROJECT=steerarco-live-b\n'
    'STEERARCO_LIVE_CONFIG_DIR=/x\nSTEERARCO_LIVE_PORT=18020\n',  # duplicate
    'export STEERARCO_LIVE_PROJECT=steerarco-live-a\nSTEERARCO_LIVE_CONFIG_DIR=/x\nSTEERARCO_LIVE_PORT=18020\n',
    'STEERARCO_LIVE_PROJECT=steerarco-live-a\nSTEERARCO_LIVE_CONFIG_DIR=/x\nSTEERARCO_LIVE_PORT=18020\nPATH=/tmp\n',
])
def test_remembered_file_is_parsed_strictly_as_data(tmp_path, body):
    (tmp_path / '.local').mkdir()
    (tmp_path / live_settings.FILE).write_text(body)
    with pytest.raises(live_settings.SettingsError) as error:
        live_settings.resolve(tmp_path, {})
    assert error.value.code == 'INVALID_REMEMBERED_SETTINGS'


# ---------------------------------------------------------------- Bash launcher

FAKE_DOCKER = r'''
import json, os, sys
args = [a for a in sys.argv[1:] if not a.startswith('--host=')]
with open(os.environ['FAKE_DOCKER_LOG'], 'a') as out:
    out.write(json.dumps(args) + '\n')
if args[:1] == ['info']:
    if os.environ.get('FAKE_OFFLINE'):
        sys.exit(1)
    if os.environ.get('FAKE_HANG'):
        import time
        time.sleep(30)
    fmt = args[-1]
    print('28.4.0 linux/aarch64' if 'ServerVersion' in fmt else 'linux/aarch64')
elif args[:1] == ['ps']:
    if any(a.startswith('publish=') for a in args):
        port = next(a for a in args if a.startswith('publish=')).split('=', 1)[1]
        holder = json.loads(os.environ.get('FAKE_PORTS', '{}')).get(port)
        if holder:
            print(holder)
    else:
        for name in os.environ.get('FAKE_RUNNING', '').split():
            print(name)
elif args[:2] == ['network', 'create']:
    if os.environ.get('FAKE_NO_NETWORK_SPACE'):
        print('Error response from daemon: all predefined address pools have been fully subnetted', file=sys.stderr)
        sys.exit(1)
elif args[:1] == ['run']:
    # init-config: emulate the generator creating the protected files.
    mount = next(a for a in args if a.startswith('type=bind,src=') and a.endswith(',dst=/config'))
    folder = mount[len('type=bind,src='):-len(',dst=/config')]
    for name in ('postgres.env', 'init.env', 'api.env', 'broker.env', 'writer.env', 'janitor.env', 'operator-config.json'):
        open(os.path.join(folder, name), 'a').close()
'''


@pytest.fixture
def launcher(tmp_path):
    checkout = tmp_path / 'checkout with spaces'
    checkout.mkdir()
    shutil.copytree(ROOT / 'scripts', checkout / 'scripts')
    shutil.copy(ROOT / 'Dockerfile', checkout / 'Dockerfile')
    shutil.copy(ROOT / 'compose.live.yaml', checkout / 'compose.live.yaml')
    subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
    subprocess.run(['git', '-C', str(checkout), '-c', 'user.email=t@t', '-c', 'user.name=t',
                    'commit', '-q', '--allow-empty', '-m', 'fixture'], check=True)
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    log = tmp_path / 'docker.jsonl'
    docker = fake_bin / 'docker'
    docker.write_text('#!' + sys.executable + '\n' + FAKE_DOCKER)
    docker.chmod(0o755)
    uname = fake_bin / 'uname'
    uname.write_text('#!/bin/bash\nprintf "Darwin\\n"\n')
    uname.chmod(0o755)
    lsof = fake_bin / 'lsof'
    lsof.write_text('#!/bin/bash\nexit 1\n')
    lsof.chmod(0o755)
    curl = fake_bin / 'curl'
    curl.write_text('#!/bin/bash\nexit 7\n')
    curl.chmod(0o755)
    ca = tmp_path / 'ca.pem'
    ca.write_text('fixture')
    home = tmp_path / 'home'
    home.mkdir()
    base = {k: v for k, v in os.environ.items() if k not in KEYS and not k.startswith(('STEERARCO_', 'FAKE_'))}
    base.update(PATH=str(fake_bin) + os.pathsep + base['PATH'], FAKE_DOCKER_LOG=str(log),
                STEERARCO_CA_BUNDLE=str(ca), HOME=str(home))

    def run(*args, **env):
        result = subprocess.run([str(checkout / 'scripts/live-compose.sh'), *args], cwd=tmp_path,
                                env={**base, **env}, capture_output=True, text=True)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls
    return run, checkout


def shell_settings(run, **env):
    result, _ = run('settings', **env)
    if result.returncode:
        return None, result.stderr
    found = {}
    for label, key in (('Project', 'STEERARCO_LIVE_PROJECT'), ('Settings folder', 'STEERARCO_LIVE_CONFIG_DIR'), ('Port', 'STEERARCO_LIVE_PORT')):
        match = re.search('^' + label + r':\s+(.*) \((\w+)\)$', result.stdout, re.M)
        found[key] = (match.group(1), match.group(2))
    return found, ''


def python_settings(checkout, env):
    try:
        value = live_settings.resolve(checkout, env)
    except live_settings.SettingsError as error:
        return None, error.code
    return {key: (value[key], value['source'][key]) for key in KEYS}, ''


@pytest.mark.parametrize('remembered,env', [
    (None, {}),
    (None, {'STEERARCO_LIVE_PROJECT': 'steerarco-live-x', 'STEERARCO_LIVE_CONFIG_DIR': './.local//x/', 'STEERARCO_LIVE_PORT': '18021'}),
    (('steerarco-live-r', '.local/r', '18020'), {}),
    (('steerarco-live-r', '.local/r', '18020'), {'STEERARCO_LIVE_PROJECT': 'steerarco-live-r'}),
    (('steerarco-live-r', '.local/r', '18020'), {'STEERARCO_LIVE_PROJECT': 'steerarco-live-other'}),
    (('steerarco-live-r', '.local/r', '18020'), {'STEERARCO_LIVE_PORT': '18020export'}),
    (None, {'STEERARCO_LIVE_PROJECT': 'Steerarco-Live'}),
    (None, {'STEERARCO_LIVE_CONFIG_DIR': '/abs/./path/'}),
])
def test_bash_and_python_resolve_identically(launcher, remembered, env):
    run, checkout = launcher
    if remembered:
        initialised(checkout / remembered[1])
        live_settings.remember(checkout, dict(zip(KEYS, remembered)))
    shell, shell_error = shell_settings(run, **env)
    python, python_error = python_settings(checkout, env)
    assert (shell is None) == (python is None), (shell_error, python_error)
    assert shell == python


def test_bash_never_executes_the_remembered_file(launcher, tmp_path):
    run, checkout = launcher
    marker = tmp_path / 'pwned'
    (checkout / '.local').mkdir()
    (checkout / '.local/live-install.env').write_text(
        'STEERARCO_LIVE_PROJECT=steerarco-live-a$(touch ' + str(marker) + ')\n'
        'STEERARCO_LIVE_CONFIG_DIR=/x\nSTEERARCO_LIVE_PORT=18020\n')
    result, _ = run('settings')
    assert result.returncode != 0 and not marker.exists()


def test_bash_remember_writes_private_file_and_adopts_existing_installation(launcher):
    run, checkout = launcher
    initialised(checkout / '.local/live-codex-testexport')
    result, calls = run('remember', '--project', 'steerarco-live-codex-testexport',
                        '--config-dir', '.local/live-codex-testexport')
    assert result.returncode == 0, result.stderr
    assert calls == []  # remember never touches Docker
    assert live_settings.read_remembered(checkout)['STEERARCO_LIVE_PROJECT'] == 'steerarco-live-codex-testexport'
    result, _ = run('remember', '--project', 'steerarco-live-missing', '--config-dir', '.local/nowhere')
    assert result.returncode != 0 and 'missing' in result.stderr
    initialised(checkout / '.local/live-codex-test')
    result, _ = run('remember', '--project', 'steerarco-live-codex-test', '--config-dir', '.local/live-codex-test')
    assert result.returncode == 0, result.stderr
    remembered = checkout / '.local/live-install.env'
    assert stat.S_IMODE(remembered.stat().st_mode) == 0o600
    assert live_settings.read_remembered(checkout)['STEERARCO_LIVE_PROJECT'] == 'steerarco-live-codex-test'


def test_bash_init_config_remembers_and_later_commands_need_no_exports(launcher):
    run, checkout = launcher
    result, calls = run('init-config', '--project', 'steerarco-live-demo', '--config-dir', '.local/live-demo')
    assert result.returncode == 0, result.stderr
    assert 'no longer need export lines' in result.stdout
    assert live_settings.read_remembered(checkout)['STEERARCO_LIVE_CONFIG_DIR'] == str(checkout / '.local/live-demo')
    result, calls = run('ps')
    assert result.returncode == 0, result.stderr
    compose = [c for c in calls if c[:1] == ['compose']][-1]
    assert compose[:3] == ['compose', '--project-name', 'steerarco-live-demo'] and compose[-1] == 'ps'
    # A stale export from an older terminal is refused instead of starting a second installation.
    result, calls_after = run('up', '-d', STEERARCO_LIVE_PROJECT='steerarco-live-codex-test')
    assert result.returncode != 0 and 'differs from the remembered installation' in result.stderr
    assert [c for c in calls_after if c[:1] == ['compose']] == [c for c in calls if c[:1] == ['compose']]


def test_bash_init_config_refuses_merged_lines_before_creating_anything(launcher):
    run, checkout = launcher
    result, calls = run('init-config', STEERARCO_LIVE_PROJECT='steerarco-live-codex-testexport',
                        STEERARCO_LIVE_CONFIG_DIR=str(checkout / '.local/live-codex-test'))
    assert result.returncode != 0 and 'two pasted lines' in result.stderr
    assert calls == [] and not (checkout / '.local/live-codex-test').exists()


def test_doctor_reports_port_holder_network_exhaustion_and_conflicts(launcher):
    run, checkout = launcher
    initialised(checkout / '.local/live-codex-test')
    run('remember', '--project', 'steerarco-live-codex-test', '--config-dir', '.local/live-codex-test')
    result, _ = run('doctor', FAKE_PORTS=json.dumps({'18020': 'steerarco-live-google-ready'}),
                    FAKE_NO_NETWORK_SPACE='1', FAKE_RUNNING='steerarco-live-google-ready steerarco-m1')
    assert result.returncode == 1
    assert 'Port 18020 is held by another SteerArco or Docker project: steerarco-live-google-ready' in result.stdout
    assert 'docker stop $(docker ps -q --filter label=com.docker.compose.project=steerarco-live-google-ready)' in result.stdout
    assert 'run out of network address space' in result.stdout and 'docker network prune' in result.stdout
    assert 'Other SteerArco projects are running' in result.stdout
    healthy, _ = run('doctor', FAKE_PORTS=json.dumps({'18020': 'steerarco-live-codex-test'}))
    assert healthy.returncode == 0, healthy.stdout
    assert 'Port 18020 is used by this installation' in healthy.stdout and 'No problems found' in healthy.stdout
    conflict, _ = run('doctor', STEERARCO_LIVE_PROJECT='steerarco-live-codex-testexport')
    assert conflict.returncode == 1 and 'differs from the remembered installation' in conflict.stdout
    offline, _ = run('doctor', FAKE_OFFLINE='1')
    assert offline.returncode == 1 and 'Open Docker Desktop' in offline.stdout
    hung, _ = run('doctor', FAKE_HANG='1', STEERARCO_DOCTOR_TIMEOUT='2')
    assert hung.returncode == 1 and 'did not answer within 20 seconds' in hung.stdout
    # An adopted (remembered) name ending in "export" is not flagged again.
    initialised(checkout / '.local/live-codex-testexport')
    run('remember', '--project', 'steerarco-live-codex-testexport', '--config-dir', '.local/live-codex-testexport')
    adopted, _ = run('doctor')
    assert 'ends in "export"' not in adopted.stdout


def test_reconcile_runs_inside_the_remembered_broker(launcher):
    run, checkout = launcher
    initialised(checkout / '.local/live-demo')
    run('remember', '--project', 'steerarco-live-demo', '--config-dir', '.local/live-demo')
    result, calls = run('reconcile', '--root', 'R', '--operation', 'O', '--inspect')
    assert result.returncode == 0, result.stderr
    assert calls[-1][-10:] == ['exec', '-T', 'connected-broker', 'python', 'scripts/reconcile-connected.py',
                               '--root', 'R', '--operation', 'O', '--inspect']
    assert calls[-1][:3] == ['compose', '--project-name', 'steerarco-live-demo']
