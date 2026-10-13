"""Loopback dashboard fixture on real PostgreSQL 18 with a simulated Gmail.

Runs the production HTTP handler, kernel, connected broker and built dashboard
against a fresh disposable database (STEERARCO_TEST_ADMIN_DSN). The operator
signs in with a synthetic identity token; Gmail and Google's token endpoint are
in-memory. It drives the from-scratch draft-and-send walkthrough in a real
browser. Never use it for a live installation.

A second loopback port serves GET /effects so the browser test can see what
the simulated Gmail received.
"""
import argparse
import base64
from email import policy as email_policy
from email.parser import BytesParser
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'backend'))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from steerarco.api import Application, Handler  # noqa: E402
from steerarco.connected_execution import ConnectedBroker  # noqa: E402
from steerarco.contracts import ContractError  # noqa: E402
from steerarco.database import Database  # noqa: E402
from steerarco.scope_rules import ScopeRules  # noqa: E402
from steerarco.services.adapters import adapter_for  # noqa: E402
from steerarco.services.connections import ServiceConnections  # noqa: E402
from steerarco.storage import FileStore  # noqa: E402
from tests.unit.test_service_adapters import MemoryProvider, response  # noqa: E402

OPERATOR_TOKEN = 'NONLIVE-FIXTURE-OPERATOR-TOKEN'
ACCOUNT = 'designated@example.test'
CLIENT_ID = 'fixture-client.apps.googleusercontent.com'


def database(admin):
    suffix = uuid4().hex[:10]
    name = 'dashboard_fixture_' + suffix
    options = conninfo_to_dict(admin)
    with psycopg.connect(admin, autocommit=True) as conn:
        assert int(conn.execute('show server_version_num').fetchone()[0]) // 10000 == 18
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    options['dbname'] = name
    owner = make_conninfo(**options)
    with psycopg.connect(owner, autocommit=True) as conn:
        for path in sorted((ROOT / 'db').glob('[0-9]*.sql')):
            conn.execute(path.read_text(), prepare=False)
        dsns = {'owner': owner}
        for group in ('api', 'writer', 'broker'):
            login, password = f'dashboard_{group}_{suffix}', uuid4().hex
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}').format(
                sql.Identifier(login), sql.Literal(password)))
            conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier('steerarco_' + group), sql.Identifier(login)))
            dsns[group] = make_conninfo(**{**options, 'user': login, 'password': password})
    return dsns


def seed(owner):
    tenant, human, service, client, contact = (str(uuid4()) for _ in range(5))
    with psycopg.connect(owner) as conn:
        conn.execute('INSERT INTO steerarco.tenants(tenant_id,policy_epoch) VALUES(%s,1)', (tenant,))
        conn.execute('INSERT INTO steerarco.policy_versions VALUES(%s,1,%s,%s,clock_timestamp())',
                     (tenant, Jsonb({'mode': 'injected-test', 'live_connectors': True}), 'b' * 64))
        for principal, kind, role in ((human, 'HUMAN', 'owner'), (service, 'SERVICE', 'service')):
            conn.execute('INSERT INTO steerarco.memberships VALUES(%s,%s,%s,%s,%s,1,NULL)',
                         (tenant, principal, kind, role, Jsonb({'client_ids': [client], 'send': True})))
        conn.execute('INSERT INTO steerarco.clients VALUES(%s,%s,%s,1)', (tenant, client, 'Designated internal test authority anchor'))
        conn.execute('INSERT INTO steerarco.contacts VALUES(%s,%s,%s,%s,1)', (tenant, client, contact, 'non-destination@invalid.test'))
        for dimension, cap in (('read_calls', 100), ('write_ops', 20), ('send_ops', 10), ('attempt_calls', 100), ('app_egress_bytes', 10485760)):
            conn.execute('INSERT INTO steerarco.tenant_quotas(tenant_id,dimension,approved) VALUES(%s,%s,%s)', (tenant, dimension, cap))
    return {'tenant_id': tenant, 'principal_id': human, 'kind': 'HUMAN', 'name': 'Fixture operator'}, \
           {'tenant_id': tenant, 'principal_id': service, 'kind': 'SERVICE'}


class Authentication:
    """Synthetic operator identity; real OIDC verification has separate tests."""
    issuer, audience, jwks_url = 'https://issuer.fixture.invalid', 'fixture', 'https://issuer.fixture.invalid/jwks'

    def __init__(self, human):
        self.human = human

    def authenticate(self, token):
        if token != OPERATOR_TOKEN:
            raise ContractError('UNAUTHENTICATED')
        return {**self.human, 'expires': time.time() + 3600, '_issuer': self.issuer, '_subject': 'fixture-operator'}

    def current(self, identity):
        if identity.get('principal_id') != self.human['principal_id']:
            raise ContractError('UNAUTHENTICATED')


class Gmail:
    """In-memory Gmail plus Google's token/tokeninfo endpoints."""
    def __init__(self):
        self.provider = MemoryProvider()
        self.renewals = 0

    def __call__(self, method, url, headers, body, timeout, max_bytes):
        if url == 'https://oauth2.googleapis.com/token':
            self.renewals += 1
            return response({'access_token': 'fixture-renewed-access', 'expires_in': 3599, 'token_type': 'Bearer'})
        if 'oauth2.googleapis.com/tokeninfo' in url:
            return response({'aud': CLIENT_ID, 'scope': 'https://www.googleapis.com/auth/gmail.readonly '
                                                         'https://www.googleapis.com/auth/gmail.compose'})
        return self.provider(method, url, {**headers, 'Authorization': 'Bearer secret-provider-token'}, body, timeout, max_bytes)

    def report(self):
        messages = []
        for identifier, stored in self.provider.messages.items():
            raw = stored['message']['raw'] if 'message' in stored else stored['raw']
            mail = BytesParser(policy=email_policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
            messages.append({'id': identifier, 'to': mail['To'], 'subject': mail['Subject']})
        return {'effects': [[method, path] for method, path, _ in self.provider.effects],
                'messages': messages, 'renewals': self.renewals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18778)
    args = parser.parse_args()
    admin = os.environ.get('STEERARCO_TEST_ADMIN_DSN')
    if not admin:
        raise SystemExit('STEERARCO_TEST_ADMIN_DSN must name a disposable local PostgreSQL 18 server.')
    os.environ['STEERARCO_MODE'] = 'live-tenant'
    dsns = database(admin)
    human, service = seed(dsns['owner'])
    store = FileStore(Path(tempfile.mkdtemp(prefix='dashboard-fixture-')), dsns['writer'])
    gmail = Gmail()
    adapter = adapter_for('gmail', transport=gmail)
    key = base64.b64encode(os.urandom(32)).decode()
    app = Application(Database(dsns['api']), store, None, 'fixture-challenge-secret', mode='live-tenant',
                      authentication=Authentication(human))
    app._services = ServiceConnections(app, adapter_factory=lambda _: adapter, credential_key=key)
    broker_app = SimpleNamespace(db=Database(dsns['broker']), mode='live-tenant')
    broker = ConnectedBroker(broker_app.db, store, ServiceConnections(broker_app, adapter_factory=lambda _: adapter, credential_key=key),
                             scope_rules=ScopeRules(broker_app))
    app.connected_dispatch = lambda tenant_id, operation: broker.dispatch(service, operation)

    class Inspect(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = json.dumps(gmail.report()).encode() if self.path == '/effects' else b'{}'
            self.send_response(200 if self.path == '/effects' else 404)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    inspector = ThreadingHTTPServer(('127.0.0.1', args.port + 1), Inspect)
    threading.Thread(target=inspector.serve_forever, daemon=True).start()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.app = app
    print('Dashboard fixture on http://127.0.0.1:' + str(args.port), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
