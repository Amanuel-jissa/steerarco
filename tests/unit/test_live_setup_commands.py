"""scripts/live-compose.sh setup, reset and wipe-all against a recording fake Docker.

No real Docker, Google or network: the fake records every docker call; the
checkout's .venv python is a shim around this test interpreter.
"""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest

from steerarco import live_settings

ROOT = Path(__file__).resolve().parents[2]
KEYS = live_settings.KEYS

FAKE_DOCKER = r'''
import json, os, sys
args = [a for a in sys.argv[1:] if not a.startswith('--host=')]
with open(os.environ['FAKE_DOCKER_LOG'], 'a') as out:
    out.write(json.dumps(args) + '\n')
state = json.loads(os.environ.get('FAKE_STATE', '{}'))
def label(values):
    value = next((a for a in values if a.startswith('label=com.docker.compose.project=')), None)
    return value.split('=', 2)[2] if value else None
if args[:1] == ['info']:
    if os.environ.get('FAKE_OFFLINE'):
        sys.exit(1)
    print('28.4.0 linux/aarch64' if 'ServerVersion' in args[-1] else 'linux/aarch64')
elif args[:1] == ['ps']:
    if any(a.startswith('publish=') for a in args):
        port = next(a for a in args if a.startswith('publish=')).split('=', 1)[1]
        holder = state.get('ports', {}).get(port)
        if holder:
            print(holder)
    elif '-aq' in args:
        print('\n'.join(state.get('containers', {}).get(label(args), [])))
    else:
        print('\n'.join(state.get('containers', {})))
elif args[:2] in (['network', 'ls'], ['volume', 'ls']):
    kind = 'networks' if args[0] == 'network' else 'volumes'
    if '-q' in args:
        print('\n'.join(state.get(kind, {}).get(label(args), [])))
    else:
        print('\n'.join(state.get(kind, {})))
elif args[:2] == ['image', 'ls']:
    print('\n'.join(state.get('images', [])))
elif args[:2] == ['network', 'create']:
    pass
elif args[:1] == ['run']:
    mount = next(a for a in args if a.startswith('type=bind,src=') and a.endswith(',dst=/config'))
    folder = mount[len('type=bind,src='):-len(',dst=/config')]
    for name in ('postgres.env', 'init.env', 'api.env', 'broker.env', 'writer.env', 'janitor.env', 'operator-config.json'):
        open(os.path.join(folder, name), 'a').close()
elif args[:1] == ['compose'] and os.environ.get('FAKE_BUILD_FAILS') and 'build' in args:
    sys.exit(1)
'''

# The checkout's .venv/bin/python: the real interpreter, except that the Google
# wizard is simulated (it needs a browser and Google).
FAKE_VENV_PYTHON = '''#!/bin/sh
case "$*" in
  *google-setup.py*)
    printf '%s\\n' "${SSL_CERT_FILE:-unset}" > "$FAKE_WIZARD_LOG"
    [ "$FAKE_WIZARD" = ok ] || { echo "Google setup stopped: GOOGLE_TOKEN_INVALID_CLIENT."; exit 1; }
    printf 'STEERARCO_OIDC_ISSUER=https://accounts.google.com\\n' >> "$3/api.env"
    echo "Verified Google operator binding saved before provisioning."
    exit 0 ;;
esac
exec "{python}" "$@"
'''


@pytest.fixture
def checkout(tmp_path):
    folder = tmp_path / 'checkout'
    folder.mkdir()
    shutil.copytree(ROOT / 'scripts', folder / 'scripts')
    for name in ('Dockerfile', 'compose.live.yaml'):
        shutil.copy(ROOT / name, folder / name)
    shutil.copytree(ROOT / 'examples', folder / 'examples')
    subprocess.run(['git', 'init', '-q', str(folder)], check=True)
    subprocess.run(['git', '-C', str(folder), '-c', 'user.email=t@t', '-c', 'user.name=t',
                    'commit', '-q', '--allow-empty', '-m', 'fixture'], check=True)
    venv = folder / '.venv/bin'
    venv.mkdir(parents=True)
    (venv / 'python').write_text(FAKE_VENV_PYTHON.replace('{python}', sys.executable))
    (venv / 'python').chmod(0o755)
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    (fake_bin / 'docker').write_text('#!' + sys.executable + '\n' + FAKE_DOCKER)
    for name, body in (('uname', 'printf "Darwin\\n"'), ('lsof', 'exit 1'),
                       ('curl', '[ -n "$FAKE_HEALTHY" ] && { echo \'{"status":"ok"}\'; exit 0; }; exit 7')):
        (fake_bin / name).write_text('#!/bin/bash\n' + body + '\n')
    for path in fake_bin.iterdir():
        path.chmod(0o755)
    ca = tmp_path / 'ca.pem'
    ca.write_text('fixture')
    home = tmp_path / 'home'
    home.mkdir()
    log = tmp_path / 'docker.jsonl'
    base = {k: v for k, v in os.environ.items() if k not in KEYS and not k.startswith(('STEERARCO_', 'FAKE_', 'SSL_CERT'))}
    base.update(PATH=str(fake_bin) + os.pathsep + base['PATH'], FAKE_DOCKER_LOG=str(log), STEERARCO_CA_BUNDLE=str(ca),
                HOME=str(home), FAKE_WIZARD_LOG=str(tmp_path / 'wizard.log'))

    def run(*args, stdin='', **env):
        result = subprocess.run([str(folder / 'scripts/live-compose.sh'), *args], cwd=tmp_path, input=stdin,
                                env={**base, **env}, capture_output=True, text=True, timeout=120)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls
    return run, folder, home, tmp_path


def compose(calls):
    return [call for call in calls if call[:1] == ['compose']]


def test_setup_runs_every_step_once_and_resumes_after_a_failed_wizard(checkout):
    run, folder, _, tmp = checkout
    result, calls = run('setup', FAKE_WIZARD='fail')
    assert result.returncode == 1 and 'Google setup did not finish' in result.stderr
    assert 'GOOGLE_TOKEN_INVALID_CLIENT' in result.stdout
    assert compose(calls) == []  # Nothing is built before the operator is bound.
    assert live_settings.read_remembered(folder)['STEERARCO_LIVE_PROJECT'] == 'steerarco-live-test'

    result, calls = run('setup', FAKE_WIZARD='ok', FAKE_HEALTHY='1')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Already created' in result.stdout and 'Setup finished' in result.stdout
    assert 'http://localhost:18020' in result.stdout
    commands = [call[call.index('compose.live.yaml') + 1:] for call in compose(calls)]
    assert commands == [['config', '--quiet'], ['build', 'api'], ['up', '-d', '--wait', '--wait-timeout', '180']]
    assert all(call[:3] == ['compose', '--project-name', 'steerarco-live-test'] for call in compose(calls))
    assert [call for call in calls if call[:1] == ['run']] == [call for call in calls if call[:1] == ['run']][:1]
    # On a Mac the wizard is pointed at the system trust store when it exists.
    expected = '/etc/ssl/cert.pem' if os.access('/etc/ssl/cert.pem', os.R_OK) else 'unset'
    assert (tmp / 'wizard.log').read_text().strip() == expected

    result, calls_again = run('setup', FAKE_HEALTHY='1')
    assert result.returncode == 0 and 'Already configured' in result.stdout
    assert [c for c in calls_again if c[:1] == ['run']] == [c for c in calls if c[:1] == ['run']]  # No new settings.


def test_setup_stops_before_changing_anything_when_ports_or_docker_are_unavailable(checkout):
    run, folder, _, _ = checkout
    result, calls = run('setup', FAKE_STATE=json.dumps({'ports': {'18020': 'steerarco-live-google-ready'}}))
    assert result.returncode == 1 and 'steerarco-live-google-ready' in result.stderr and 'wipe-all' in result.stderr
    assert not (folder / '.local').exists() and compose(calls) == []
    result, _ = run('setup', FAKE_OFFLINE='1')
    assert result.returncode == 1 and 'Open Docker Desktop' in result.stderr


def test_setup_reports_a_failed_build_clearly(checkout):
    run, _, _, _ = checkout
    result, _ = run('setup', FAKE_WIZARD='ok', FAKE_BUILD_FAILS='1')
    assert result.returncode == 1 and 'The build failed' in result.stderr


def test_setup_refuses_an_old_python_environment(checkout):
    run, folder, _, _ = checkout
    (folder / '.venv/bin/python').write_text('#!/bin/sh\nexit 1\n')
    result, _ = run('setup')
    assert result.returncode == 1 and 'mv .venv .venv-old' in result.stderr


def initialised(folder):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in live_settings.REQUIRED_FILES:
        (folder / name).write_text('{}' if name.endswith('.json') else '')


def test_reset_requires_the_exact_project_name_and_removes_only_this_installation(checkout):
    run, folder, _, _ = checkout
    initialised(folder / '.local/live-demo')
    run('remember', '--project', 'steerarco-live-demo', '--config-dir', '.local/live-demo')
    state = json.dumps({'containers': {'steerarco-live-demo': ['c1', 'c2'], 'steerarco-live-other': ['c3']},
                        'volumes': {'steerarco-live-demo': ['steerarco-live-demo_live-postgres-data']},
                        'networks': {'steerarco-live-demo': ['n1']}})
    result, calls = run('reset', stdin='yes\n', FAKE_STATE=state)
    assert result.returncode == 1 and 'Nothing was deleted' in result.stderr
    assert not any(call[:1] in (['rm'],) or call[1:2] == ['rm'] for call in calls)
    assert (folder / '.local/live-demo').exists()
    result, calls = run('reset', stdin='steerarco-live-demo\n', FAKE_STATE=state)
    assert result.returncode == 0, result.stderr
    assert ['rm', '-f', 'c1', 'c2'] in calls and ['network', 'rm', 'n1'] in calls
    assert ['volume', 'rm', 'steerarco-live-demo_live-postgres-data'] in calls
    assert not any('c3' in call for call in calls)
    assert not (folder / '.local/live-demo').exists() and not (folder / '.local/live-install.env').exists()


def test_wipe_all_removes_every_steerarco_project_image_and_agent_file_but_nothing_else(checkout):
    run, folder, home, _ = checkout
    initialised(folder / '.local/live')
    initialised(folder / '.local/custom-settings')
    run('remember', '--project', 'steerarco-live-x', '--config-dir', '.local/custom-settings')
    (folder / '.local/live-notes').mkdir()  # Not a settings folder: kept.
    agent = home / '.local/share/steerarco/agents/claim'
    agent.mkdir(parents=True)
    (agent / 'credential.json').write_text('{}')
    state = json.dumps({'containers': {'steerarco-live-old': ['a1'], 'steerarco-m1': ['m1'], 'unrelated': ['u1']},
                        'volumes': {'steerarco-live-old': ['v1'], 'unrelated': ['v2']},
                        'networks': {'steerarco-live-test': ['n1']},
                        'images': ['steerarco-live:local', 'steerarco-m1:local', 'postgres:18', 'unrelated:latest']})
    result, calls = run('wipe-all', stdin='no\n', FAKE_STATE=state)
    assert result.returncode == 1 and agent.exists() and (folder / '.local/live').exists()
    assert 'steerarco-live-old' in result.stdout and 'unrelated' not in result.stdout
    result, calls = run('wipe-all', stdin='DELETE ALL STEERARCO DATA\n', FAKE_STATE=state)
    assert result.returncode == 0, result.stderr
    assert ['rm', '-f', 'a1'] in calls and ['rm', '-f', 'm1'] in calls and ['volume', 'rm', 'v1'] in calls
    assert ['network', 'rm', 'n1'] in calls
    assert ['image', 'rm', 'steerarco-live:local', 'steerarco-m1:local'] in calls
    assert not any('u1' in call or 'v2' in call or 'unrelated:latest' in call or 'postgres:18' in call for call in calls)
    assert not (home / '.local/share/steerarco').exists()
    assert not (folder / '.local/live').exists() and not (folder / '.local/custom-settings').exists()
    assert (folder / '.local/live-notes').exists() and not (folder / '.local/live-install.env').exists()
    assert 'codex mcp remove steerarco' in result.stdout
