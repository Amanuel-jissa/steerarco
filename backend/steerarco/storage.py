"""Verified immutable AES-GCM storage. Only writer/janitor processes mount this store.

The digest of a BLOB is its decrypted bytes, not a synthetic fixture identifier.
All decrypting dependencies get immutable identities and participate in DB pins.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class StorageError(ValueError):
    pass


def _uuid(value):
    return str(UUID(str(value)))


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class FileStore:
    """Controlled writer implementation; do not construct in the API process."""

    def __init__(self, root, dsn=None):
        self.root = Path(root).absolute()
        self.dsn = dsn
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _path(self, tenant, generation):
        return self.root / _uuid(tenant) / _uuid(generation)

    def _write(self, tenant, generation, data):
        path = self._path(tenant, generation)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except BaseException:
            # Retain incomplete staging for investigation; never reuse generation.
            raise
        if path.read_bytes() != data:
            raise StorageError("WRITE_VERIFICATION_FAILED")

    def _register(self, tenant, records):
        if self.dsn is None:
            raise StorageError("WRITER_DATABASE_REQUIRED")
        with psycopg.connect(self.dsn) as conn:
            conn.execute("select set_config('steerarco.tenant_id',%s,true)", (_uuid(tenant),))
            conn.execute("select steerarco.register_resources(%s)", (Jsonb(records),))

    def register_bytes(self, tenant, data, media_type="application/octet-stream"):
        tenant = _uuid(tenant)
        if not isinstance(data, bytes) or len(data) > 16 * 1024 * 1024:
            raise StorageError("INVALID_BLOB_SIZE")
        if not isinstance(media_type, str) or len(media_type) > 128:
            raise StorageError("INVALID_MEDIA_TYPE")
        ids = {kind: str(uuid4()) for kind in ("BLOB", "KEY_VERSION", "VERSION_METADATA", "DECODER_PACKAGE")}
        gens = {kind: str(uuid4()) for kind in ids}
        key = AESGCM.generate_key(bit_length=256)
        nonce = secrets.token_bytes(12)
        aad = UUID(tenant).bytes + UUID(ids["BLOB"]).bytes
        encrypted = nonce + AESGCM(key).encrypt(nonce, data, aad)
        manifest = json.dumps({"format": "AES-256-GCM/1", "key_id": ids["KEY_VERSION"],
                               "media_type": media_type, "blob_id": ids["BLOB"]},
                              sort_keys=True, separators=(",", ":")).encode()
        decoder = b"steerarco AES-256-GCM/1: nonce[12] || ciphertext || tag[16]; AAD tenant UUID || blob UUID"
        physical = {"BLOB": encrypted, "KEY_VERSION": key, "VERSION_METADATA": manifest,
                    "DECODER_PACKAGE": decoder}
        records, written = [], []
        try:
            for kind, contents in physical.items():
                self._write(tenant, gens[kind], contents)
                written.append(gens[kind])
                logical = data if kind == "BLOB" else contents
                records.append({"resource_id": ids[kind], "kind": kind,
                                "storage_generation": gens[kind], "storage_locator": gens[kind],
                                "digest": _sha(logical), "byte_length": str(len(logical)),
                                "dependencies": [ids[k] for k in ids if k != "BLOB"] if kind == "BLOB" else []})
            # Read-decrypt check is mandatory before asserting verified_at in PostgreSQL.
            if AESGCM(self._path(tenant, gens["KEY_VERSION"]).read_bytes()).decrypt(
                    encrypted[:12], encrypted[12:], aad) != data:
                raise StorageError("DECRYPT_VERIFICATION_FAILED")
        except BaseException:
            # Nothing references these fresh, never-registered generations.
            self._discard(tenant, written)
            raise
        try:
            self._register(tenant, records)
        except BaseException:
            # Audit finding I07: a refused registration (e.g. STORAGE_QUOTA_EXCEEDED)
            # left four orphaned files that no janitor job could ever find, so disk
            # use kept growing while the quota reported full. Discard them only when
            # the database proves the blob was never registered.
            if self._unregistered(tenant, ids["BLOB"]):
                self._discard(tenant, written)
            raise
        return {"blob_id": ids["BLOB"], "storage_generation": gens["BLOB"], "sha256": _sha(data),
                "byte_length": str(len(data)), "media_type": media_type}

    def _discard(self, tenant, generations):
        for generation in generations:
            try:
                self._path(tenant, generation).unlink(missing_ok=True)
            except OSError:
                pass

    def _unregistered(self, tenant, blob_id):
        """True only when PostgreSQL proves no registration exists for the blob."""
        try:
            self._records(tenant, blob_id)
        except psycopg.errors.RaiseException as exc:
            return exc.diag.message_primary == "NOT_FOUND"
        except Exception:
            return False
        return False

    stage = register_bytes

    def _records(self, tenant, blob_id):
        if not self.dsn:
            raise StorageError("WRITER_DATABASE_REQUIRED")
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("select set_config('steerarco.tenant_id',%s,true)", (_uuid(tenant),))
            row = conn.execute("select steerarco.resource_bundle(%s) as bundle", (_uuid(blob_id),)).fetchone()
            return row["bundle"]

    def verify(self, tenant, blob_id):
        rows = self._records(tenant, blob_id)
        kinds = {row["kind"]: row for row in rows}
        if set(kinds) != {"BLOB", "KEY_VERSION", "VERSION_METADATA", "DECODER_PACKAGE"} or len(rows) != 4:
            raise StorageError("DEPENDENCY_CLOSURE_INVALID")
        physical = {}
        for row in rows:
            if row["state"] != "LIVE":
                raise StorageError("RESOURCE_DELETING")
            try:
                contents = self._path(tenant, row["storage_generation"]).read_bytes()
            except OSError as exc:
                raise StorageError("DEPENDENCY_UNAVAILABLE") from exc
            if row["kind"] != "BLOB" and (_sha(contents) != row["digest"] or len(contents) != int(row["byte_length"])):
                raise StorageError("DEPENDENCY_INTEGRITY_FAILED")
            physical[row["kind"]] = contents
        ciphertext = physical["BLOB"]
        try:
            plaintext = AESGCM(physical["KEY_VERSION"]).decrypt(
                ciphertext[:12], ciphertext[12:], UUID(_uuid(tenant)).bytes + UUID(_uuid(blob_id)).bytes)
        except Exception as exc:
            raise StorageError("BLOB_INTEGRITY_FAILED") from exc
        blob = kinds["BLOB"]
        if _sha(plaintext) != blob["digest"] or len(plaintext) != int(blob["byte_length"]):
            raise StorageError("BLOB_INTEGRITY_FAILED")
        manifest = json.loads(physical["VERSION_METADATA"])
        if manifest["blob_id"] != _uuid(blob_id) or manifest["key_id"] != kinds["KEY_VERSION"]["resource_id"]:
            raise StorageError("DEPENDENCY_BINDING_MISMATCH")
        # Durable verification receipt issued only by isolated writer role.
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("select set_config('steerarco.tenant_id',%s,true)", (_uuid(tenant),))
            receipt = conn.execute("select steerarco.verify_resources(%s) as receipt",
                                   ([UUID(row["resource_id"]) for row in rows],)).fetchone()["receipt"]
        return {"blob": {"blob_id": _uuid(blob_id), "storage_generation": blob["storage_generation"],
                         "sha256": blob["digest"], "byte_length": str(blob["byte_length"]),
                         "media_type": manifest["media_type"]},
                "dependencies": [row["resource_id"] for row in rows], "verification_id": str(receipt)}

    def read(self, tenant, blob_id):
        self.verify(tenant, blob_id)
        rows = {r["kind"]: r for r in self._records(tenant, blob_id)}
        encrypted = self._path(tenant, rows["BLOB"]["storage_generation"]).read_bytes()
        data = AESGCM(self._path(tenant, rows["KEY_VERSION"]["storage_generation"]).read_bytes()).decrypt(
            encrypted[:12], encrypted[12:], UUID(_uuid(tenant)).bytes + UUID(_uuid(blob_id)).bytes)
        if _sha(data) != rows["BLOB"]["digest"]:
            raise StorageError("BLOB_INTEGRITY_FAILED")
        return data


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise StorageError("STORE_REDIRECT_FORBIDDEN")


class HTTPStore:
    def __init__(self, url=None, token=None):
        self.url = (url or os.environ.get("STEERARCO_STORE_URL", "http://writer:8092")).rstrip("/")
        self.token = token or os.environ.get("STEERARCO_STORE_TOKEN", "")
        if not self.token:
            raise StorageError("STORE_TOKEN_REQUIRED")

    def _call(self, route, body):
        request = Request(self.url + route, json.dumps(body).encode(),
                          {"Content-Type": "application/json", "Authorization": "Bearer " + self.token}, method="POST")
        try:
            with build_opener(_NoRedirect).open(request, timeout=20) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                reason = json.load(exc).get("error", "STORE_UNAVAILABLE")
            except Exception:
                reason = "STORE_UNAVAILABLE"
            raise StorageError(reason) from exc

    def register_bytes(self, tenant, data, media_type="application/octet-stream"):
        return self._call("/stage", {"tenant_id": _uuid(tenant), "bytes": base64.b64encode(data).decode(), "media_type": media_type})

    stage = register_bytes

    def verify(self, tenant, blob_id):
        return self._call("/verify", {"tenant_id": _uuid(tenant), "blob_id": _uuid(blob_id)})

    def read(self, tenant, blob_id):
        return base64.b64decode(self._call("/read", {"tenant_id": _uuid(tenant), "blob_id": _uuid(blob_id)})["bytes"], validate=True)


def serve(root, dsn, token, host="0.0.0.0", port=8092):
    if not token:
        raise StorageError("STORE_TOKEN_REQUIRED")
    store = FileStore(root, dsn)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == "/health":
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"status":"ok"}')
            else:
                self.send_error(404)

        def do_POST(self):
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                self.send_error(403); return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 24 * 1024 * 1024:
                    raise StorageError("INVALID_REQUEST_SIZE")
                body = json.loads(self.rfile.read(size))
                if self.path in ("/stage", "/blobs"):
                    result = store.register_bytes(body["tenant_id"], base64.b64decode(body["bytes"], validate=True), body.get("media_type", "application/octet-stream"))
                elif self.path == "/verify":
                    result = store.verify(body["tenant_id"], body["blob_id"])
                elif self.path == "/read":
                    result = {"bytes": base64.b64encode(store.read(body["tenant_id"], body["blob_id"])).decode()}
                else:
                    self.send_error(404); return
                response = json.dumps(result).encode()
                self.send_response(200)
            except Exception as exc:
                response = json.dumps({"error": str(exc).splitlines()[0][:160]}).encode()
                self.send_response(400)
            self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(response)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


def collect_garbage(dsn, batch=200):
    """Schedule deletion of unreferenced, retention-expired resources (spec R25).

    Candidates come from a janitor-only listing. mark_for_delete and its trigger
    re-check retention, active pins and every retained reference under the
    resource lock, so a concurrent pin or reference simply skips the candidate.
    A BLOB goes first; its key/metadata/decoder become eligible once it is gone.
    """
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        candidates = conn.execute("select * from steerarco.garbage_collection_candidates(%s)", (batch,)).fetchall()
    marked = 0
    if not candidates:
        return marked
    with psycopg.connect(dsn, autocommit=True) as conn:
        for candidate in candidates:
            try:
                with conn.transaction():
                    conn.execute("select set_config('steerarco.tenant_id',%s,true)", (str(candidate["tenant_id"]),))
                    conn.execute("select steerarco.mark_for_delete(%s)", (candidate["resource_id"],))
                marked += 1
            except psycopg.Error:
                continue
    return marked


def run_janitor(root, dsn, once=False, *, collect=False, collect_interval=60.0):
    """Delete only durable, fenced jobs; failures leave DELETING and retry safely.

    With collect=True the janitor also schedules garbage collection every
    collect_interval seconds; completed deletions return their bytes to the
    tenant's storage allocation.
    """
    root = Path(root)
    last_collection = None
    while True:
        if collect and (last_collection is None or time.monotonic() - last_collection >= collect_interval):
            last_collection = time.monotonic()
            try:
                collect_garbage(dsn)
            except psycopg.Error:
                pass  # Database unavailable; deletion jobs below fail closed too.
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            jobs = conn.execute("select * from steerarco.pending_deletions()").fetchall()
        for job in jobs:
            # DB proof precedes physical deletion; generation never reenters LIVE.
            with psycopg.connect(dsn) as conn:
                conn.execute("select set_config('steerarco.tenant_id',%s,true)", (str(job["tenant_id"]),))
                valid = conn.execute("select steerarco.deletion_valid(%s,%s,%s)",
                                     (job["resource_id"], job["storage_generation"], job["fence"])).fetchone()[0]
            if not valid:
                continue
            path = root / _uuid(job["tenant_id"]) / _uuid(job["storage_generation"])
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue
            with psycopg.connect(dsn) as conn:
                conn.execute("select set_config('steerarco.tenant_id',%s,true)", (str(job["tenant_id"]),))
                conn.execute("select steerarco.complete_deletion(%s,%s,%s)",
                             (job["resource_id"], job["storage_generation"], job["fence"]))
        if once:
            return
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("serve", "janitor"))
    parser.add_argument("--root", default=os.environ.get("STEERARCO_STORE_ROOT", "/var/lib/steerarco/store"))
    parser.add_argument("--port", type=int, default=8092)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-collect", action="store_true",
                        help="Only execute already scheduled deletions; do not schedule garbage collection.")
    args = parser.parse_args()
    dsn = os.environ["DATABASE_URL"]
    if args.mode == "serve":
        serve(args.root, dsn, os.environ.get("STEERARCO_STORE_TOKEN", ""), port=args.port)
    else:
        run_janitor(args.root, dsn, args.once, collect=not args.no_collect)


if __name__ == "__main__":
    main()
