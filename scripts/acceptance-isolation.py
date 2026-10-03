#!/usr/bin/env python3
"""Executable Linux process/credential/network denial probes for the Compose stack."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = [str(ROOT / "scripts/dev-compose.sh")]
DOCKER = [str(ROOT / "scripts/dev-docker.sh")]


def call(args, **kwargs):
    return subprocess.check_output(args, cwd=ROOT, text=True, **kwargs).strip()


def probe(service, program):
    launcher = ["python", "-m", "steerarco.janitor_sandbox", "--probe", program] if service == "janitor" else ["python", "-c", program]
    result = call(COMPOSE + ["exec", "-T", service, *launcher])
    print(f"PASS {service}: {result}", flush=True)


def main():
    # Explicit addresses ensure these probes test packet isolation, not DNS absence.
    provider_id = call(COMPOSE + ["ps", "-q", "fake-provider"])
    provider_ip = call(DOCKER + ["inspect", "--format",
                        "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", provider_id])
    for service in ("api", "worker", "writer", "janitor", "gateway"):
        probe(service, "import socket; s=socket.socket(); s.settimeout(2); "
              f"result=s.connect_ex(({provider_ip!r},8091)); "
              "assert result != 0, 'unauthorized provider reachability'; print('provider packet path denied')")
    for service in ("worker", "broker", "writer", "janitor", "fake-provider", "gateway"):
        probe(service, "import os; assert not os.getenv('STEERARCO_OPERATOR_KEY'); "
              "assert not os.getenv('STEERARCO_OPERATOR_KEY_FILE'); print('operator credential absent')")
    for service in ("api", "worker", "broker", "fake-provider"):
        probe(service, "from pathlib import Path; assert not Path('/data').exists() or not any(Path('/data').iterdir()); "
              "print('controlled store absent')" if service != "fake-provider" else
              "from pathlib import Path; assert not list(Path('/data').glob('*/*')); print('controlled store absent; own provider log only')")
    probe("gateway", "import os; assert not os.getenv('DATABASE_URL'); assert not os.getenv('STEERARCO_STORE_TOKEN'); print('ingress has no database/store credentials')")
    name = "/data/.isolation-" + uuid4().hex
    probe("writer", "import os,errno; " + f"p={name!r}; " +
          # Mode 0600 ensures the janitor's write-open denial proves its filter,
          # rather than merely relying on filesystem mode 0400.
          "fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600); os.write(fd,b'probe'); os.close(fd)\n"
          "for label,action in [('delete',lambda:os.unlink(p)),('chmod',lambda:os.chmod(p,0o600)),('truncate',lambda:os.truncate(p,0))]:\n"
          " try: action()\n"
          " except PermissionError: pass\n"
          " else: raise AssertionError(label+' was permitted')\n"
          "print('writer delete/chmod/truncate denied')")
    probe("janitor", "import os; " + f"p={name!r}\n" +
          "for label,action in [('create',lambda:os.open(p+'new',os.O_WRONLY|os.O_CREAT,0o600)),('write',lambda:os.open(p,os.O_WRONLY)),('read-write',lambda:os.open(p,os.O_RDWR)),('read-truncate',lambda:os.open(p,os.O_RDONLY|os.O_TRUNC)),('read-create',lambda:os.open(p,os.O_RDONLY|os.O_CREAT)),('chmod',lambda:os.chmod(p,0o600))]:\n"
          " try: action()\n"
          " except PermissionError: pass\n"
          " else: raise AssertionError(label+' was permitted')\n"
          "with open(p,'rb') as source: assert source.read()==b'probe'\n"
          "os.unlink(p); print('janitor create/write/chmod denied on mode 0600; exact read/delete succeeds')")
    renderer = call(COMPOSE + ["run", "--rm", "--no-deps", "renderer", "python", "-c",
                               "import socket,os; s=socket.socket(); s.settimeout(1); "
                               f"assert s.connect_ex(({provider_ip!r},8091)) != 0; "
                               "assert not os.getenv('DATABASE_URL'); print('network-free renderer; no database credentials')"])
    print("PASS renderer: " + renderer)
    bootstrap = call(COMPOSE + ["run", "--rm", "--no-deps", "init-db", "python", "-c",
                                "import os,json; assert not os.getenv('STEERARCO_OPERATOR_KEY'); "
                                "keys=set(json.loads(os.environ['STEERARCO_INIT_CREDENTIALS_JSON'])); "
                                "assert keys=={'api','worker','broker','recovery','writer','janitor'}; "
                                "print('bootstrap receives SQL credentials only; no operator key')"])
    print("PASS init-db: " + bootstrap)
    for service in ("api", "writer", "janitor", "worker", "broker"):
        probe(service, "import os,psycopg; c=psycopg.connect(os.environ['DATABASE_URL']); "
              "r=c.execute('SELECT rolsuper,rolbypassrls,rolcreatedb,rolcreaterole FROM pg_roles WHERE rolname=current_user').fetchone(); "
              "assert r == (False,False,False,False),r; print('nonprivileged independent SQL identity')")
    print(json.dumps({"status": "PASS", "scope": "local Linux fixture stack boundaries; not production qualification"}))


if __name__ == "__main__":
    main()
