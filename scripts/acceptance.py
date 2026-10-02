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
    evidence = {"started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "seed": 17,
                "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "platform": platform.platform(), "python": sys.version, "steps": []}
    digests = {}
    for folder in ("backend", "client/src", "contracts", "db", "deploy", "scripts"):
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
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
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
    report = str(args.output / "pytest.xml")
    run("implementation", [sys.executable, "-m", "pytest", "tests", "-ra", "--junitxml", report], report)
    run("client-build", ["npm", "run", "build", "--prefix", "client"])
    if args.stack:
        run("process-isolation", [sys.executable, "scripts/acceptance-isolation.py"])
        run("browser-workflow", ["npm", "run", "test:browser", "--prefix", "client"])
    else:
        evidence["steps"].append({"name": "process-isolation-and-browser", "status": "NOT_RUN",
                                   "reason": "--stack was not requested; requires a running complete Compose stack"})
    evidence["status"] = "FAIL" if any(s["status"] == "FAIL" for s in evidence["steps"]) else (
        "NOT_RUN" if any(s["status"] == "NOT_RUN" for s in evidence["steps"]) else "PASS")
    evidence["ended_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    (args.output / "results.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print("Acceptance evidence: " + str(args.output / "results.json"))
    raise SystemExit(0 if evidence["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
