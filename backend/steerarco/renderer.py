"""One-shot deterministic fixture renderer, deployed with network_mode: none.

No identity, database credentials, or provider/store endpoint is configured.
The API consumes the output through its read-only fixture volume.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from .fixtures import fixture_id, invoice_pdf


def render(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": "steerarco.fixture-render/1", "renderer": "m1-fixed-fixture/1", "files": []}
    for name in ("a", "b"):
        tenant = fixture_id(name, "tenant")
        data = invoice_pdf(tenant)
        path = output / f"{tenant}.pdf"
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError("IMMUTABLE_FIXTURE_BYTES_CHANGED")
        else:
            path.write_bytes(data)
            path.chmod(0o444)
        manifest["files"].append({"tenant_id": tenant, "path": path.name,
                                  "sha256": hashlib.sha256(data).hexdigest(), "byte_length": str(len(data))})
    (output / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path("/fixtures"))
    args = parser.parse_args()
    print(json.dumps(render(args.output_dir), sort_keys=True))
