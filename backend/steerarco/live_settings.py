"""Remembered settings for a self-hosted live installation.

A live installation is identified by three values: the Docker Compose project
name, the protected settings folder and the loopback port. Operators used to
re-export them in every terminal; a pasted line that merged with the next one
silently produced a second, mismatched installation (for example a project
named ``...testexport``). ``init-config`` and ``remember`` now record the values
once in ``.local/live-install.env``; later commands read that file.

Resolution order: explicit environment values, then the remembered file, then
defaults. An explicit value that differs from the remembered one is refused,
because that is exactly the mistake that creates a second installation.

``scripts/live-compose.sh`` implements the same rules in Bash (startup must not
depend on host Python); ``tests/unit/test_live_settings.py`` keeps both in step.
The file holds no secrets and is parsed as data, never sourced.
"""
from __future__ import annotations

import os
from pathlib import Path
import re

FILE = Path('.local') / 'live-install.env'
KEYS = ('STEERARCO_LIVE_PROJECT', 'STEERARCO_LIVE_CONFIG_DIR', 'STEERARCO_LIVE_PORT')
DEFAULTS = {'STEERARCO_LIVE_PROJECT': 'steerarco-live-test',
            'STEERARCO_LIVE_CONFIG_DIR': '.local/live',
            'STEERARCO_LIVE_PORT': '18020'}
REQUIRED_FILES = ('postgres.env', 'init.env', 'api.env', 'broker.env', 'writer.env',
                  'janitor.env', 'operator-config.json')
PROJECT = re.compile(r'steerarco-live[a-z0-9_-]*')


class SettingsError(ValueError):
    def __init__(self, code, message):
        super().__init__(code)
        self.code, self.message = code, message


def _normalize(key, value, root):
    if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise SettingsError('INVALID_LIVE_SETTING', key + ' is empty or contains control characters.')
    if key == 'STEERARCO_LIVE_PROJECT':
        if not PROJECT.fullmatch(value):
            raise SettingsError('INVALID_LIVE_PROJECT',
                'STEERARCO_LIVE_PROJECT must begin with steerarco-live and contain lowercase letters, digits, underscore or hyphen.')
        return value
    if key == 'STEERARCO_LIVE_PORT':
        if not re.fullmatch(r'[0-9]{4,5}', value) or not 1024 <= int(value) <= 65535:
            raise SettingsError('INVALID_LIVE_PORT',
                'STEERARCO_LIVE_PORT must be a number from 1024 to 65535 (got ' + repr(value) + ').')
        return value
    path = Path(value)
    return str(path if path.is_absolute() else Path(root) / path)


def looks_merged(value):
    """True for values like 'name-testexport': two pasted lines ran together."""
    return isinstance(value, str) and value.lower().endswith('export') and value.lower() != 'export'


def read_remembered(root):
    """Parse the remembered file as data. Returns None when absent."""
    path = Path(root) / FILE
    if not path.exists():
        return None
    values = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or key not in KEYS or key in values:
            raise SettingsError('INVALID_REMEMBERED_SETTINGS',
                str(FILE) + ' line ' + str(number) + ' is not a recognised setting.')
        values[key] = _normalize(key, value, root)
    if set(values) != set(KEYS):
        raise SettingsError('INVALID_REMEMBERED_SETTINGS', str(FILE) + ' is incomplete.')
    return values


def resolve(root, environ=None):
    """Return {key: value} plus 'source' for each key (environment/remembered/default)."""
    environ = os.environ if environ is None else environ
    remembered = read_remembered(root)
    result, source = {}, {}
    for key in KEYS:
        explicit = environ.get(key)
        if explicit:
            value = _normalize(key, explicit, root)
            if remembered is not None and value != remembered[key]:
                raise SettingsError('LIVE_SETTINGS_CONFLICT',
                    key + '=' + value + ' differs from the remembered installation (' + remembered[key] + '). '
                    'Open a new Terminal window, or run: unset ' + ' '.join(KEYS) + '. '
                    'To switch this checkout to another installation on purpose, run scripts/live-compose.sh remember.')
            result[key], source[key] = value, 'environment'
        elif remembered is not None:
            result[key], source[key] = remembered[key], 'remembered'
        else:
            result[key], source[key] = _normalize(key, DEFAULTS[key], root), 'default'
    result['source'] = source
    return result


def remember(root, values):
    """Record settings for an existing, initialised settings folder.

    The folder must already hold every protected file, so an odd-looking name
    (for example one ending in "export") is adopted deliberately; creating a
    new installation under such a name is refused by init-config instead.
    """
    normalized = {key: _normalize(key, values[key], root) for key in KEYS}
    missing = [name for name in REQUIRED_FILES if not (Path(normalized['STEERARCO_LIVE_CONFIG_DIR']) / name).is_file()]
    if missing:
        raise SettingsError('LIVE_CONFIG_MISSING', 'The settings folder lacks ' + ', '.join(missing) + '.')
    path = Path(root) / FILE
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    body = '# Remembered live installation (no secrets). Written by scripts/live-compose.sh.\n'
    body += ''.join(key + '=' + normalized[key] + '\n' for key in KEYS)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(body)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return normalized
