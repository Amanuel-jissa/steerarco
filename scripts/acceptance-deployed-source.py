#!/usr/bin/env python3
"""Fail if acceptance would test containers built from different source bytes."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = [str(ROOT / "scripts/dev-compose.sh")]
DOCKER = [str(ROOT / "scripts/dev-docker.sh")]
FOLDERS = ("backend", "contracts", "examples", "db", "scripts", "client/dist")


def main():
    deployed = json.loads(subprocess.check_output(COMPOSE + ["exec", "-T", "api", "python", "-c",
        "from pathlib import Path; import hashlib,json; "
        f"folders={FOLDERS!r}; "
        "print(json.dumps({str(p.relative_to('/app')):hashlib.sha256(p.read_bytes()).hexdigest() "
        "for folder in folders for p in (Path('/app')/folder).rglob('*') "
        "if p.is_file() and '__pycache__' not in p.parts},sort_keys=True))"], cwd=ROOT, text=True))
    local = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
             for folder in FOLDERS for path in (ROOT / folder).rglob("*")
             if path.is_file() and "__pycache__" not in path.parts}
    changed = sorted(key for key in deployed.keys() | local.keys() if deployed.get(key) != local.get(key))
    if changed:
        raise RuntimeError("STALE_DEPLOYMENT: rebuild before acceptance; differing paths: " + ", ".join(changed))
    services = ("api", "worker", "broker", "writer", "janitor", "fake-provider", "renderer", "gateway", "init-db")
    images = {}
    for service in services:
        container = subprocess.check_output(COMPOSE + ["ps", "--all", "-q", service], cwd=ROOT, text=True).strip()
        images[service] = subprocess.check_output(DOCKER + ["inspect",
                                                  "--format", "{{.Image}}", container], text=True).strip()
    if len(set(images.values())) != 1:
        raise RuntimeError("STALE_DEPLOYMENT: application processes use different image generations")
    print(json.dumps({"status": "PASS", "verified_files": len(local), "image": images["api"],
                      "source_digest": hashlib.sha256(json.dumps(local, sort_keys=True).encode()).hexdigest()}))


if __name__ == "__main__":
    main()
