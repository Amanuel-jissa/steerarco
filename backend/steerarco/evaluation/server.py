"""Local customer-evaluation processes with independent deployed SQL logins."""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
from pathlib import Path
import re
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import psycopg

from ..authority import Authority
from ..contracts import ContractError, canonical, strict_loads
from ..database import Database, KernelError
from ..enrollment import Enrollment, secret_hash
from ..storage import FileStore
from .api_contracts import validate
from .application import EvaluationApplication
from .broker_service import BrokerClient, EvaluationBroker
from .bundles import Bundles
from .simulator import Simulator


class EvaluationAuthority(Authority):
    def check_identity(self, identity):
        # Viewing with a separately authenticated human session is distinct from
        # widening. Every widening still calls require_authority in SQL.
        Bundles(self.db)._query(identity, 'SELECT steerarco.evaluation_human_session() AS result', ())


def error_status(code):
    if code == 'UNAUTHENTICATED': return 401
    if code == 'NOT_FOUND': return 404
    if code in ('TRANSPORT_UNCERTAIN', 'AUTHORITY_UNAVAILABLE'): return 503
    if code in ('VIEW_CHANGED','VIEW_REVISION_CHANGED','VERSION_CHANGED','COMMAND_HASH_MISMATCH','EXPOSURE_CHANGED','PROPOSAL_CONFLICT','STATE_CONFLICT'): return 409
    if code.startswith(('INVALID_', 'MISSING_', 'UNSUPPORTED_')) or code == 'IDEMPOTENCY_KEY_REQUIRED': return 422
    return 403


class Handler(BaseHTTPRequestHandler):
    server_version = 'SteerArcoEvaluation/2'

    def log_message(self, *args): pass

    def send(self, status, body, *, cookie=None, mime='application/json'):
        data = canonical(body) if mime == 'application/json' else body
        self.send_response(status)
        for key, value in {'Content-Type': mime, 'Content-Length': str(len(data)), 'Cache-Control':'no-store',
                'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
                'X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'}.items():
            self.send_header(key, value)
        if cookie: self.send_header('Set-Cookie', cookie)
        self.end_headers(); self.wfile.write(data)

    def authenticate(self, mutation=False):
        config = self.server.config
        if self.headers.get('Host') != urlsplit(config['origin']).netloc:
            raise ContractError('ORIGIN_DENIED')
        if config['role'] == 'authority':
            return self.server.app.authority.authenticate(self.headers, mutation=mutation)['identity']
        if config['role'] != 'api' or self.headers.get('Cookie') or self.headers.get('Origin'):
            raise ContractError('INDEPENDENT_AGENT_TOKEN_REQUIRED')
        token = self.headers.get('Authorization', '').removeprefix('Bearer ')
        try: hashed = secret_hash(token)
        except ContractError: raise ContractError('UNAUTHENTICATED') from None
        return self.server.app.enrollment._sql('evaluation_agent_identity(%s)', (hashed,))

    def body(self):
        if self.headers.get('Content-Type','').split(';')[0] != 'application/json' or self.headers.get('Transfer-Encoding'):
            raise ContractError('INVALID_SCHEMA')
        try: length = int(self.headers.get('Content-Length', '0'))
        except ValueError: raise ContractError('INVALID_SCHEMA') from None
        if not 0 < length <= 1_000_000: raise ContractError('INVALID_SCHEMA')
        value = strict_loads(self.rfile.read(length))
        if not isinstance(value, dict): raise ContractError('INVALID_SCHEMA')
        return value

    def failure(self, exc, actor=None):
        code = exc.code if isinstance(exc, (ContractError, KernelError)) else 'AUTHORITY_UNAVAILABLE'
        view = None
        match = re.fullmatch(r'/v2/evaluation/jobs/([0-9a-f-]+)/actions/[a-z_]+', self.path)
        if actor and match:
            try: view = self.server.app.status(actor, match[1])['view']
            except Exception: pass
        self.send(error_status(code), validate({'schema_version':'steerarco.error/2','code':code,
            'message':code.replace('_',' ').capitalize()+'.','view':view}, 'ErrorResponse'))

    def do_GET(self):
        actor = None
        try:
            config = self.server.config
            if self.headers.get('Host') != urlsplit(config['origin']).netloc: raise ContractError('ORIGIN_DENIED')
            if config['role'] == 'authority' and not self.path.startswith(('/v2/', '/authority/')):
                path = 'evaluation.html' if self.path in ('/', '/evaluation', '/evaluation.html') else self.path.lstrip('/')
                if not re.fullmatch(r'(evaluation\.html|assets/[A-Za-z0-9_.-]+)', path): raise ContractError('NOT_FOUND')
                root = Path(config['static_dir']).resolve(); file = (root/path).resolve()
                if not file.is_relative_to(root) or not file.is_file(): raise ContractError('NOT_FOUND')
                return self.send(200, file.read_bytes(), mime=mimetypes.guess_type(str(file))[0] or 'application/octet-stream')
            if config['role'] == 'api' and self.path == '/v1/enrollment/artifact':
                return self.send(200, self.server.app.enrollment.artifact_bytes(), mime='application/octet-stream')
            actor = self.authenticate()
            if self.path == '/authority/session':
                record = self.server.app.authority.authenticate(self.headers)
                return self.send(200, {k:record[k] for k in ('identity','csrf')})
            self.send(200, self.server.app.read(actor, self.path))
        except Exception as exc: self.failure(exc, actor)

    def do_POST(self):
        actor = None
        try:
            config = self.server.config
            if self.headers.get('Host') != urlsplit(config['origin']).netloc: raise ContractError('ORIGIN_DENIED')
            if config['role'] == 'broker':
                if self.headers.get('Origin') or self.headers.get('Cookie') or not hmac.compare_digest(
                    self.headers.get('Authorization',''), 'Bearer '+config['rpc_token']): raise ContractError('UNAUTHENTICATED')
                routes={'/internal/request':'request','/internal/fixture':'fixture','/internal/fixture-stats':'fixture_stats'}
                if self.path not in routes: raise ContractError('NOT_FOUND')
                p = self.body()
                if set(p) != {'tenant_id','request_id'}: raise ContractError('INVALID_SCHEMA')
                args=[p['tenant_id']] if self.path=='/internal/fixture-stats' else [p['tenant_id'],p['request_id']]
                return self.send(200, getattr(self.server.app,routes[self.path])(*args))
            if config['role'] == 'authority':
                authority = self.server.app.authority
                authority.check_origin(self.headers, mutation=True)
                if self.path == '/authority/login':
                    result, cookie = authority.login(self.body(), self.client_address[0])
                    return self.send(200, result, cookie=cookie)
            if config['role'] == 'api' and self.path in ('/v1/enrollment/device','/v1/enrollment/redeem'):
                if self.headers.get('Origin') or self.headers.get('Cookie'): raise ContractError('ORIGIN_DENIED')
                return self.send(200, self.server.app.enrollment.public(self.path[3:], self.body()))
            actor = self.authenticate(mutation=True); payload = self.body()
            if config['role'] == 'authority' and self.path == '/authority/logout':
                validate(payload,'Empty'); record = authority.authenticate(self.headers, mutation=True)
                with authority.lock:
                    authority.sessions = {k:v for k,v in authority.sessions.items() if v is not record}
                return self.send(200, {'signed_out':True}, cookie=authority.cookie(''))
            self.send(200, self.server.app.mutate(actor, self.path, self.headers.get('Idempotency-Key'), payload))
        except Exception as exc: self.failure(exc, actor)


def build(config):
    role = config['role']; db = Database(config['database_url'])
    db.require_process_role(role); db.startup_check()
    with psycopg.connect(db.dsn) as conn:
        if not conn.execute("SELECT 1 FROM steerarco.schema_migrations WHERE version='039_evaluation_restore_fence'").fetchone():
            raise KernelError('SCHEMA_VERSION_MISMATCH')
    if config.get('profile') != 'SIMULATOR': raise ContractError('UNQUALIFIED_PROFILE')
    origin = urlsplit(config['origin'])
    if origin.scheme != 'http' or origin.hostname not in ('127.0.0.1', 'localhost') or origin.path:
        raise ValueError('LOCAL_EVALUATION_ONLY')
    if role == 'broker':
        app = EvaluationBroker(db, FileStore(config['store_dir'], config['writer_database_url']),
            Simulator(config['simulator_file']), config['services'])
    else:
        authority = EvaluationAuthority(db, config['users'], config['origin'], config['runtime_origin']) if role == 'authority' else None
        app = EvaluationApplication(db, BrokerClient(config['broker_origin'], config['rpc_token']), authority=authority)
        app.mode = 'local-fixture'; app.enrollment = Enrollment(app)
    server = ThreadingHTTPServer(('127.0.0.1', origin.port), Handler)
    server.app, server.config = app, config
    return server


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--config', type=Path, required=True); args = parser.parse_args()
    from .restore import require_unfenced
    require_unfenced(args.config.resolve().parent)
    if args.config.is_symlink() or args.config.stat().st_mode & 0o077:
        raise SystemExit('Private configuration file (mode 600) required')
    config = json.loads(args.config.read_text())
    build(config).serve_forever()


if __name__ == '__main__': main()
