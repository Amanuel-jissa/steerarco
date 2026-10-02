#!/usr/bin/env python3
"""Capture commands and raw evidence; absent infrastructure/skips never become PASS."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", action="store_true", help="require live Compose boundary and browser checks")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/evidence/phase1-run")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), STEERARCO_TEST_SEED="17")
    env["STEERARCO_RECOVERY_EVIDENCE_DIR"] = str(args.output / "recovery")
    env["STEERARCO_EVIDENCE_DIR"] = str(args.output / "ledger")
    env["TRACE_DIR"] = str(args.output / "runtime")
    evidence = {"started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "seed": 17,
                "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "platform": platform.platform(), "python": sys.version, "steps": []}
    evidence["node"] = subprocess.check_output(["node", "--version"], text=True).strip() if shutil.which("node") else "NOT_RUN: Node unavailable"
    browser = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium")
    if browser and Path(browser).is_file():
        evidence["chromium"] = subprocess.check_output([browser, "--version"], text=True).strip()
    else:
        browser = None
        evidence["chromium"] = "NOT_RUN: Chromium unavailable"
    if env.get("STEERARCO_TEST_ADMIN_DSN"):
        try:
            import psycopg
            with psycopg.connect(env["STEERARCO_TEST_ADMIN_DSN"], connect_timeout=5) as connection:
                evidence["postgresql"] = connection.execute("SELECT version()").fetchone()[0]
        except Exception as error:
            evidence["postgresql"] = "NOT_RUN: " + type(error).__name__
    digests = {}
    for folder in ("backend", "client/src", "contracts", "db", "deploy", "scripts", "tests/unit", "tests/integration", "tests/browser"):
        for file in sorted((ROOT / folder).rglob("*")):
            if file.is_file() and "__pycache__" not in file.parts:
                digests[str(file.relative_to(ROOT))] = hashlib.sha256(file.read_bytes()).hexdigest()
    for name in ("compose.yaml", "Dockerfile", "requirements.lock", "requirements-test.lock", "client/package-lock.json"):
        digests[name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    evidence["file_sha256"] = digests
    evidence["source_configuration_digest"] = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    def run(label, command, junit=None):
        logfile = args.output / f"{label}.log"
        with logfile.open("w") as out:
            try:
                result = subprocess.run(command, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
            except FileNotFoundError:
                out.write("NOT_RUN: executable unavailable: " + command[0] + "\n")
                evidence["steps"].append({"name": label, "command": command, "status": "NOT_RUN", "trace": logfile.name})
                print(f"NOT_RUN {label}: {logfile}", flush=True)
                return
        status = "PASS" if result.returncode == 0 else "FAIL"
        skipped = 0
        if junit and Path(junit).exists():
            skipped = sum(int(item.attrib.get("skipped", "0")) for item in ET.parse(junit).getroot().iter("testsuite"))
            if skipped and status == "PASS": status = "NOT_RUN"
        evidence["steps"].append({"name": label, "command": command, "status": status,
                                   "exit_code": result.returncode, "skipped": skipped, "trace": logfile.name})
        print(f"{status} {label}: {logfile}", flush=True)
    run("reference-python", [sys.executable, "-m", "unittest", "discover", "-s", "reference", "-p", "test_*.py", "-v"])
    run("reference-node", ["node", "reference/hash_vectors.mjs"])
    run("contract-generation", [sys.executable, "scripts/generate_contracts.py", "--check"])
    run("client-conformance", ["node", "scripts/check_client_contracts.mjs"])
    report = str(args.output / "unit.xml")
    run("implementation-unit", [sys.executable, "-m", "pytest", "tests/unit", "-ra", "--tb=short", "--junitxml", report], report)
    if env.get("STEERARCO_TEST_ADMIN_DSN") and not evidence.get("postgresql", "NOT_RUN").startswith("NOT_RUN"):
        report = str(args.output / "integration.xml")
        run("implementation-integration", [sys.executable, "-m", "pytest", "tests/integration", "-ra", "--tb=short", "--junitxml", report], report)
    else:
        evidence["steps"].append({"name": "implementation-integration", "status": "NOT_RUN",
                                   "reason": "STEERARCO_TEST_ADMIN_DSN must identify a disposable PostgreSQL 18 instance"})
    run("client-build", ["npm", "run", "build", "--prefix", "client"])
    stack_ready = False
    if args.stack:
        result = subprocess.run([str(ROOT / "scripts/dev-compose.sh"), "ps", "-q", "api"],
                                cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stack_ready = result.returncode == 0 and bool(result.stdout.strip())
    if args.stack and stack_ready:
        run("deployed-source", [sys.executable, "scripts/acceptance-deployed-source.py"])
        run("process-isolation", [sys.executable, "scripts/acceptance-isolation.py"])
        if browser:
            run("browser-workflow", ["npm", "run", "test:browser", "--prefix", "client"])
        else:
            evidence["steps"].append({"name": "browser-workflow", "status": "NOT_RUN", "reason": "Chromium executable unavailable"})
        browser_report = ROOT / "reports/browser-results.json"
        if browser_report.exists():
            browser_result = json.loads(browser_report.read_text())
            if browser_result.get("stats", {}).get("skipped", 0):
                evidence["steps"][-1]["status"] = "NOT_RUN"
                evidence["steps"][-1]["reason"] = "Browser assertions were skipped"
    else:
        evidence["steps"].append({"name": "process-isolation-and-browser", "status": "NOT_RUN",
                                   "reason": "A running complete Compose stack and --stack are required"})
    evidence["status"] = "FAIL" if any(s["status"] == "FAIL" for s in evidence["steps"]) else (
        "NOT_RUN" if any(s["status"] == "NOT_RUN" for s in evidence["steps"]) else "PASS")
    evidence["ended_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    (args.output / "results.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print("Acceptance evidence: " + str(args.output / "results.json"))
    raise SystemExit(0 if evidence["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
