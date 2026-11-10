"""Independent human authority service for the local customer-evaluation profile.

Its protected password file and PostgreSQL login must never enter API/broker
configuration. Restart invalidates sessions. External identity qualification is
separate; no network identity provider is contacted by this service.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .contracts import ContractError, canonical, strict_loads
from .database import Database, KernelError, wire

# Fixed routing, never a caller-supplied SQL function or identifier.
ROUTES = {
    'kernel': ('kernel_command', {'confirm', 'delegate', 'approve', 'resume', 'replay'}),
    'bundle': ('bundle_command', {'approve', 'quarantine_ack', 'authorize_reprepare', 'close_unknown'}),
    'policy': ('scope_rules_command', {'publish', 'template'}),
    'package': ('package_registry_command', {'install', 'enable'}),
    'enrollment': ('agent_enrollment_command', {'create', 'reconnect', 'approve'}),
    'document': ('agent_document_command', {'approve'}),
    'connected': ('connected_execution_command', {'approve'}),
    'recovery': ('recovery_command', {'renew'}),
    'control': ('authority_control', {'workflow_role', 'membership', 'tenant_quota',
                                    'tenant_stop_release', 'account_stop_release'}),
    'evaluation': ('evaluation_recovery_command', {'close_notice_unknown'}),
}
COOKIE = 'steerarco_authority'
ITERATIONS = 600_000


def password_hash(password, *, salt=None):
    if not isinstance(password, str) or not 16 <= len(password) <= 1024:
        raise ValueError('Use a password of 16–1024 characters')
    salt = salt or secrets.token_hex(32)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f'pbkdf2-sha256:{ITERATIONS}:{salt}:{digest}'


def verify_password(password, encoded):
    if not isinstance(password, str) or len(password) > 1024:
        return False
    try:
        algorithm, count, salt, expected = encoded.split(':')
        if algorithm != 'pbkdf2-sha256' or int(count) != ITERATIONS:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(count)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


class Authority:
    def __init__(self, db, users, origin, runtime_origin, *, clock=time.time):
        self.db = db
        db.require_process_role('authority')
        a, r = urlsplit(origin), urlsplit(runtime_origin)
        for value in (a, r):
            if (value.scheme not in ('http', 'https') or not value.hostname or value.username
                    or value.password or value.path or value.query or value.fragment
                    or (value.scheme == 'http' and value.hostname not in ('localhost', '127.0.0.1', '[::1]', '::1'))):
                raise ValueError('PROTECTED_ORIGIN_REQUIRED')
        # Cookies are not port-bound. Different ports on one host are insufficient.
        if a.hostname == r.hostname:
            raise ValueError('AUTHORITY_REQUIRES_SEPARATE_HOST')
        self.origin, self.host, self.secure = origin, a.netloc, a.scheme == 'https'
        self.users = {}
        for user in users:
            if set(user) != {'username', 'password_hash', 'tenant_id', 'principal_id', 'name'}:
                raise ValueError('INVALID_AUTHORITY_USER')
            if user['username'] in self.users or not re.fullmatch(r'[A-Za-z0-9_.@-]{1,128}', user['username']):
                raise ValueError('INVALID_AUTHORITY_USER')
            UUID(user['tenant_id']); UUID(user['principal_id'])
            self.users[user['username']] = dict(user)
        self.clock, self.lock, self.sessions, self.failures = clock, threading.Lock(), {}, {}
        self.dummy_hash = password_hash(secrets.token_urlsafe(32))

    def check_origin(self, headers, *, mutation=False):
        if headers.get('Host') != self.host or (mutation and headers.get('Origin') != self.origin):
            raise ContractError('ORIGIN_DENIED')
        if headers.get('Authorization'):
            raise ContractError('INDEPENDENT_HUMAN_LOGIN_REQUIRED')

    def login(self, payload, remote):
        if set(payload) != {'username', 'password'} or not isinstance(payload['username'], str):
            raise ContractError('INVALID_SCHEMA')
        now = self.clock()
        with self.lock:
            # Bounded process-local rate limiter. Restart still requires a password.
            self.failures = {k: v for k, v in self.failures.items() if now - v[0] < 60}
            if self.failures.get(remote, (now, 0))[1] >= 5 or len(self.failures) >= 4096:
                raise ContractError('LOGIN_RATE_LIMITED')
            start, count = self.failures.get(remote, (now, 0))
            self.failures[remote] = (start, count + 1)
        user = self.users.get(payload['username'])
        valid = verify_password(payload['password'], user['password_hash'] if user else self.dummy_hash)
        if not user or not valid:
            raise ContractError('UNAUTHENTICATED')
        identity = {k: user[k] for k in ('tenant_id', 'principal_id', 'name')}
        identity['kind'] = 'HUMAN'
        self.check_identity(identity)
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.lock:
            self.failures.pop(remote, None)
            self.sessions = {k: v for k, v in self.sessions.items() if v['expires'] > now}
            if len(self.sessions) >= 4096:
                raise ContractError('SESSION_LIMIT')
            self.sessions[token] = {'identity': identity, 'csrf': csrf, 'expires': now + 3600}
        return {'identity': identity, 'csrf': csrf, 'profile': 'local-human-authority/1'}, self.cookie(token)

    def cookie(self, token):
        return (f'{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={3600 if token else 0}'
                + ('; Secure' if self.secure else ''))

    def authenticate(self, headers, *, mutation=False):
        self.check_origin(headers, mutation=mutation)
        cookies = SimpleCookie()
        try:
            cookies.load(headers.get('Cookie', ''))
            token = cookies[COOKIE].value
        except (KeyError, ValueError):
            raise ContractError('UNAUTHENTICATED') from None
        with self.lock:
            record = self.sessions.get(token)
            if not record or record['expires'] <= self.clock():
                self.sessions.pop(token, None)
                raise ContractError('UNAUTHENTICATED')
        if mutation and not hmac.compare_digest(headers.get('X-CSRF-Token', ''), record['csrf']):
            raise ContractError('CSRF_REQUIRED')
        self.check_identity(record['identity'])
        return record

    def check_identity(self, identity):
        self.db.require_authority(identity)

    def command(self, identity, area, route, key, payload):
        intent_confirmation = area == 'intent' and route == 'confirm'
        evaluation_approval = area == 'evaluation' and route == 'approve'
        workflow_command = area == 'workflow' and route in ('draft', 'validate', 'publish', 'layout', 'configure')
        if not (intent_confirmation or workflow_command or evaluation_approval) and (area not in ROUTES or route not in ROUTES[area][1]):
            raise ContractError('NOT_FOUND')
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,128}', key) or not isinstance(payload, dict):
            raise ContractError('INVALID_SCHEMA')
        if evaluation_approval:
            from .evaluation.bundles import Bundles
            from .evaluation.api_contracts import validate
            from .evaluation.fintech import job_view
            validate(payload, 'ApproveBundle')
            return validate(job_view(Bundles(self.db).approve_view(identity, payload, key)), 'JobView')
        if intent_confirmation:
            from .evaluation.bundles import Bundles
            from .evaluation.contracts import validate
            validate(payload, 'ConfirmIntent')
            return Bundles(self.db)._query(identity, 'SELECT steerarco.intent_confirm(%s,%s) AS result', (key, Jsonb(payload)))
        if workflow_command:
            from .evaluation.workflow_catalog import WorkflowCatalog, shape
            catalog = WorkflowCatalog(self.db)
            if route == 'validate':
                shape(payload, ['draft_id'])
                return catalog.validate_draft(identity, payload['draft_id'])
            return getattr(catalog, route)(identity, key, payload)
        function = ROUTES[area][0]
        if area == 'package':
            from .package_registry import PackageRegistry
            return PackageRegistry(self.db).command(identity['tenant_id'], identity['principal_id'], route, key, payload)
        if area == 'policy':
            from .scope_rules import validate_policy
            validate_policy(payload.get('policy'))
        try:
            with self.db.connection(identity['tenant_id'], identity['principal_id']) as conn:
                result = conn.execute(f'SELECT steerarco.{function}(%s,%s,%s) AS result',
                                     (route, key, Jsonb(payload))).fetchone()['result']
            return wire(result)
        except psycopg.errors.RaiseException as exc:
            raise KernelError(exc.diag.message_primary) from exc
        except psycopg.IntegrityError as exc:
            raise KernelError('INVALID_SCHEMA') from exc


class AuthorityHandler(BaseHTTPRequestHandler):
    server_version = 'SteerArcoAuthority/1'

    def log_message(self, *args):
        pass  # Do not log credentials, cookies or request bodies.

    def respond(self, status, body, cookie=None):
        data = canonical(body)
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'")
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(data)

    def error(self, exc):
        code = exc.code if isinstance(exc, (ContractError, KernelError)) else 'INVALID_SCHEMA'
        self.respond(401 if code == 'UNAUTHENTICATED' else 403, {'error': code})

    def do_GET(self):
        try:
            record = self.server.app.authenticate(self.headers)
            if self.path != '/authority/session':
                raise ContractError('NOT_FOUND')
            self.respond(200, {k: record[k] for k in ('identity', 'csrf')})
        except Exception as exc:
            self.error(exc)

    def do_POST(self):
        try:
            app = self.server.app
            app.check_origin(self.headers, mutation=True)
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ContractError('INVALID_SCHEMA')
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 1_000_000:
                raise ContractError('INVALID_SCHEMA')
            payload = strict_loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ContractError('INVALID_SCHEMA')
            if self.path == '/authority/login':
                result, cookie = app.login(payload, self.client_address[0])
                return self.respond(200, result, cookie)
            record = app.authenticate(self.headers, mutation=True)
            if self.path == '/authority/logout':
                if payload:
                    raise ContractError('INVALID_SCHEMA')
                with app.lock:
                    app.sessions = {k: v for k, v in app.sessions.items() if v is not record}
                return self.respond(200, {'signed_out': True}, app.cookie(''))
            match = re.fullmatch(r'/authority/([a-z_]+)/([a-z_]+)', self.path)
            if not match:
                raise ContractError('NOT_FOUND')
            result = app.command(record['identity'], match[1], match[2], self.headers.get('Idempotency-Key'), payload)
            self.respond(200, result)
        except Exception as exc:
            self.error(exc)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    path = Path(args.config)
    if path.stat().st_mode & 0o077:
        raise SystemExit('Authority configuration must be private (chmod 600)')
    config = json.loads(path.read_text())
    db = Database(os.environ['STEERARCO_AUTHORITY_DATABASE_URL'])
    db.startup_check()
    app = Authority(db, config['users'], config['origin'], config['runtime_origin'])
    server = ThreadingHTTPServer((config.get('bind', '127.0.0.1'), urlsplit(config['origin']).port or 443), AuthorityHandler)
    server.app = app
    server.serve_forever()


if __name__ == '__main__':
    main()
