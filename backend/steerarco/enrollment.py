"""Durable tenant-bound device pairing, with no task or approval authority."""
from __future__ import annotations

import hashlib
import io
import re
import secrets
import shlex
import zipfile
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .agents.client import endpoint_url
from .contracts import ContractError
from .database import wire

ARTIFACT_VERSION = '0.6.0'
# The pairing command runs under the newest Python 3.12+ on PATH. A bare
# `python3` is often an older system or Anaconda interpreter on a Mac; the
# installed MCP entry then pointed at that interpreter. Extra arguments after
# the claim (for example --replace) pass through to the installer.
PYTHON_SELECTOR = ('for p in python3.14 python3.13 python3.12 python3; do '
                   'if command -v "$p" >/dev/null 2>&1 && "$p" -c "import sys; sys.exit(sys.version_info < (3, 12))" 2>/dev/null; '
                   'then exec "$p" "$@"; fi; done; '
                   'echo "SteerArco pairing needs Python 3.12 or newer. Install it from https://www.python.org/downloads/ '
                   'and run this command again." >&2; exit 1')
AGENT_TYPES = ('codex', 'claude', 'http')


def secret_hash(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}', value):
        raise ContractError('INVALID_ENROLLMENT_SECRET')
    return hashlib.sha256(value.encode()).hexdigest()


def uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ContractError('INVALID_SCHEMA') from exc


class Enrollment:
    def __init__(self, application):
        self.app = application

    def artifact_bytes(self):
        """Deterministic stdlib-only zipapp; operator pins its exact integrity."""
        root = Path(__file__).resolve().parent
        sources = {'steerarco/__init__.py': b'', 'steerarco/agents/__init__.py': b'',
                   '__main__.py': b'from steerarco.agents.onboard import main\nraise SystemExit(main())\n'}
        for name in ('client.py', 'onboard.py', 'mcp.py', 'evaluation_schema.py', 'evaluation_wire.py'):
            sources['steerarco/agents/'+name] = (root/'agents'/name).read_bytes()
        result = io.BytesIO()
        with zipfile.ZipFile(result, 'w', zipfile.ZIP_STORED) as archive:
            for name, contents in sorted(sources.items()):
                info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o600 << 16
                archive.writestr(info, contents)
        return result.getvalue()

    def _sql(self, function, parameters, identity=None):
        try:
            if identity:
                with self.app.db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                    return wire(conn.execute('SELECT steerarco.'+function+' AS result', parameters).fetchone()['result'])
            with psycopg.connect(self.app.db.dsn, row_factory=dict_row) as conn:
                conn.execute('SET LOCAL statement_timeout = 15000')
                return wire(conn.execute('SELECT steerarco.'+function+' AS result', parameters).fetchone()['result'])
        except psycopg.errors.RaiseException as exc:
            raise ContractError(exc.diag.message_primary) from exc
        except (psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation,
                psycopg.errors.NotNullViolation, psycopg.errors.NumericValueOutOfRange) as exc:
            raise ContractError('INVALID_SCHEMA') from exc

    def authenticate(self, token):
        try:
            hashed = secret_hash(token)
        except ContractError:
            raise ContractError('UNAUTHENTICATED') from None
        return self._sql('agent_token_identity(%s)', (hashed,))

    def read(self, identity, path):
        if path == '/agents':
            return self._sql('agent_enrollment_read(%s,%s)', ('agents', None), identity)
        match = re.fullmatch(r'/enrollment/([0-9a-f-]+)', path)
        if match:
            return self._sql('agent_enrollment_read(%s,%s)', ('enrollment', uuid(match[1])), identity)
        raise ContractError('NOT_FOUND')

    def _issued(self, result, claim, server_url):
        sha = hashlib.sha256(self.artifact_bytes()).hexdigest()
        # The command contains a short-lived one-use claim only. A separate
        # operator fingerprint approval is mandatory before credential issuance.
        bootstrap = ("import hashlib,os,pathlib,subprocess,sys,tempfile,urllib.request;"
                     "u,h,s,c,*x=sys.argv[1:];"
                     "b=urllib.request.urlopen(u,timeout=15).read(1048577);"
                     "(len(b)<=1048576 and hashlib.sha256(b).hexdigest()==h) or sys.exit('ARTIFACT_INTEGRITY');"
                     "d=pathlib.Path(os.environ.get('STEERARCO_AGENT_HOME',str(pathlib.Path.home())))/'.local/share/steerarco/artifacts';d.mkdir(parents=True,exist_ok=True,mode=448);"
                     "p=d/(h+'.pyz');f,t=tempfile.mkstemp(dir=d);os.close(f);pathlib.Path(t).write_bytes(b);os.chmod(t,384);os.replace(t,p);"
                     "sys.exit(subprocess.run([sys.executable,str(p),'pair','--server',s,'--claim',c,'--artifact-digest',h]+x).returncode)")
        result['command'] = ' '.join(shlex.quote(v) for v in (
            'sh', '-c', PYTHON_SELECTOR, 'steerarco-pair', '-c', bootstrap,
            server_url+'/v1/enrollment/artifact', sha, server_url, claim))
        result['artifact'] = {'version': ARTIFACT_VERSION, 'sha256': sha, 'integrity': 'sha256-pinned-zipapp'}
        return result

    def mutate(self, identity, path, key, payload):
        if not isinstance(payload, dict) or not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,128}', key):
            raise ContractError('INVALID_SCHEMA')
        if path == '/enrollment':
            if set(payload) - {'name', 'agent_type', 'server_url', 'expires_in'} or not {'name', 'agent_type', 'server_url'} <= set(payload):
                raise ContractError('INVALID_SCHEMA')
            if payload['agent_type'] not in AGENT_TYPES or not isinstance(payload['name'], str) or not 1 <= len(payload['name'].strip()) <= 80:
                raise ContractError('INVALID_SCHEMA')
            route = 'create'
            p = dict(payload, name=payload['name'].strip())
        else:
            match = re.fullmatch(r'/enrollment/([0-9a-f-]+)/approve', path)
            if match:
                if set(payload) != {'device_fingerprint', 'expected_revision'}:
                    raise ContractError('INVALID_SCHEMA')
                p = dict(payload, enrollment_id=uuid(match[1]))
                return self._sql('agent_enrollment_command(%s,%s,%s)', ('approve', key, Jsonb(p)), identity)
            match = re.fullmatch(r'/agents/([0-9a-f-]+)/(suspend|revoke|reconnect)', path)
            if not match:
                raise ContractError('NOT_FOUND')
            route = match[2]
            expected = {'expected_revision', 'server_url'} if route == 'reconnect' else {'expected_revision'}
            if set(payload) != expected:
                raise ContractError('INVALID_SCHEMA')
            p = dict(payload, agent_id=uuid(match[1]))
            if route != 'reconnect':
                return self._sql('agent_enrollment_command(%s,%s,%s)', (route, key, Jsonb(p)), identity)
            p.update(name='reconnect', agent_type='http')
        try:
            server = endpoint_url(p['server_url'])
        except (ValueError, TypeError, AttributeError) as exc:
            raise ContractError('INVALID_SERVER_URL') from exc
        claim = secrets.token_urlsafe(32)
        p.update(server_url=server, claim_hash=secret_hash(claim), expires_in=str(p.get('expires_in', '600')),
                 fixture_only=getattr(self.app, 'mode', 'local-fixture') == 'local-fixture')
        result = self._sql('agent_enrollment_command(%s,%s,%s)', (route, key, Jsonb(p)), identity)
        return self._issued(result, claim, server)

    def public(self, path, payload):
        if not isinstance(payload, dict) or set(payload) != {'claim', 'device_secret'}:
            raise ContractError('INVALID_SCHEMA')
        route = {'/enrollment/device': 'device', '/enrollment/redeem': 'redeem'}.get(path)
        if not route:
            raise ContractError('NOT_FOUND')
        p = {'claim_hash': secret_hash(payload['claim']), 'device_hash': secret_hash(payload['device_secret'])}
        token = 'sa_agent_'+secrets.token_urlsafe(48) if route == 'redeem' else None
        if token:
            p['token_hash'] = secret_hash(token)
        result = self._sql('agent_pairing_public(%s,%s)', (route, Jsonb(p)))
        if token:
            result['token'] = token
            if getattr(self.app, 'agent_api_profile', None) == 'evaluation-v2':
                result['api_profile'] = 'evaluation-v2'
        return result
