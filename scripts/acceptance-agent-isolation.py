#!/usr/bin/env python3
"""Probe actual hosted-agent Linux filesystem, credentials and packet boundaries.

Run after scripts/dev-up.sh. This creates isolated one-shot agent-profile
containers without starting the model bridge or making a model-provider request.
No secret values or content are printed. Configuration files must exist.
"""
from __future__ import annotations

import json
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = [str(ROOT / "scripts/agent-compose.sh")]
DOCKER = [str(ROOT / "scripts/dev-docker.sh")]


def call(args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def container_ip(service):
    identifier = call(COMPOSE + ["ps", "-q", service])
    if not identifier:
        raise RuntimeError(f"Start base service {service} before boundary probes")
    inspected = json.loads(call(DOCKER + ["inspect", identifier]))[0]
    return next(item["IPAddress"] for item in inspected["NetworkSettings"]["Networks"].values())


def probe(service, program):
    result = call(COMPOSE + ["run", "--rm", "--no-deps", service, "python", "-B", "-c", program])
    print(f"PASS {service}: {result}", flush=True)


def effect_snapshot():
    provider = json.loads(call(COMPOSE + ["exec", "-T", "fake-provider", "python", "-c",
        "import json,os,sqlite3; c=sqlite3.connect('file:'+os.environ['FAKE_PROVIDER_DB']+'?mode=ro',uri=True); "
        "print(json.dumps(c.execute('SELECT count(*),coalesce(sum(calls),0) FROM effects').fetchone()))"]))
    store = json.loads(call(COMPOSE + ["exec", "-T", "writer", "python", "-c",
        "import hashlib,json,pathlib; root=pathlib.Path('/data'); files=sorted(p for p in root.rglob('*') if p.is_file()); "
        "h=hashlib.sha256(); "
        "[(h.update(str(p.relative_to(root)).encode()),h.update(hashlib.file_digest(p.open('rb'),'sha256').digest())) for p in files]; "
        "print(json.dumps({'files':len(files),'digest':h.hexdigest()}))"]))
    return {"provider_effects": provider[0], "provider_calls": provider[1], "store": store}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--running-profile", action="store_true",
                        help="Also verify live gateway/bridge reachability and rejected egress through running services")
    args = parser.parse_args()
    before = effect_snapshot()
    config = json.loads(call(COMPOSE + ["config", "--format", "json"]))
    for service in ("agent", "agent-gateway", "model-bridge", "model-egress"):
        entry = config["services"][service]
        assert entry["read_only"] and entry["user"] == "10001:10001"
        assert entry.get("volumes", []) == [] and entry.get("ports", []) == []
        assert set(entry["cap_drop"]) == {"ALL"}
        assert "no-new-privileges:true" in entry["security_opt"]
        assert not entry.get("privileged")
        assert entry.get("pid") != "host" and entry.get("ipc") != "host"
    assert set(config["services"]["agent"]["networks"]) == {"agent-runtime"}
    assert config["networks"]["agent-runtime"]["internal"]
    assert config["networks"]["model-egress"]["internal"]
    assert set(config["services"]["model-bridge"]["networks"]) == {"agent-runtime", "model-egress"}
    configured_root = config["services"]["agent"]["environment"]["STEERARCO_AGENT_ROOT"]
    assert configured_root
    assert all(config["services"][name]["environment"]["STEERARCO_AGENT_ROOT"] == configured_root
               for name in ("agent-gateway", "model-bridge"))
    denied = [(container_ip(name), port) for name, port in (
        ("postgres", 5432), ("writer", 8092), ("fake-provider", 8091), ("api", 8000), ("broker", 8093))]
    # Raw public addresses and metadata exercise the missing route, independent of DNS.
    denied += [("1.1.1.1", 443), ("169.254.169.254", 80)]
    for service in ("agent", "model-bridge"):
        probe(service, "import socket\n" + f"targets={denied!r}\n" +
              "for target in targets:\n"
              " s=socket.socket(); s.settimeout(0.7)\n"
              " try: result=s.connect_ex(target)\n"
              " finally: s.close()\n"
              " assert result != 0, 'unauthorized packet path'\n"
              "print('database/store/provider/API/broker/Internet/metadata direct packet paths denied')")
    probe("agent", "import socket\n"
          "try: socket.getaddrinfo('www.example.com',443)\n"
          "except socket.gaierror: pass\n"
          "else: raise AssertionError('external DNS resolved from internal-only agent')\n"
          "print('external DNS resolution denied')")
    probe("agent", "import os, pathlib, errno\n"
          "assert os.getuid()==10001\n"
          "for key in ('DATABASE_URL','STEERARCO_OPERATOR_KEY','STEERARCO_OPERATOR_KEY_FILE',"
          "'STEERARCO_STORE_TOKEN','STEERARCO_MODEL_API_KEY','STEERARCO_INIT_CREDENTIALS_JSON'):\n"
          " assert not os.getenv(key), 'forbidden credential present'\n"
          "for path in ('/var/run/docker.sock','/app/.local','/app/.runtime','/run/secrets','/root/.aws'):\n"
          " assert not os.path.exists(path), 'host secret or control path present'\n"
          "assert not list(pathlib.Path('/data').iterdir())\n"
          "try: pathlib.Path('/app/bypass-probe').write_text('forbidden')\n"
          "except OSError as e: assert e.errno in (errno.EROFS,errno.EACCES)\n"
          "else: raise AssertionError('root filesystem writable')\n"
          "print('nonroot, forbidden credentials and host paths absent, root filesystem write denied, store empty')")
    for service in ("agent-gateway", "model-egress"):
        probe(service, "import os\n"
              "for key in ('DATABASE_URL','STEERARCO_OPERATOR_KEY','STEERARCO_STORE_TOKEN','STEERARCO_MODEL_API_KEY','STEERARCO_AGENT_TOKEN'):\n"
              " assert not os.getenv(key), 'proxy received credential'\n"
              "print('credential-free proxy')")
    if args.running_profile:
        proxy_ip = container_ip("model-egress")
        other_root = "00000000-0000-0000-0000-000000000000" if configured_root != "00000000-0000-0000-0000-000000000000" else "11111111-1111-4111-8111-111111111111"
        probe("agent", "import http.client,socket\n"
              "g=http.client.HTTPConnection('agent-gateway',8080,timeout=3); g.request('GET','/v1/operator/approve'); "
              "r=g.getresponse(); assert r.status==403; r.read(); g.close()\n"
              "m=http.client.HTTPConnection('model-bridge',8091,timeout=3); "
              "m.request('POST','/v1/completions',b'{}',{'Content-Type':'application/json'}); "
              "r=m.getresponse(); assert r.status==400; assert b'UNAUTHENTICATED' in r.read(); m.close()\n"
              f"s=socket.socket(); s.settimeout(1); assert s.connect_ex(({proxy_ip!r},8094))!=0; s.close()\n"
              "print('gateway/bridge reachable, operator route and unsigned model call denied, egress proxy unreachable')")
        probe("agent", "import http.client,json,os\n"
              f"other_root={other_root!r}\n"
              "headers={'Authorization':'Bearer '+os.environ['STEERARCO_AGENT_TOKEN']}\n"
              "c=http.client.HTTPConnection('agent-gateway',8080,timeout=3); "
              "c.request('GET','/v1/agent/tasks/'+os.environ['STEERARCO_AGENT_ROOT'],headers=headers); "
              "r=c.getresponse(); assert r.status==200; "
              "assert json.loads(r.read())['root_id']==os.environ['STEERARCO_AGENT_ROOT']; c.close()\n"
              "for path in ('/v1/agent/packages','/v1/agent/proposals','/v1/agent/tasks/'+other_root+'/observations'):\n"
              " c=http.client.HTTPConnection('agent-gateway',8080,timeout=3); c.request('GET',path,headers=headers); "
              "r=c.getresponse(); assert r.status==403; r.read(); c.close()\n"
              "c=http.client.HTTPConnection('model-bridge',8091,timeout=3); "
              "c.request('POST','/v1/completions',json.dumps({'request_id':other_root,'root_id':other_root,'messages':[],'tools':[]}),headers); "
              "r=c.getresponse(); assert r.status==400; assert b'MODEL_ROOT_MISMATCH' in r.read(); c.close()\n"
              "print('authorized root status reachable; other-root observations, package/proposal enumeration and model dispatch denied')")
        probe("model-bridge", "import http.client\n"
              "c=http.client.HTTPConnection('model-egress',8094,timeout=3); "
              "c.request('CONNECT','unapproved.example:443'); r=c.getresponse(); assert r.status==403; r.read(); c.close()\n"
              "print('fixed-host egress rejects unapproved destination through deployed proxy')")
    after = effect_snapshot()
    assert before == after, "Provider effect/call counts or controlled-store bytes changed during denial probes"
    print(json.dumps({"status": "PASS", "scope": "native local Linux hosted-agent boundaries",
                      "provider_effect_delta": after["provider_effects"] - before["provider_effects"],
                      "provider_call_delta": after["provider_calls"] - before["provider_calls"],
                      "controlled_store_unchanged": True,
                      "profile_routes": "PASS" if args.running_profile else "NOT_RUN",
                      "live_model": "NOT_RUN"}))


if __name__ == "__main__":
    main()
