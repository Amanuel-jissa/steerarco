#!/usr/bin/env python3
"""Create development-only credentials; never reuse them in production."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parents[1]


def main():
    target = ROOT / ".local"
    target.mkdir(mode=0o700, exist_ok=True)
    target.chmod(0o700)
    config_file = target / "credentials.json"
    if config_file.exists():
        config = json.loads(config_file.read_text())
    else:
        config = {name: secrets.token_hex(32) for name in (
            "postgres", "api", "worker", "broker", "recovery", "writer", "janitor",
            "store_token", "broker_token", "challenge_secret", "operator_key")}
        config_file.write_text(json.dumps(config, sort_keys=True))
        config_file.chmod(0o600)
    def write(name, entries):
        file = target / name
        file.write_text("".join(f"{key}={value}\n" for key, value in entries.items()))
        file.chmod(0o600)
    write("postgres.env", {"POSTGRES_PASSWORD": config["postgres"], "POSTGRES_DB": "steerarco"})
    write("init.env", {"DATABASE_URL": f"postgresql://postgres:{config['postgres']}@postgres/steerarco",
                      "STEERARCO_MODE": "local-fixture",
                      "STEERARCO_INIT_CREDENTIALS_JSON": json.dumps(
                          {role: config[role] for role in ("api", "worker", "broker", "recovery", "writer", "janitor")},
                          separators=(",", ":"))})
    for role in ("api", "worker", "broker", "recovery", "writer", "janitor"):
        values = {"DATABASE_URL": f"postgresql://fixture_{role}:{config[role]}@postgres/steerarco",
                  "STEERARCO_MODE": "local-fixture"}
        if role in ("api", "broker", "recovery"):
            values.update(STEERARCO_STORE_URL="http://writer:8092", STEERARCO_STORE_TOKEN=config["store_token"])
        if role == "api":
            values.update(STEERARCO_CHALLENGE_SECRET=config["challenge_secret"],
                          STEERARCO_OPERATOR_KEY=config["operator_key"], STEERARCO_FIXTURE_DIR="/fixtures")
        if role == "worker":
            values.update(STEERARCO_BROKER_URL="http://broker:8093", STEERARCO_BROKER_TOKEN=config["broker_token"])
        if role == "broker":
            values.update(FAKE_PROVIDER_URL="http://fake-provider:8091", BROKER_TOKEN=config["broker_token"],
                          STEERARCO_BROKER_TOKEN=config["broker_token"])
        if role in ("writer", "janitor"):
            values.update(STEERARCO_STORE_ROOT="/data")
        if role == "writer":
            values["STEERARCO_STORE_TOKEN"] = config["store_token"]
        write(f"{role}.env", values)
    runtime = ROOT / ".runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    runtime.chmod(0o700)
    operator_file = runtime / "operator-bootstrap"
    operator_file.write_text(config["operator_key"] + "\n")
    operator_file.chmod(0o600)
    print("Local fixture credentials prepared. Operator bootstrap file: .runtime/operator-bootstrap")


if __name__ == "__main__":
    main()
