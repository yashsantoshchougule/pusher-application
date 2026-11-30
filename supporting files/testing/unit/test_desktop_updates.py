"""Update trust, loopback consent and runtime drain regressions."""

import asyncio
import base64
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
import httpx
import pytest

from backend.api.desktop_update_router import router
from backend.core.desktop_updates import ReleaseConfig, Update, https_url, version_order, write_current
from desktop import build_release, runtime
from desktop.runtime import UpdateGate


def test_version_order_and_signed_feed():
    assert version_order("0.1.0-beta.10") > version_order("0.1.0-beta.2")
    assert version_order("0.1.0") > version_order("0.1.0-beta.999")
    with pytest.raises(ValueError):
        version_order("0.1.0-beta.02")
    key = Ed25519PrivateKey.generate()
    encode = lambda value: base64.b64encode(value).decode()
    config = ReleaseConfig("0.1.0-beta.1", "https://example.test/latest.json",
                           encode(key.public_key().public_bytes_raw()), "", "")
    data = {"version": "0.1.0-beta.2", "url": "https://example.test/update.zip", "sha256": "0" * 64, "size": 16}
    payload = json.dumps(data).encode()
    envelope = {"manifest": encode(payload), "signature": encode(key.sign(payload))}
    assert Update.verified(json.dumps(envelope).encode(), config).version == data["version"]
    envelope["manifest"] = encode(payload.replace(b"beta.2", b"beta.3"))
    with pytest.raises(InvalidSignature):
        Update.verified(json.dumps(envelope).encode(), config)


@pytest.mark.parametrize("url", ["http://example.test", "file:///installer.exe", "https://user@example.test", "https://example.test/#fragment"])
def test_update_addresses_must_be_https_without_credentials(url):
    with pytest.raises(ValueError, match="HTTPS"):
        https_url(url)


def test_release_signing_requires_a_trusted_result(tmp_path, monkeypatch):
    unsigned = tmp_path / "runtime" / "example.pyd"
    signed = tmp_path / "runtime" / "signed.dll"
    calls = []
    monkeypatch.setattr(build_release, "untrusted_binaries", lambda files, _work: [
        file for file in files if file == unsigned
    ])
    monkeypatch.setattr(build_release.subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)))
    with pytest.raises(RuntimeError, match="trusted Windows signature"):
        build_release.sign_binaries([unsigned, signed], ["example-signer"], tmp_path)
    assert calls == [(["example-signer", str(unsigned)], {"check": True})]


@pytest.mark.asyncio
async def test_consent_and_writes_are_drained_before_activation(tmp_path):
    app = FastAPI()
    app.include_router(router)
    gate_entered = asyncio.Event()
    release_write = asyncio.Event()
    updater = SimpleNamespace(phase="available", snapshot=lambda: {"phase": updater.phase})

    def begin(version):
        if version != "0.1.0-beta.2":
            return False
        updater.phase = "downloading"
        return True

    updater.begin = begin
    app.state.desktop_updater = updater

    @app.post("/api/load/start")
    async def start():
        gate_entered.set()
        await release_write.wait()
        return {"started": True}

    @app.post("/api/load/stop")
    async def stop():
        return {"stopped": True}

    release = Path("0.1.0-beta.1")
    write_current(tmp_path, release.name)
    gate = UpdateGate(app, updater, tmp_path, release)
    address = "http://127.0.0.1:3000"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url=address) as client:
        route = "/api/desktop/update"
        body = {"version": "0.1.0-beta.2"}
        assert (await client.post(route, json=body)).status_code == 403
        assert (await client.post(route, json=body, headers={"Origin": "https://other.test"})).status_code == 403
        assert (await client.post(route, json={"version": "old"}, headers={"Origin": address})).status_code == 409
        assert (await client.post(route, json=body, headers={"Origin": address})).status_code == 202
        active = asyncio.create_task(client.post("/api/load/start"))
        await asyncio.wait_for(gate_entered.wait(), timeout=2)
        try:
            updater.phase = "waiting"
            assert gate.writes == 1
            assert not gate.ready_to_restart(active_runs=False, dry_runs=False)
            assert (await client.post("/api/load/start")).status_code == 503
            assert (await client.post("/api/load/stop")).status_code == 200
        finally:
            release_write.set()
            assert (await active).status_code == 200
        assert gate.writes == 0
        assert not gate.ready_to_restart(active_runs=True, dry_runs=False)
        assert not gate.ready_to_restart(active_runs=False, dry_runs=True)
        assert gate.ready_to_restart(active_runs=False, dry_runs=False)
        updater.phase = "current"
        write_current(tmp_path, "0.1.0-beta.2")
        assert (await client.post("/api/load/start")).status_code == 503


@pytest.mark.parametrize("starts", [True, False])
def test_supervisor_activates_ready_version_or_restores_previous_database(tmp_path, monkeypatch, starts):
    install = tmp_path / "install"
    data = tmp_path / "data"
    data.mkdir()
    db_path = data / "local_runtime.db"
    monkeypatch.delenv("PUSHER_DB_PATH", raising=False)
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE reports (title TEXT NOT NULL);")
        db.execute("INSERT INTO reports VALUES ('saved report');")

    first, second = "0.1.0-beta.1", "0.1.0-beta.2"
    previous = install / "versions" / first
    candidate = install / "versions" / second
    previous.mkdir(parents=True)
    key = Ed25519PrivateKey.generate()
    encode = lambda value: base64.b64encode(value).decode()

    def configuration(directory, version):
        directory.mkdir(parents=True, exist_ok=True)
        config = ReleaseConfig(version, "https://example.test/latest.json",
                               encode(key.public_key().public_bytes_raw()), "", "")
        (directory / "release.json").write_text(json.dumps(asdict(config)), encoding="utf-8")

    configuration(previous, first)
    write_current(install, first)
    pending = install / "pending"
    pending.mkdir()
    installer = pending / ("1" * 32 + ".exe")
    executable = b"fixture installer"
    installer.write_bytes(executable)
    update = Update(second, "https://example.test/setup.exe", hashlib.sha256(executable).hexdigest(), len(executable))
    body = json.dumps(asdict(update)).encode()
    descriptor = json.dumps({"manifest": encode(body), "signature": encode(key.sign(body))})
    launched = []

    def launch(command, *, cwd, **_options):
        launched.append(cwd)
        handoff = Path(command[command.index("--handoff") + 1])
        if len(launched) == 1:
            handoff.write_text(json.dumps({"installer": installer.name, "manifest": descriptor}), encoding="utf-8")
        if cwd == candidate:
            with sqlite3.connect(db_path) as db:
                db.execute("UPDATE reports SET title = 'candidate schema';")
        code = runtime.UPDATE_EXIT if len(launched) == 1 else 0
        return SimpleNamespace(wait=lambda: code, returncode=code, folder=cwd)

    def setup(command, **_options):
        assert Path(command[0]) == installer
        assert "/RAMPPILOTSTAGE" in command
        assert (install / "current.txt").read_text(encoding="ascii") == first
        configuration(candidate, second)

    monkeypatch.setattr(runtime, "RELEASE", previous)
    monkeypatch.setattr(runtime.subprocess, "Popen", launch)
    monkeypatch.setattr(runtime.subprocess, "run", setup)
    monkeypatch.setattr(runtime, "process_ready", lambda process, *_: process.folder != candidate or starts)
    monkeypatch.setattr(runtime, "stop_process", lambda process: None)
    assert runtime.manage_versions(install, data, "http://127.0.0.1:3000", show_window=False) == 0
    assert launched == ([previous, candidate] if starts else [previous, candidate, previous])
    assert (install / "current.txt").read_text(encoding="ascii") == (second if starts else first)
    assert not installer.exists()
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT title FROM reports").fetchone() == (("candidate schema",) if starts else ("saved report",))
