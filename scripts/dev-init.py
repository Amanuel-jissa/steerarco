#!/usr/bin/env python3
"""Apply append-only migration files and bootstrap isolated fixture login roles."""
from __future__ import annotations

import hashlib
import json
import os
import re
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
        conn.execute("SELECT pg_advisory_lock(709438281)")
        version = int(conn.execute("SHOW server_version_num").fetchone()[0])
        if version // 10000 != 18:
            raise RuntimeError("PostgreSQL 18 is required")
        conn.execute("CREATE TABLE IF NOT EXISTS public.steerarco_migrations (name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        for path in sorted((ROOT / "db").glob("[0-9]*.sql")):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            row = conn.execute("SELECT sha256 FROM public.steerarco_migrations WHERE name=%s", (path.name,)).fetchone()
            if row:
                if row[0] != digest:
                    raise RuntimeError(f"Applied migration changed: {path.name}")
                continue
            source = path.read_text()
            source, starts = re.subn(r"(?m)^BEGIN;\s*", "", source, count=1)
            source, ends = re.subn(r"(?m)^COMMIT;(?=(?:\s|--[^\n]*)*\Z)", "", source, count=1)
            if starts != 1 or ends != 1:
                raise RuntimeError(f"Migration must have one outer BEGIN/COMMIT: {path.name}")
            # The schema change and its checksum receipt commit together. A killed
            # initializer cannot leave an applied-but-unrecorded migration.
            with conn.transaction():
                conn.execute(source, prepare=False)
                conn.execute("INSERT INTO public.steerarco_migrations(name,sha256) VALUES (%s,%s)", (path.name, digest))
            print(f"Applied {path.name} {digest}")
        for role in ("api", "worker", "broker", "recovery", "writer", "janitor"):
            login = f"fixture_{role}"
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (login,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS").format(sql.Identifier(login)))
            conn.execute(sql.SQL("ALTER ROLE {} INHERIT PASSWORD {}").format(sql.Identifier(login), sql.Literal(credentials[role])))
            conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(f"steerarco_{role}"), sql.Identifier(login)))
        conn.execute("SELECT pg_advisory_unlock(709438281)")
    from steerarco.database import seed_fixture
    seed_fixture(dsn)
    print("Two local fixture tenants initialized; no live provider enabled.")


if __name__ == "__main__":
    main()
