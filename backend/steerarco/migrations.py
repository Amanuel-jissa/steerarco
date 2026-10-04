"""One append-only migration runner for fixture and operator-provisioned installs."""
import hashlib
import re


def apply_migrations(conn, directory):
    conn.execute('SELECT pg_advisory_lock(709438281)')
    try:
        if int(conn.execute('SHOW server_version_num').fetchone()[0]) // 10000 != 18:
            raise RuntimeError('PostgreSQL 18 is required')
        conn.execute('CREATE TABLE IF NOT EXISTS public.steerarco_migrations (name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())')
        for path in sorted(directory.glob('[0-9]*.sql')):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            row = conn.execute('SELECT sha256 FROM public.steerarco_migrations WHERE name=%s', (path.name,)).fetchone()
            if row:
                if row[0] != digest:
                    raise RuntimeError('Applied migration changed: '+path.name)
                continue
            source, starts = re.subn(r'(?m)^BEGIN;\s*', '', path.read_text(), count=1)
            source, ends = re.subn(r'(?m)^COMMIT;(?=(?:\s|--[^\n]*)*\Z)', '', source, count=1)
            if starts != 1 or ends != 1:
                raise RuntimeError('Migration must have one outer BEGIN/COMMIT: '+path.name)
            with conn.transaction():
                conn.execute(source, prepare=False)
                conn.execute('INSERT INTO public.steerarco_migrations(name,sha256) VALUES (%s,%s)', (path.name, digest))
            print('Applied '+path.name+' '+digest)
    finally:
        conn.execute('SELECT pg_advisory_unlock(709438281)')
