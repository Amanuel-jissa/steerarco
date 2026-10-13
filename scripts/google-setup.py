#!/usr/bin/env python3
"""Bind a fresh, unprovisioned local configuration to a verified Google operator.

Run from the checkout with PYTHONPATH=backend and the existing Python environment.
OAuth credentials come from hidden entry or protected environment, never arguments.
This command has no database access and cannot change an existing tenant binding.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import getpass
import hashlib
import json
import os
import re
import secrets
import ssl
import stat
import tempfile
import threading
import time
import warnings
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from steerarco.authentication import OIDCAuthentication
from steerarco.contracts import strict_loads, uint63
from steerarco.database import DIMENSIONS, fixture_ids
from steerarco import live_settings

ROOT = Path(__file__).resolve().parents[1]
ISSUER = 'https://accounts.google.com'
JWKS_URL = 'https://www.googleapis.com/oauth2/v3/certs'
AUTHORIZE_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
REDIRECT_URI = 'http://localhost:18025/callback'
PUBLIC_URL = 'http://localhost:18020'
PLACEHOLDER_ISSUER = 'https://oidc.example.invalid'
PLACEHOLDER_SUBJECT = 'REPLACE_WITH_VERIFIED_OIDC_SUBJECT'
CONNECTOR_CONFIRMATION = 'ENABLE DESIGNATED TEST CONNECTORS'
ENV_LINE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$')


class SetupError(ValueError):
    """Only fixed, non-secret messages may leave the setup boundary."""


def protected_read(path, *, secret=False):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & (0o077 if secret else 0o022)):
                raise SetupError('PROTECTED_CONFIGURATION_REQUIRED')
            raw = stream.read(1048577)
            if len(raw) > 1048576:
                raise SetupError('INVALID_CONFIGURATION')
            return raw, stat.S_IMODE(info.st_mode)
    except OSError as exc:
        raise SetupError('PROTECTED_CONFIGURATION_REQUIRED') from exc


@contextmanager
def configuration_lock(root):
    try:
        info = root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise SetupError('PROTECTED_CONFIGURATION_REQUIRED')
        fd = os.open(root / '.google-setup.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as stream:
            lock_info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.getuid()
                    or lock_info.st_mode & 0o077):
                raise SetupError('PROTECTED_CONFIGURATION_REQUIRED')
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise SetupError('SETUP_ALREADY_RUNNING') from exc
            yield
    except OSError as exc:
        raise SetupError('PROTECTED_CONFIGURATION_REQUIRED') from exc


def read_environment(raw):
    entries = {}
    for line in raw.decode('utf-8').splitlines():
        match = ENV_LINE.match(line)
        if not match:
            if line.strip() and not line.lstrip().startswith('#'):
                raise SetupError('INVALID_ENVIRONMENT_FILE')
            continue
        key, value = match.groups()
        if key in entries:
            raise SetupError('DUPLICATE_ENVIRONMENT_FIELD')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        entries[key] = value
    return entries


def first_run_configuration(root):
    operator_raw, operator_mode = protected_read(root / 'operator-config.json')
    api_raw, _ = protected_read(root / 'api.env', secret=True)
    try:
        config = strict_loads(operator_raw)
        expected = {'tenant_id', 'principal_id', 'issuer', 'subject', 'display_name',
                    'client_id', 'client_name', 'contact_id', 'service_principal_id',
                    'quotas', 'live_connectors'}
        if not isinstance(config, dict) or set(config) != expected:
            raise SetupError('INVALID_OPERATOR_CONFIGURATION')
        if (config['issuer'] != PLACEHOLDER_ISSUER
                or config['subject'] != PLACEHOLDER_SUBJECT):
            raise SetupError('EXISTING_OPERATOR_BINDING_REQUIRES_ADMINISTRATION')
        for key in ('tenant_id', 'principal_id', 'client_id', 'contact_id', 'service_principal_id'):
            if str(UUID(config[key])) != config[key]:
                raise SetupError('INVALID_OPERATOR_CONFIGURATION')
        if config['tenant_id'] in {fixture_ids(name)['tenant'] for name in ('a', 'b')}:
            raise SetupError('FIXTURE_LIVE_DENIED')
        if type(config['live_connectors']) is not bool or set(config['quotas']) != set(DIMENSIONS):
            raise SetupError('INVALID_OPERATOR_CONFIGURATION')
        for cap in config['quotas'].values():
            uint63(cap)
        for key in ('display_name', 'client_name'):
            if not isinstance(config[key], str) or not 1 <= len(config[key]) <= 128:
                raise SetupError('INVALID_OPERATOR_CONFIGURATION')
        env = read_environment(api_raw)
        if env.get('STEERARCO_MODE') != 'live-tenant':
            raise SetupError('LIVE_TENANT_CONFIGURATION_REQUIRED')
        placeholders = {'STEERARCO_OIDC_ISSUER': PLACEHOLDER_ISSUER,
                        'STEERARCO_OIDC_AUDIENCE': 'steerarco-test',
                        'STEERARCO_OIDC_JWKS_URL': PLACEHOLDER_ISSUER + '/.well-known/jwks.json'}
        for key, value in placeholders.items():
            if env.get(key) != value:
                raise SetupError('EXISTING_OIDC_CONFIGURATION_REQUIRES_ADMINISTRATION')
        if env.get('STEERARCO_PUBLIC_URL', PUBLIC_URL) != PUBLIC_URL:
            raise SetupError('LOCAL_RUNTIME_URL_REQUIRED')
        return config, env, operator_raw, api_raw, operator_mode
    except SetupError:
        raise
    except Exception as exc:
        raise SetupError('INVALID_OPERATOR_CONFIGURATION') from exc


def credentials(env, *, environment=None, prompt=None, hidden=None):
    environment = os.environ if environment is None else environment
    prompt, hidden = prompt or input, hidden or hidden_credential
    values = {}
    for key, ask in (('STEERARCO_GOOGLE_CLIENT_ID', lambda: prompt('Google OAuth Web client ID: ').strip()),
                     ('STEERARCO_GOOGLE_CLIENT_SECRET', lambda: hidden('Google OAuth client secret (hidden): ').strip())):
        existing = env.get(key)
        supplied = environment.get(key)
        if supplied and existing and supplied != existing:
            raise SetupError('EXISTING_GOOGLE_CREDENTIALS_RETAINED')
        values[key] = supplied or existing or ask()
    if not re.fullmatch(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com', values['STEERARCO_GOOGLE_CLIENT_ID']):
        raise SetupError('INVALID_GOOGLE_CLIENT_ID')
    # Google Web client secrets use this alphabet; rejecting other characters also
    # prevents shell/Compose interpolation and newline injection in protected env.
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,256}', values['STEERARCO_GOOGLE_CLIENT_SECRET']):
        raise SetupError('INVALID_GOOGLE_CLIENT_SECRET')
    return values['STEERARCO_GOOGLE_CLIENT_ID'], values['STEERARCO_GOOGLE_CLIENT_SECRET']


def hidden_credential(label):
    # getpass otherwise falls back to echoed stdin when no terminal is available.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            return getpass.getpass(label)
    except getpass.GetPassWarning as exc:
        raise SetupError('HIDDEN_SECRET_INPUT_REQUIRED') from exc


def authorization_url(client_id, state, verifier, nonce):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode().rstrip('=')
    return AUTHORIZE_URL + '?' + urlencode({'client_id': client_id, 'redirect_uri': REDIRECT_URI,
        'response_type': 'code', 'scope': 'openid', 'state': state, 'nonce': nonce,
        'code_challenge': challenge, 'code_challenge_method': 'S256', 'prompt': 'select_account',
        'include_granted_scopes': 'false'})


class CallbackServer(ThreadingHTTPServer):
    # A partial/slow request cannot hold up the main authorization deadline.
    daemon_threads = True

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(2)
        return connection, address


class LoopbackCallback:
    def __init__(self, state):
        self.state, self.code, self.error = state, None, False
        self.lock = threading.Lock()

    def handler(self):
        callback = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass  # Authorization codes and state must never enter HTTP logs.

            def do_GET(self):
                status, message = 400, 'Invalid callback. Return to the setup terminal.'
                try:
                    parsed = urlsplit(self.path)
                    if (len(self.path) > 8192 or parsed.path != '/callback' or parsed.scheme
                            or parsed.netloc or parsed.fragment or self.headers.get_all('Host') != ['localhost:18025']):
                        raise SetupError('INVALID_CALLBACK')
                    pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=10)
                    fields = dict(pairs)
                    if len(fields) != len(pairs) or not secrets.compare_digest(fields.get('state', ''), callback.state):
                        raise SetupError('INVALID_CALLBACK')
                    if fields.get('iss', ISSUER) != ISSUER:
                        raise SetupError('INVALID_CALLBACK')
                    with callback.lock:
                        if callback.code is not None or callback.error:
                            raise SetupError('INVALID_CALLBACK')
                        if 'error' in fields:
                            callback.error = True
                            status, message = 400, 'Google sign-in was declined. Return to the setup terminal.'
                        else:
                            code = fields.get('code', '')
                            if not 1 <= len(code) <= 4096 or not code.isascii() or any(c.isspace() or ord(c) < 32 for c in code):
                                raise SetupError('INVALID_CALLBACK')
                            callback.code = code
                            status, message = 200, 'Google sign-in received. Return to the setup terminal to finish verification.'
                except (ValueError, TypeError):
                    pass
                body = message.encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

        return Handler

    def receive(self, url, *, browser=webbrowser.open, timeout=240, clock=time.monotonic):
        try:
            with CallbackServer(('127.0.0.1', 18025), self.handler()) as server:
                server.timeout = 0.5
                deadline = clock() + timeout
                if not browser(url, new=1):
                    raise SetupError('LOCAL_BROWSER_REQUIRED')
                while self.code is None and not self.error and clock() < deadline:
                    server.handle_request()
        except OSError as exc:
            raise SetupError('LOCAL_CALLBACK_UNAVAILABLE') from exc
        if self.error:
            raise SetupError('GOOGLE_SIGN_IN_DECLINED')
        if self.code is None:
            raise SetupError('GOOGLE_SIGN_IN_TIMED_OUT')
        return self.code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        raise SetupError('GOOGLE_TOKEN_EXCHANGE_FAILED')


# Only these fixed codes may leave the provider boundary. Never include Google's
# description, raw response, exception text, code, secret or token in an error.
TOKEN_ERROR_CODES = {
    'invalid_client': 'GOOGLE_TOKEN_INVALID_CLIENT',
    'invalid_grant': 'GOOGLE_TOKEN_INVALID_GRANT',
    'redirect_uri_mismatch': 'GOOGLE_TOKEN_REDIRECT_MISMATCH',
    'unauthorized_client': 'GOOGLE_TOKEN_UNAUTHORIZED_CLIENT',
    'invalid_request': 'GOOGLE_TOKEN_INVALID_REQUEST',
    'access_denied': 'GOOGLE_TOKEN_ACCESS_DENIED',
    'temporarily_unavailable': 'GOOGLE_TOKEN_PROVIDER_UNAVAILABLE',
}


def token_error_code(status, raw):
    fallback = ('GOOGLE_TOKEN_RATE_LIMITED' if status == 429 else
                'GOOGLE_TOKEN_PROVIDER_UNAVAILABLE' if isinstance(status, int) and 500 <= status < 600 else
                'GOOGLE_TOKEN_EXCHANGE_FAILED')
    if not isinstance(raw, bytes) or len(raw) > 65536:
        return fallback
    try:
        result = strict_loads(raw, allow_numbers=True)
    except (Exception, KeyboardInterrupt):
        return fallback
    error = result.get('error') if isinstance(result, dict) else None
    return TOKEN_ERROR_CODES.get(error, fallback) if isinstance(error, str) else fallback


def exchange(code, verifier, client_id, client_secret, *, opener=None):
    body = urlencode({'code': code, 'code_verifier': verifier, 'client_id': client_id,
                      'client_secret': client_secret, 'redirect_uri': REDIRECT_URI,
                      'grant_type': 'authorization_code'}).encode('ascii')
    try:
        with (opener or build_opener(NoRedirect())).open(Request(TOKEN_URL, data=body,
                headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}), timeout=10) as response:
            status = response.status
            raw = response.read(65537)
    except HTTPError as exc:
        try:
            with exc:
                category = token_error_code(exc.code, exc.read(65537))
        except (Exception, KeyboardInterrupt):
            category = 'GOOGLE_TOKEN_EXCHANGE_FAILED'
        raise SetupError(category) from None
    except (URLError, OSError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        category = ('GOOGLE_TOKEN_TLS_CERTIFICATE_ERROR' if isinstance(reason, ssl.SSLCertVerificationError) else
                    'GOOGLE_TOKEN_TIMEOUT' if isinstance(reason, TimeoutError) else
                    'GOOGLE_TOKEN_NETWORK_ERROR')
        raise SetupError(category) from None
    except (Exception, KeyboardInterrupt):
        raise SetupError('GOOGLE_TOKEN_EXCHANGE_FAILED') from None
    if status != 200:
        raise SetupError(token_error_code(status, raw)) from None
    if not isinstance(raw, bytes) or len(raw) > 65536:
        raise SetupError('GOOGLE_TOKEN_EXCHANGE_FAILED') from None
    try:
        result = strict_loads(raw, allow_numbers=True)
    except (Exception, KeyboardInterrupt):
        raise SetupError('GOOGLE_TOKEN_EXCHANGE_FAILED') from None
    if isinstance(result, dict) and 'error' in result:
        raise SetupError(token_error_code(status, raw)) from None
    if not isinstance(result, dict) or not isinstance(result.get('id_token'), str) or not result['id_token']:
        raise SetupError('GOOGLE_TOKEN_EXCHANGE_FAILED') from None
    return result['id_token']


def verified_subject(token, client_id, nonce, *, authentication=None):
    authentication = authentication or OIDCAuthentication(None, ISSUER, client_id, JWKS_URL)
    try:
        verified = authentication.verify(token, nonce=nonce)
        subject = verified['subject']
        if verified['issuer'] != ISSUER or '@' in subject or any(c.isspace() for c in subject):
            raise SetupError('GOOGLE_IDENTITY_VERIFICATION_FAILED')
        return subject
    except Exception as exc:
        raise SetupError('GOOGLE_IDENTITY_VERIFICATION_FAILED') from exc


def updated_environment(raw, updates):
    lines, remaining = [], dict(updates)
    for line in raw.decode('utf-8').splitlines(keepends=True):
        match = ENV_LINE.match(line.rstrip('\r\n'))
        if match and match.group(1) in updates:
            key = match.group(1)
            lines.append(key + '=' + updates[key] + '\n')
            remaining.pop(key, None)
        else:
            lines.append(line)
    if remaining and lines and not lines[-1].endswith('\n'):
        lines.append('\n')
    lines.extend(key + '=' + value + '\n' for key, value in remaining.items())
    return ''.join(lines).encode('utf-8')


def write_configuration(root, config, operator_raw, api_raw, operator_mode, *, client_id, client_secret, subject, enable_connectors=False):
    result = {**config, 'issuer': ISSUER, 'subject': subject}
    if enable_connectors:
        result['live_connectors'] = True
    operator_new = (json.dumps(result, indent=2) + '\n').encode('utf-8')
    api_new = updated_environment(api_raw, {'STEERARCO_GOOGLE_CLIENT_ID': client_id,
        'STEERARCO_GOOGLE_CLIENT_SECRET': client_secret, 'STEERARCO_PUBLIC_URL': PUBLIC_URL,
        'STEERARCO_OIDC_ISSUER': ISSUER, 'STEERARCO_OIDC_AUDIENCE': client_id, 'STEERARCO_OIDC_JWKS_URL': JWKS_URL})
    files = [(root / 'api.env', api_raw, api_new, 0o600),
             (root / 'operator-config.json', operator_raw, operator_new, operator_mode)]
    staged, replaced = [], []
    try:
        for target, old, new, mode in files:
            fd, temporary = tempfile.mkstemp(prefix='.google-setup-', dir=root)
            staged.append(Path(temporary))
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(new)
                stream.flush()
                os.fsync(stream.fileno())
        for target, old, _new, _mode in files:
            if protected_read(target, secret=target.name == 'api.env')[0] != old:
                raise SetupError('CONFIGURATION_CHANGED_DURING_SETUP')
        for temporary, (target, old, new, mode) in zip(staged, files):
            if protected_read(target, secret=target.name == 'api.env')[0] != old:
                raise SetupError('CONFIGURATION_CHANGED_DURING_SETUP')
            os.replace(temporary, target)
            replaced.append((target, old, new, mode))
    except (Exception, KeyboardInterrupt) as exc:
        for target, old, new, mode in reversed(replaced):
            # Never restore a stale snapshot over a newer operator edit.
            try:
                if protected_read(target, secret=target.name == 'api.env')[0] == new:
                    fd, rollback = tempfile.mkstemp(prefix='.google-setup-', dir=root)
                    staged.append(Path(rollback))
                    with os.fdopen(fd, 'wb') as stream:
                        os.fchmod(stream.fileno(), mode)
                        stream.write(old)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(rollback, target)
            except Exception:
                pass
        raise SetupError('CONFIGURATION_WRITE_STOPPED_REVIEW_BEFORE_PROVISIONING') from exc
    finally:
        for temporary in staged:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config-dir', type=Path, default=None,
                        help='Existing protected, never-provisioned live configuration directory '
                             '(default: the installation remembered by scripts/live-compose.sh)')
    args = parser.parse_args(argv)
    try:
        try:
            settings = live_settings.resolve(ROOT)
        except live_settings.SettingsError as exc:
            print('Google setup stopped: ' + exc.code + '. ' + exc.message)
            return 1
        if args.config_dir is None:
            args.config_dir = Path(settings['STEERARCO_LIVE_CONFIG_DIR'])
        if settings['STEERARCO_LIVE_PORT'] != '18020':
            raise SetupError('LOCAL_RUNTIME_PORT_18020_REQUIRED')
        with configuration_lock(args.config_dir):
            config, env, operator_raw, api_raw, operator_mode = first_run_configuration(args.config_dir)
            print('First-run Google setup. Run this on the same computer as your browser.')
            print('If this configuration has already started/provisioned a tenant, use a new configuration directory and Compose project.')
            if input('This configuration has NEVER provisioned a tenant. Type FIRST RUN to continue: ').strip() != 'FIRST RUN':
                raise SetupError('FIRST_RUN_NOT_CONFIRMED')
            print('Existing tenant UUIDs, scope anchors, SERVICE identity, credentials and quota ceilings are retained.')
            print('Quota ceilings for review: ' + json.dumps(config['quotas'], sort_keys=True))
            enable = False
            if config['live_connectors']:
                print('Provider connectors are already enabled in this first-run configuration; designate test accounts/resources before use.')
            else:
                print('Provider connectors are disabled. Enabling them permits designated test connections; every task still requires independent approval.')
                enable = input('To explicitly enable designated TEST connectors, type ' + CONNECTOR_CONFIRMATION + ' (Enter leaves disabled): ').strip() == CONNECTOR_CONFIRMATION
            client_id, client_secret = credentials(env)
            state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
            print('Opening Google sign-in. Select the designated human operator account; no Google password is entered here.')
            code = LoopbackCallback(state).receive(authorization_url(client_id, state, verifier, nonce))
            token = exchange(code, verifier, client_id, client_secret)
            subject = verified_subject(token, client_id, nonce)
            write_configuration(args.config_dir, config, operator_raw, api_raw, operator_mode,
                                client_id=client_id, client_secret=client_secret, subject=subject, enable_connectors=enable)
        print('Verified Google operator binding saved before provisioning. No database authority, tasks or budgets were changed.')
        print('Next: scripts/live-compose.sh build api, then scripts/live-compose.sh up -d --wait --wait-timeout 120')
        return 0
    except (EOFError, KeyboardInterrupt):
        print('Google setup cancelled. Configuration was not saved.')
        return 1
    except SetupError as exc:
        print('Google setup stopped: ' + str(exc) + '. See docs/GOOGLE_QUICKSTART.md. No secret values are logged.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
