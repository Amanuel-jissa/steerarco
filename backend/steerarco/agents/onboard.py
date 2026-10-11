"""Integrity-pinned, idempotent device setup for external governed agents."""
from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import sys
import tempfile
import time
import tomllib
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from uuid import UUID

from .client import GovernanceError, NoRedirect, endpoint_url, json_object

MAX_BYTES = 1_048_576
VERSION = '0.3.2'
START = '# BEGIN STEERARCO MANAGED MCP v1'
END = '# END STEERARCO MANAGED MCP v1'


def private_write(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError('SYMLINK_DENIED')
    handle, temporary = tempfile.mkstemp(prefix='.steerarco-', dir=path.parent)
    try:
        os.fchmod(handle, 0o600)
        with os.fdopen(handle, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def pairing_request(server, route, claim, device):
    request = Request(endpoint_url(server)+'/v1/enrollment/'+route,
                      data=json.dumps({'claim': claim, 'device_secret': device}).encode(),
                      headers={'Content-Type': 'application/json', 'Accept': 'application/json'}, method='POST')
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(MAX_BYTES+1)
            if len(raw) > MAX_BYTES:
                raise GovernanceError('RESPONSE_LIMIT')
            return json_object(raw)
    except HTTPError as exc:
        try:
            result = json_object(exc.read(MAX_BYTES))
        except GovernanceError:
            result = {}
        raise GovernanceError(result.get('code', result.get('reason_code', 'HTTP_ERROR'))) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise GovernanceError('TRANSPORT_UNCERTAIN') from exc


def invocation(credential_file, *, artifact=None, root=None):
    if artifact:
        command = [sys.executable, str(Path(artifact).resolve()), 'mcp']
    else:
        command = [sys.executable, '-m', 'steerarco.agents.mcp']
    command += ['--credential-file', str(Path(credential_file).resolve())]
    if root:
        command += ['--root', str(UUID(root))]
    return {'command': command[0], 'args': command[1:]}


def config_path(agent_type, home):
    if agent_type == 'codex':
        # Honor Codex's existing official configuration directory.
        return Path(os.environ.get('CODEX_HOME', str(home/'.codex')))/'config.toml'
    if agent_type == 'claude':
        return home/'.claude.json'
    raise ValueError('UNSUPPORTED_AGENT_TYPE')


def install_config(agent_type, spec, *, home=None):
    """Preserve every unrelated TOML byte/JSON value; refuse entry collisions."""
    home = Path(home or Path.home())
    path = config_path(agent_type, home)
    original = path.read_bytes() if path.exists() else b''
    if agent_type == 'codex':
        text = original.decode()
        parsed = tomllib.loads(text)
        current = parsed.get('mcp_servers', {}).get('steerarco')
        if current is not None:
            if current == spec and START in text and END in text:
                return {'path': str(path), 'spec': spec, 'agent_type': agent_type}
            raise ValueError('EXISTING_MCP_CONFIGURATION')
        block = ('\n'+START+'\n[mcp_servers.steerarco]\ncommand = '+json.dumps(spec['command'])+
                 '\nargs = '+json.dumps(spec['args'])+'\n'+END+'\n')
        changed = (text+block).encode()
    else:
        parsed = json_object(original) if original else {}
        servers = parsed.setdefault('mcpServers', {})
        if not isinstance(servers, dict):
            raise ValueError('INVALID_EXISTING_CONFIGURATION')
        target = dict(spec, type='stdio')
        if 'steerarco' in servers:
            if servers['steerarco'] == target:
                return {'path': str(path), 'spec': spec, 'agent_type': agent_type}
            raise ValueError('EXISTING_MCP_CONFIGURATION')
        servers['steerarco'] = target
        changed = (json.dumps(parsed, ensure_ascii=False, indent=2)+'\n').encode()
    # A protected backup retains the original without overwriting earlier ones.
    if original:
        backup = path.parent/('.steerarco-backup-'+hashlib.sha256(original).hexdigest())
        if not backup.exists():
            private_write(backup, original)
    if (path.read_bytes() if path.exists() else b'') != original:
        raise ValueError('CONFIGURATION_CHANGED')
    private_write(path, changed)
    return {'path': str(path), 'spec': spec, 'agent_type': agent_type}


def uninstall_config(record):
    """Remove our matching entry, preserving newer operator changes."""
    path = Path(record['path'])
    if not path.exists():
        return
    original = path.read_bytes()
    if record['agent_type'] == 'codex':
        text = original.decode()
        current = tomllib.loads(text).get('mcp_servers', {}).get('steerarco')
        if current is None:
            return
        if current != record['spec'] or text.count(START) != 1 or text.count(END) != 1:
            raise ValueError('CONFIGURATION_CHANGED')
        before, rest = text.split(START, 1)
        _managed, after = rest.split(END, 1)
        before = before[:-1] if before.endswith('\n') else before
        after = after[1:] if after.startswith('\n') else after
        if after and before and not before.endswith('\n') and not after.startswith('\n'):
            after = '\n'+after
        changed = (before+after).encode()
    else:
        parsed = json_object(original)
        current = parsed.get('mcpServers', {}).get('steerarco')
        if current is None:
            return
        if current != dict(record['spec'], type='stdio'):
            raise ValueError('CONFIGURATION_CHANGED')
        del parsed['mcpServers']['steerarco']
        changed = (json.dumps(parsed, ensure_ascii=False, indent=2)+'\n').encode()
    if path.read_bytes() != original:
        raise ValueError('CONFIGURATION_CHANGED')
    private_write(path, changed)



def _bound_spec(spec, root):
    updated = dict(spec)
    arguments = spec.get('args')
    if (not isinstance(spec.get('command'), str) or not isinstance(arguments, list)
            or any(not isinstance(value, str) for value in arguments)
            or arguments.count('--root') > 1):
        raise ValueError('CONFIGURATION_CHANGED')
    updated['args'] = list(arguments)
    if '--root' in arguments:
        position = arguments.index('--root')
        if position + 1 == len(arguments):
            raise ValueError('CONFIGURATION_CHANGED')
        UUID(arguments[position + 1])
        if root is None:
            # Unbind: back to the proposal-only tools for the next task.
            del updated['args'][position:position + 2]
        else:
            updated['args'][position + 1] = root
    elif root is not None:
        updated['args'] += ['--root', root]
    return updated


def _codex_bound_bytes(original, current, arguments):
    """Replace only the managed args value, retaining native per-tool settings."""
    text = original.decode()
    if text.count(START) != 1 or text.count(END) != 1:
        raise ValueError('CONFIGURATION_CHANGED')
    begin = text.index(START) + len(START)
    end = text.index(END)
    if end < begin:
        raise ValueError('CONFIGURATION_CHANGED')
    block = text[begin:end]
    headers = list(re.finditer(r'(?m)^[ \t]*\[mcp_servers\.steerarco\][ \t]*(?:#.*)?$', block))
    assignments = list(re.finditer(r'(?m)^[ \t]*args[ \t]*=[ \t]*', block))
    if len(headers) != 1 or len(assignments) != 1 or assignments[0].start() < headers[0].end():
        raise ValueError('CONFIGURATION_CHANGED')
    between = block[headers[0].end():assignments[0].start()]
    if re.search(r'(?m)^[ \t]*\[', between):
        raise ValueError('CONFIGURATION_CHANGED')
    start = begin + assignments[0].end()
    # tomllib identifies the complete array even with multiline values, comments
    # or a closing bracket inside a quoted path. No arbitrary TOML is serialized.
    stop = None
    for offset, character in enumerate(text[start:begin + len(block)]):
        if character != ']':
            continue
        try:
            value = tomllib.loads('args = ' + text[start:start + offset + 1])
        except tomllib.TOMLDecodeError:
            continue
        if value == {'args': current['args']}:
            stop = start + offset + 1
            break
    if stop is None:
        raise ValueError('CONFIGURATION_CHANGED')
    changed = (text[:start] + json.dumps(arguments) + text[stop:]).encode()
    expected = copy.deepcopy(tomllib.loads(text))
    expected['mcp_servers']['steerarco']['args'] = arguments
    if tomllib.loads(changed.decode()) != expected:
        raise ValueError('CONFIGURATION_CHANGED')
    return changed


def bind_config(record, root):
    """Bind a new process root (or None to unbind) without adopting native settings."""
    root = str(UUID(root)) if root is not None else None
    path = Path(record['path'])
    if path.is_symlink():
        raise ValueError('SYMLINK_DENIED')
    original = path.read_bytes()
    if len(original) > MAX_BYTES:
        raise ValueError('CONFIGURATION_LIMIT')
    if record['agent_type'] == 'codex':
        parsed = tomllib.loads(original.decode())
        current = parsed.get('mcp_servers', {}).get('steerarco')
    elif record['agent_type'] == 'claude':
        parsed = json_object(original)
        current = parsed.get('mcpServers', {}).get('steerarco')
    else:
        raise ValueError('UNSUPPORTED_AGENT_TYPE')
    expected = dict(record['spec'])
    if record['agent_type'] == 'claude':
        expected['type'] = 'stdio'
    # Installed fields, especially interpreter, credential path and old root,
    # must still match. Newly added native settings stay outside our ownership.
    if not isinstance(current, dict) or any(current.get(key) != value for key, value in expected.items()):
        raise ValueError('CONFIGURATION_CHANGED')
    updated = _bound_spec(record['spec'], root)
    unchanged = current['args'] == updated['args']
    if record['agent_type'] == 'codex':
        changed = _codex_bound_bytes(original, current, updated['args'])
    else:
        parsed['mcpServers']['steerarco']['args'] = updated['args']
        changed = (json.dumps(parsed, ensure_ascii=False, indent=2) + '\n').encode()
    if unchanged:
        return dict(record, spec=updated)
    backup = path.parent / ('.steerarco-backup-' + hashlib.sha256(original).hexdigest())
    if not backup.exists():
        private_write(backup, original)
    if path.read_bytes() != original:
        raise ValueError('CONFIGURATION_CHANGED')
    private_write(path, changed)
    return dict(record, spec=updated)


def pair(args, home):
    server = endpoint_url(args.server)
    claim_hash = hashlib.sha256(args.claim.encode()).hexdigest()
    directory = home/'.local/share/steerarco/agents'/claim_hash
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory/'setup.lock').open('a') as lock:
        os.chmod(directory/'setup.lock', 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = directory/'pairing.json'
        credential = directory/'credential.json'
        state = json_object(pending.read_bytes()) if pending.exists() else {'device_secret': secrets.token_urlsafe(32), 'server_url': server}
        if state['server_url'] != server:
            raise ValueError('PAIRING_SERVER_CHANGED')
        if not pending.exists():
            private_write(pending, json.dumps(state).encode())
        if credential.exists():
            identity = json_object(credential.read_bytes())
        else:
            info = pairing_request(server, 'device', args.claim, state['device_secret'])
            print('Device fingerprint: '+info['device_fingerprint'], flush=True)
            print('Approve this fingerprint in Connected Agents. Registration grants no task authority.', flush=True)
            until = time.monotonic()+min(args.wait_seconds, 600)
            while info['state'] != 'APPROVED':
                if time.monotonic() >= until:
                    print('WAITING_APPROVAL: rerun the same command before expiry.', flush=True)
                    return
                time.sleep(2)
                info = pairing_request(server, 'device', args.claim, state['device_secret'])
            identity = pairing_request(server, 'redeem', args.claim, state['device_secret'])
            identity['server_url'] = server
            private_write(credential, json.dumps(identity).encode())
            pending.unlink(missing_ok=True)
        artifact = Path(sys.argv[0]).resolve() if sys.argv[0].endswith('.pyz') else None
        if artifact and hashlib.sha256(artifact.read_bytes()).hexdigest() != args.artifact_digest:
            raise ValueError('ARTIFACT_INTEGRITY')
        spec = invocation(credential, artifact=artifact)
        if identity['agent_type'] in ('codex', 'claude'):
            record = install_config(identity['agent_type'], spec, home=home)
            private_write(directory/'installation.json', json.dumps(record).encode())
        print('REGISTERED '+identity['agent_id']+'; task authorization PER_ROOT_REQUIRED; external isolation UNVERIFIED.', flush=True)
        print('Credential file: '+str(credential), flush=True)
        print('Uninstall: python3 '+str(artifact or '-m steerarco.agents.onboard')+' uninstall --credential-file '+str(credential), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    pairing = modes.add_parser('pair')
    pairing.add_argument('--server', required=True)
    pairing.add_argument('--claim', required=True)
    pairing.add_argument('--artifact-digest')
    pairing.add_argument('--wait-seconds', type=int, default=300)
    uninstall = modes.add_parser('uninstall')
    uninstall.add_argument('--credential-file', type=Path, required=True)
    binding = modes.add_parser('bind')
    binding.add_argument('--credential-file', type=Path, required=True)
    binding.add_argument('--root', required=True)
    unbinding = modes.add_parser('unbind', help='Return the managed MCP entry to proposal-only tools')
    unbinding.add_argument('--credential-file', type=Path, required=True)
    modes.add_parser('mcp', add_help=False)
    args, rest = parser.parse_known_args(argv)
    if args.mode == 'mcp':
        from .mcp import main as mcp_main
        return mcp_main(rest)
    if rest:
        parser.error('unrecognized arguments')
    try:
        if args.mode == 'pair':
            return pair(args, Path(os.environ.get('STEERARCO_AGENT_HOME', str(Path.home()))))
        directory = args.credential_file.parent
        record_path = directory/'installation.json'
        if args.mode == 'uninstall':
            if record_path.exists():
                uninstall_config(json_object(record_path.read_bytes()))
                record_path.unlink()
            args.credential_file.unlink(missing_ok=True)
            (directory/'pairing.json').unlink(missing_ok=True)
            print('Local integration removed. Revoke the agent in the operator dashboard to revoke remote access.')
        elif args.mode in ('bind', 'unbind'):
            with (directory/'setup.lock').open('a') as lock:
                os.chmod(directory/'setup.lock', 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX)
                original_record = record_path.read_bytes()
                record = json_object(original_record)
                root = str(UUID(args.root)) if args.mode == 'bind' else None
                installed = bind_config(record, root)
                if record_path.read_bytes() != original_record:
                    raise ValueError('CONFIGURATION_CHANGED')
                private_write(record_path, json.dumps(installed).encode())
            if root:
                print('MCP process pinned to root '+root+'. Server confirmation and authority remain required.')
            else:
                print('MCP process unbound: only package listing and task proposal tools remain. Restart the agent.')
    except (GovernanceError, ValueError, OSError) as exc:
        # Never echo a provider token, claim, payload, traceback or HTTP body.
        print('BLOCKED: '+(exc.code if isinstance(exc, GovernanceError) else type(exc).__name__+': '+str(exc)[:120]), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
