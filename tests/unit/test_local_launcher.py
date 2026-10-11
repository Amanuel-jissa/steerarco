"""Exercise real shell launchers with controlled Mac/Linux Docker responses.

These host-routing tests are not a substitute for native ARM/Mac runtime checks.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def launcher(tmp_path):
    checkout = tmp_path / "checkout with spaces"
    checkout.mkdir()
    shutil.copytree(ROOT / "scripts", checkout / "scripts")
    shutil.copy(ROOT / "Dockerfile", checkout / "Dockerfile")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log = tmp_path / "docker.jsonl"
    docker = fake_bin / "docker"
    docker.write_text(f"#!{sys.executable}\n" + r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ['FAKE_DOCKER_LOG'], 'a') as out:
    out.write(json.dumps({'args':args, 'selectors':{k:os.environ.get(k) for k in
      ('DOCKER_HOST','DOCKER_CONTEXT','DOCKER_TLS','DOCKER_TLS_VERIFY','DOCKER_CERT_PATH','DOCKER_CONFIG')},
      'platform':os.environ.get('STEERARCO_PLATFORM'), 'ca':os.environ.get('STEERARCO_CA_BUNDLE')})+'\n')
if 'info' in args:
    if os.environ.get('FAKE_OFFLINE'): sys.exit(1)
    print(os.environ.get('FAKE_PLATFORM', 'linux/aarch64'))
''')
    docker.chmod(0o755)
    uname = fake_bin / "uname"
    uname.write_text('#!/bin/bash\nprintf "%s\\n" "$FAKE_HOST"\n')
    uname.chmod(0o755)
    # Startup must not depend on any host Python installation.
    python = fake_bin / "python3"
    python.write_text('#!/bin/bash\necho "Host Python must not run" >&2\nexit 99\n')
    python.chmod(0o755)
    ca = tmp_path / "local test CA.pem"
    ca.write_text("test fixture; never used for network access")
    env = {key: val for key, val in os.environ.items() if key not in (
        "STEERARCO_PLATFORM", "STEERARCO_CA_BUNDLE", "STEERARCO_SOURCE_COMMIT")}
    env.update(PATH=str(fake_bin) + os.pathsep + env["PATH"], FAKE_DOCKER_LOG=str(log),
               FAKE_HOST="Darwin", STEERARCO_CA_BUNDLE=str(ca),
               DOCKER_CONTEXT="desktop-linux", DOCKER_HOST="unix:///test/user.sock",
               DOCKER_TLS="1", DOCKER_TLS_VERIFY="1", DOCKER_CERT_PATH="/test/certs",
               DOCKER_CONFIG="/test/docker-config")

    def run(script, *args, **overrides):
        result = subprocess.run([str(checkout / "scripts" / script), *args], cwd=tmp_path,
                                env={**env, **overrides}, capture_output=True, text=True)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls
    return run, checkout


def test_mac_preserves_desktop_context_and_authentication(launcher):
    run, _ = launcher
    result, calls = run("dev-docker.sh", "inspect", "example")
    assert result.returncode == 0
    assert calls[0]["args"] == ["inspect", "example"]
    assert calls[0]["selectors"]["DOCKER_CONTEXT"] == "desktop-linux"
    assert calls[0]["selectors"]["DOCKER_HOST"] == "unix:///test/user.sock"
    assert calls[0]["selectors"]["DOCKER_CONFIG"] == "/test/docker-config"


def test_linux_keeps_the_original_local_socket_and_authentication(launcher):
    run, _ = launcher
    result, calls = run("dev-docker.sh", "inspect", "example", FAKE_HOST="Linux")
    assert result.returncode == 0
    assert calls[0]["args"] == ["--host=unix:///var/run/docker.sock", "inspect", "example"]
    assert calls[0]["selectors"]["DOCKER_CONFIG"] == "/test/docker-config"
    assert all(value is None for key, value in calls[0]["selectors"].items() if key != "DOCKER_CONFIG")


@pytest.mark.parametrize("server,expected", [("linux/aarch64", "linux/arm64"),
    ("linux/arm64", "linux/arm64"), ("linux/x86_64", "linux/amd64"), ("linux/amd64", "linux/amd64")])
def test_compose_uses_native_server_architecture_even_with_emulation_default(launcher, server, expected):
    run, _ = launcher
    result, calls = run("dev-compose.sh", "ps", FAKE_PLATFORM=server, DOCKER_DEFAULT_PLATFORM="linux/amd64")
    assert result.returncode == 0, result.stderr
    assert calls[-1]["args"] == ["compose", "ps"]
    assert calls[-1]["platform"] == expected
    assert calls[-1]["ca"].endswith("local test CA.pem")


@pytest.mark.parametrize("overrides", [dict(FAKE_PLATFORM="linux/riscv64"),
    dict(FAKE_PLATFORM="windows/amd64"), dict(FAKE_OFFLINE="1"),
    dict(STEERARCO_PLATFORM="linux/amd64")])
def test_unsupported_or_unavailable_engine_stops_before_credentials_or_build(launcher, overrides):
    run, checkout = launcher
    result, calls = run("dev-up.sh", **overrides)
    assert result.returncode != 0
    assert not (checkout / ".local").exists()
    assert not any("run" in call["args"] or "build" in call["args"] for call in calls)


def test_build_ca_is_staged_inside_project_for_noninteractive_bake(launcher):
    # Buildx Bake (0.37.2+) asks for an fs.read entitlement for build secrets
    # outside the working directory; CI cannot answer, so the bundle is copied in.
    run, checkout = launcher
    result, calls = run("dev-compose.sh", "build", "api", FAKE_HOST="Linux", FAKE_PLATFORM="linux/x86_64")
    assert result.returncode == 0, result.stderr
    staged = checkout / ".runtime" / "build-ca.pem"
    assert staged.read_text() == "test fixture; never used for network access"
    assert calls[-1]["args"][-3:] == ["compose", "build", "api"]
    compose = (ROOT / "compose.yaml").read_text()
    live = (ROOT / "compose.live.yaml").read_text()
    assert "file: ./.runtime/build-ca.pem" in compose and "file: ./.runtime/build-ca.pem" in live
    # Runtime trust (not a Bake input) still uses the operator's own bundle.
    assert "runtime_ca:\n    file: ${STEERARCO_CA_BUNDLE" in live


def test_missing_explicit_ca_fails_without_disabling_tls(launcher):
    run, _ = launcher
    result, calls = run("dev-compose.sh", "build", STEERARCO_CA_BUNDLE="/missing/ca.pem")
    assert result.returncode != 0
    assert "TLS verification is required" in result.stderr
    assert not any("build" in call["args"] for call in calls)


def test_mac_default_ca_path_is_selected_without_a_linux_fallback(launcher):
    run, _ = launcher
    result, calls = run("dev-compose.sh", "ps", STEERARCO_CA_BUNDLE="")
    if Path("/etc/ssl/cert.pem").is_file():
        assert result.returncode == 0, result.stderr
        assert calls[-1]["ca"] == "/etc/ssl/cert.pem"
    else:
        assert result.returncode != 0
        assert "Cannot read the build CA bundle: /etc/ssl/cert.pem" in result.stderr


def test_native_bootstrap_without_host_python(launcher):
    run, _ = launcher
    result, calls = run("dev-up.sh")
    assert result.returncode == 0, result.stderr
    bootstrap = next(call["args"] for call in calls if "run" in call["args"])
    assert bootstrap[bootstrap.index("--platform") + 1] == "linux/arm64"
    assert bootstrap[bootstrap.index("--network") + 1] == "none"
    assert "--read-only" in bootstrap and "no-new-privileges" in bootstrap
    assert bootstrap[-3:] == ["python", "-B", "/app/scripts/dev-config.py"]
    assert any("python:3.12.12-slim-bookworm@sha256:" in arg for arg in bootstrap)
    assert sum(arg.startswith("type=bind,") for arg in bootstrap) == 3
    assert any(arg.endswith("/app/scripts/dev-config.py,readonly") for arg in bootstrap)
    assert calls[-1]["args"] == ["compose", "up", "-d", "--wait", "--wait-timeout", "120"]
    assert "http://127.0.0.1:8000" in result.stdout
