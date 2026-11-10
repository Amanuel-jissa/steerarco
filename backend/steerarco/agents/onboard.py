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
import shlex
import sys
import tempfile
import time
import tomllib
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from uuid import UUID

from .client import GovernanceError, NoRedirect, endpoint_url, json_object

MAX_BYTES = 1_048_576
VERSION = '0.6.0'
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


def _without_root(arguments):
    """Arguments with a fixed-root binding removed, for comparing pairings."""
    if not isinstance(arguments, list):
        return arguments
    result = list(arguments)
    if '--root' in result:
        position = result.index('--root')
        del result[position:position + 2]
    return result


def _credential_argument(entry):
    arguments = entry.get('args') if isinstance(entry, dict) else None
    if not isinstance(arguments, list) or arguments.count('--credential-file') != 1:
        return None
    position = arguments.index('--credential-file')
    value = arguments[position + 1] if position + 1 < len(arguments) else None
    return value if isinstance(value, str) and value else None


def _same_pairing(entry, spec):
    return (isinstance(entry, dict) and entry.get('command') == spec['command']
            and _without_root(entry.get('args')) == _without_root(spec['args']))


def _steerarco_shaped(entry):
    """An entry this installer could have written (used where JSON has no markers)."""
    if not isinstance(entry, dict) or not isinstance(entry.get('command'), str):
        return False
    arguments = entry.get('args')
    if not isinstance(arguments, list) or any(not isinstance(value, str) for value in arguments):
        return False
    module = arguments[:2] == ['-m', 'steerarco.agents.mcp']
    artifact = len(arguments) >= 2 and arguments[0].endswith('.pyz') and arguments[1] == 'mcp'
    return (module or artifact) and _credential_argument(entry) is not None


def _stale(entry):
    """A previous pairing whose credential file is gone can never work again."""
    credential = _credential_argument(entry)
    return credential is not None and not Path(credential).exists()


def _managed_table(text):
    if text.count(START) != 1 or text.count(END) != 1:
        raise ValueError('CONFIGURATION_CHANGED')
    begin = text.index(START) + len(START)
    end = text.index(END)
    if end < begin:
        raise ValueError('CONFIGURATION_CHANGED')
    block = text[begin:end]
    headers = list(re.finditer(r'(?m)^[ \t]*\[mcp_servers\.steerarco\][ \t]*(?:#.*)?$', block))
    if len(headers) != 1:
        raise ValueError('CONFIGURATION_CHANGED')
    return begin, block, headers[0]


def _value_span(text, begin, block, header, name, expected):
    """Exact text extent of `name = value` in the managed table; value must equal expected."""
    assignments = list(re.finditer(r'(?m)^[ \t]*' + name + r'[ \t]*=[ \t]*', block))
    if len(assignments) != 1 or assignments[0].start() < header.end():
        raise ValueError('CONFIGURATION_CHANGED')
    if re.search(r'(?m)^[ \t]*\[', block[header.end():assignments[0].start()]):
        raise ValueError('CONFIGURATION_CHANGED')
    start = begin + assignments[0].end()
    # tomllib identifies the complete value even with multiline arrays, comments
    # or quoted brackets. No arbitrary TOML is serialized.
    for offset, character in enumerate(text[start:begin + len(block)]):
        if character not in ']"\'':
            continue
        try:
            value = tomllib.loads(name + ' = ' + text[start:start + offset + 1])
        except tomllib.TOMLDecodeError:
            continue
        if value == {name: expected}:
            return start, start + offset + 1
    raise ValueError('CONFIGURATION_CHANGED')


def _codex_set(original, current, command, arguments):
    """Replace only the managed command/args values, retaining every other byte."""
    text = original.decode()
    begin, block, header = _managed_table(text)
    edits = []
    if command != current.get('command'):
        edits.append((_value_span(text, begin, block, header, 'command', current.get('command')), json.dumps(command)))
    if arguments != current.get('args'):
        edits.append((_value_span(text, begin, block, header, 'args', current.get('args')), json.dumps(arguments)))
    changed = text
    for (start, stop), value in sorted(edits, key=lambda item: item[0][0], reverse=True):
        changed = changed[:start] + value + changed[stop:]
    expected = copy.deepcopy(tomllib.loads(text))
    expected['mcp_servers']['steerarco'].update(command=command, args=arguments)
    if tomllib.loads(changed) != expected:
        raise ValueError('CONFIGURATION_CHANGED')
    return changed.encode()


def install_config(agent_type, spec, *, home=None, replace=False):
    """Preserve every unrelated TOML byte/JSON value; never adopt foreign entries.

    An entry this installer wrote earlier is replaced when its credential file
    no longer exists (a previous, wiped pairing) or when the operator passes
    replace=True. An entry someone else wrote is never changed.
    """
    home = Path(home or Path.home())
    path = config_path(agent_type, home)
    original = path.read_bytes() if path.exists() else b''
    replaced = None
    if agent_type == 'codex':
        text = original.decode()
        parsed = tomllib.loads(text)
        current = parsed.get('mcp_servers', {}).get('steerarco')
        if current is not None:
            managed = START in text and END in text
            if managed and _same_pairing(current, spec):
                # Already installed (possibly bound to a root): record what is there.
                return {'path': str(path), 'spec': {'command': current['command'], 'args': list(current['args'])},
                        'agent_type': agent_type}
            if not managed:
                raise ValueError('EXISTING_MCP_CONFIGURATION')
            replaced = 'stale' if _stale(current) else 'previous' if replace else None
            if replaced is None:
                raise ValueError('EXISTING_STEERARCO_PAIRING')
            changed = _codex_set(original, current, spec['command'], spec['args'])
        else:
            if START in text or END in text:
                # Only our marker comments remain (for example after `codex mcp
                # remove steerarco`); drop those two lines before appending.
                text = ''.join(line for line in text.splitlines(keepends=True)
                               if line.strip() not in (START, END))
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
            existing = servers['steerarco']
            if _same_pairing(existing, spec) and existing.get('type') == 'stdio':
                return {'path': str(path), 'spec': {'command': existing['command'], 'args': list(existing['args'])},
                        'agent_type': agent_type}
            if not _steerarco_shaped(existing):
                raise ValueError('EXISTING_MCP_CONFIGURATION')
            replaced = 'stale' if _stale(existing) else 'previous' if replace else None
            if replaced is None:
                raise ValueError('EXISTING_STEERARCO_PAIRING')
            servers['steerarco'] = {**existing, **target}
        else:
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
    record = {'path': str(path), 'spec': spec, 'agent_type': agent_type}
    if replaced:
        record['replaced'] = replaced
    return record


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
    return _codex_set(original, current, current.get('command'), arguments)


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
        record = None
        if identity['agent_type'] in ('codex', 'claude'):
            record = install_config(identity['agent_type'], spec, home=home, replace=args.replace)
            private_write(directory/'installation.json', json.dumps(record).encode())
        print('REGISTERED '+identity['agent_id']+'; task authorization PER_ROOT_REQUIRED; external isolation UNVERIFIED.', flush=True)
        if record and record.get('replaced') == 'stale':
            print('Replaced an earlier SteerArco entry whose credential no longer exists (a backup of the old file was kept).', flush=True)
        elif record and record.get('replaced') == 'previous':
            print('Replaced the previous SteerArco pairing (a backup was kept). Revoke the old agent in Connected Agents.', flush=True)
        print('Credential file: '+str(credential), flush=True)
        uninstall = [sys.executable] + ([str(artifact)] if artifact else ['-m', 'steerarco.agents.onboard'])
        print('Uninstall: '+' '.join(shlex.quote(value) for value in uninstall + ['uninstall', '--credential-file', str(credential)]), flush=True)
        if record:
            name = 'Codex' if identity['agent_type'] == 'codex' else 'Claude Code'
            print('Next: quit '+name+' if it is running and start it again so it loads the SteerArco tools.', flush=True)


BLOCKED_HELP = {
    'EXISTING_STEERARCO_PAIRING': 'This agent is already paired with SteerArco and that pairing still works. To replace it '
                                  'with this one, run the same pairing command again with --replace added at the end, '
                                  'then revoke the old agent in Connected Agents.',
    'EXISTING_MCP_CONFIGURATION': 'The agent configuration already has a "steerarco" MCP server that SteerArco did not '
                                  'create, so it was left untouched. Remove it (for Codex: codex mcp remove steerarco) '
                                  'and run the pairing command again.',
    'CONFIGURATION_CHANGED': 'The SteerArco entry in the agent configuration was edited by hand, so it was left untouched. '
                             'Remove it (for Codex: codex mcp remove steerarco) and run the pairing command again.',
    'TRANSPORT_UNCERTAIN': 'The SteerArco server could not be reached. Check that it is running and run the same command again.',
    'ARTIFACT_INTEGRITY': 'The downloaded bridge did not match the dashboard. Create a new pairing command.',
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    pairing = modes.add_parser('pair')
    pairing.add_argument('--server', required=True)
    pairing.add_argument('--claim', required=True)
    pairing.add_argument('--artifact-digest')
    pairing.add_argument('--wait-seconds', type=int, default=300)
    pairing.add_argument('--replace', action='store_true',
                         help='Replace an existing, working SteerArco pairing in the agent configuration')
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
        code = exc.code if isinstance(exc, GovernanceError) else str(exc)[:120]
        print('BLOCKED: '+(code if isinstance(exc, GovernanceError) else type(exc).__name__+': '+code), file=sys.stderr)
        if code in BLOCKED_HELP:
            print(BLOCKED_HELP[code], file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
