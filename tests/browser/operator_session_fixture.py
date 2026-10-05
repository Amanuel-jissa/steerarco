"""Loopback-only browser fixture. No real identity/provider/database or tool effects.

Runs the production HTTP handler and Google flow with explicitly synthetic
identity/token transports. OIDC crypto and durable permissions have separate
unit/integration coverage. This server must never be used for live startup.
"""
import argparse
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'backend'))
from steerarco.api import Application, Handler
from steerarco.contracts import ContractError
from steerarco.database import Database
from steerarco.google_oauth import GoogleConfig, GoogleOAuth
from tests.unit.test_google_oauth import Auth, CONFIG


class FixtureConfig(GoogleConfig):
    def authorization(self, state, verifier, nonce, scopes, *, offline=False):
        # Synthetic verified claims are bound to the browser nonce by Auth.verify.
        nonces[verifier] = nonce
        return super().authorization(state, verifier, nonce, scopes, offline=offline)


class FixtureApplication(Application):
    def read(self, identity, path):
        if path == '/tasks':
            return {'tasks': []}
        if path == '/agent/packages':
            return {'packages': []}
        return super().read(identity, path)

    def mutate(self, *args):
        raise ContractError('POLICY_DENIED')  # No fixture tool or approval effects.


def exchange(url, data):
    if data['code'] != 'NONLIVE-BROWSER-CODE':
        raise ContractError('GOOGLE_EXCHANGE_FAILED')
    auth.expected_nonce = nonces.pop(data['code_verifier'])
    return {'id_token': 'NONLIVE-ID-TOKEN', 'token_type': 'Bearer', 'expires_in': 3600}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18777)
    args = parser.parse_args()
    auth, nonces = Auth(), {}
    app = FixtureApplication(Database('unused-fixture'), None, None, 'NONLIVE-CHALLENGE',
                             mode='live-tenant', authentication=auth)
    app._google = GoogleOAuth(app, FixtureConfig(CONFIG.client_id, CONFIG.client_secret,
                                               'http://localhost:' + str(args.port)), transport=exchange)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.app = app
    server.serve_forever()
