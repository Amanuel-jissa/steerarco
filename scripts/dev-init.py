#!/usr/bin/env python3
"""Apply append-only migration files and bootstrap isolated fixture login roles."""
from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]


def main():
    if os.environ.get("STEERARCO_MODE") != "local-fixture":
        raise SystemExit("Fixture initialization requires STEERARCO_MODE=local-fixture")
    credentials = json.loads(os.environ["STEERARCO_INIT_CREDENTIALS_JSON"])
    dsn = os.environ["DATABASE_URL"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        from steerarco.migrations import apply_migrations
        apply_migrations(conn, ROOT / 'db')
        for role in ("api", "worker", "broker", "recovery", "writer", "janitor"):
            login = f"fixture_{role}"
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (login,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS").format(sql.Identifier(login)))
            conn.execute(sql.SQL("ALTER ROLE {} INHERIT PASSWORD {}").format(sql.Identifier(login), sql.Literal(credentials[role])))
            conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(f"steerarco_{role}"), sql.Identifier(login)))
    from steerarco.database import seed_fixture
    seed_fixture(dsn)
    print("Two local fixture tenants initialized; no live provider enabled.")


if __name__ == "__main__":
    main()
