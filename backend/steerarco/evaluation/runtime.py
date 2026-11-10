"""Installed reviewed implementations. Callers cannot provide executable code."""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from ..contracts import ContractError, semantic_digest
from . import verifier_v1

ROOT = Path(__file__).parent
VERIFIER_DIGEST = semantic_digest('verifier', {'version': '1',
    'source_sha256': hashlib.sha256((ROOT / 'verifier_v1.py').read_bytes()).hexdigest()})
LEGACY_VERIFIER_DIGEST = semantic_digest('adapter', {'implementation': 'steerarco.fintech_simulator/1',
    'primary_calls': '1', 'qualified_replay': False, 'profile': 'SIMULATOR'})


@dataclass(frozen=True)
class Runtime:
    version: str
    adapter_digest: str
    verifier_digest: str


def installed(version):
    if version not in ('1', '2'):
        raise ContractError('UNINSTALLED_ADAPTER')
    digest = semantic_digest('adapter', {'protocol_version': version, 'qualification': 'SIMULATOR',
        'sources': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                    for name in ('request_codec.py', 'money.py')},
        'verifier': VERIFIER_DIGEST})
    return Runtime(version, digest, VERIFIER_DIGEST)


DEFAULT_RUNTIME = installed('1')
# Explicit compatibility entry: the prior C1-C6 simulator verifier used the same
# exact stored-byte/provider-ID comparison and zero-fee observation semantics.
VERIFIERS = {VERIFIER_DIGEST: verifier_v1, LEGACY_VERIFIER_DIGEST: verifier_v1}


def pinned_verifier(digest):
    try:
        return VERIFIERS[digest]
    except KeyError as exc:
        raise ContractError('PINNED_VERIFIER_UNAVAILABLE') from exc


def runtime_for_request(request):
    for version in ('1', '2'):
        runtime = installed(version)
        if request['adapter_digest'] == runtime.adapter_digest and request['verifier_digest'] == runtime.verifier_digest:
            return runtime
    raise ContractError('ADAPTER_REPREPARATION_REQUIRED')
