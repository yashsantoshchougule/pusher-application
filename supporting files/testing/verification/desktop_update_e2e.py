"""Install two local Windows beta builds and exercise upgrade and rollback over HTTPS."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, closing, suppress
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.x509.oid import NameOID
import httpx

from desktop import build_release

@contextmanager
def local_feed(directory: Path):
    content: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = content.get(self.path)
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            with suppress(OSError):
                self.wfile.write(body)

        def log_message(self, *_args):
            pass

    key = generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RampPilot disposable test feed")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = directory / "cert.pem", directory / "tls.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_path, key_path)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"https://127.0.0.1:{server.server_port}", cert_path, content
        finally:
            server.shutdown()
            thread.join()


def verify(directory: Path, iscc: Path, click_in_browser: bool, sign_tool: list[str] | None) -> None:
    with local_feed(directory) as (feed, cert, content):
        key = Ed25519PrivateKey.generate()
        key_file = directory / "signing.pem"
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))

        def build(version):
            output = directory / version
            build_release.build(argparse.Namespace(
                version=version, feed_url=feed + "/latest.json", installer_url=feed + "/" + version + ".exe",
                signing_key=key_file, output=output, test_build=True, iscc=iscc, sign_tool=sign_tool,
            ))
            return next(output.glob("*.exe")), (output / "latest.json").read_bytes()

        first, second = "0.1.0-beta.1", "0.1.0-beta.2"
        installer, first_feed = build(first)
        second_setup, second_feed = build(second)
        third = "0.1.0-beta.3"
        original = build_release.stage_payload

        def broken_stage(stage, config, work):
            original(stage, config, work)
            (stage / "desktop" / "runtime.py").write_text(
                "if __name__ == '__main__':\n    raise SystemExit(2)\n", encoding="ascii")

        with patch.object(build_release, "stage_payload", broken_stage):
            third_setup, third_feed = build(third)
        content["/" + third + ".exe"] = third_setup.read_bytes()

        install = directory / "install"
        data = directory / "data"
        data.mkdir()
        subprocess.run([str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={install}"], check=True)
        print("Verified the first beta installed through Windows Setup.", flush=True)
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            web_port = port.getsockname()[1]
        origin = f"http://127.0.0.1:{web_port}"
        env = {**os.environ, "SSL_CERT_FILE": str(cert), "PUSHER_APP_DATA_DIR": str(data),
               "PUSHER_DB_PATH": str(data / "local_runtime.db"), "PUSHER_LOCAL_PORT": str(web_port),
               "PATH": str(Path(os.environ["SystemRoot"]) / "System32")}

        def start():
            current = (install / "current.txt").read_text(encoding="ascii").strip()
            release = install / "versions" / current
            python = release / "runtime" / "python.exe"
            return subprocess.Popen([str(python), "-m", "desktop.runtime", "--no-window"], cwd=release, env=env)

        with httpx.Client(base_url=origin, timeout=2, trust_env=False) as client:
            route = "/api/desktop/update"

            def wait(phase=None, version=None, *, activated=False):
                end = time.monotonic() + 100
                latest = None
                while time.monotonic() < end:
                    with suppress(httpx.HTTPError):
                        response = client.get(route)
                        if response.is_success:
                            latest = response.json()
                            if (phase is None or latest["phase"] == phase) and (version is None or latest["installed_version"] == version):
                                if not activated or (install / "current.txt").read_text(encoding="ascii") == version:
                                    return latest
                    time.sleep(0.2)
                raise AssertionError(f"Expected phase={phase} version={version}, last status was {latest}")

            def consent(version):
                reply = client.post(route, headers={"Origin": origin}, json={"version": version})
                assert reply.status_code == 202, reply.text

            def assert_saved_data():
                with closing(sqlite3.connect(data / "local_runtime.db")) as db:
                    assert db.execute("SELECT run_id FROM test_runs WHERE user_id = 'fixture'").fetchone() == ("saved-report",)
                    assert db.execute("SELECT virtual_users FROM traffic_config WHERE user_id = 'fixture'").fetchone() == (37,)
                assert (data / "browser-profile" / "session-fixture").read_text(encoding="ascii") == "keep"

            @contextmanager
            def running():
                process = start()
                try:
                    yield
                except Exception:
                    log = data / "desktop.log"
                    if log.exists():
                        print("Disposable runtime log:\n" + "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-35:]), flush=True)
                    raise
                finally:
                    if process.poll() is None:
                        subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                    process.wait(timeout=10)

            content["/latest.json"] = first_feed
            with running():
                wait("current", first)
                assert client.get("/").status_code == 200
                release_path = install / "versions" / first
                subprocess.run([str(release_path / "runtime" / "python.exe"), "-B", "-c",
                                "from backend.core.database import db_save_run, db_save_traffic_config; "
                                "db_save_run({'run_id':'saved-report','target_url':'https://example.invalid'}, 'fixture'); "
                                "db_save_traffic_config({'virtual_users':37}, 'fixture')"],
                               check=True, cwd=release_path, env={**env, "PUSHER_MODE": "local_app"})
                (data / "browser-profile").mkdir()
                (data / "browser-profile" / "session-fixture").write_text("keep", encoding="ascii")

            invalid_feed = json.loads(second_feed)
            invalid_feed["signature"] = build_release.b64(b"invalid".ljust(64))
            content["/latest.json"] = json.dumps(invalid_feed).encode()
            with running():
                assert wait("check_failed", first)["available_version"] is None
                assert_saved_data()

            content["/latest.json"] = second_feed
            valid = second_setup.read_bytes()
            content["/" + second + ".exe"] = b"*" + valid[1:]
            with running():
                assert wait("available", first)["available_version"] == second
                consent(second)
                wait("error", first)
                assert (install / "current.txt").read_text(encoding="ascii") == first
                content["/" + second + ".exe"] = valid
                if click_in_browser:
                    print(f"Browser verification ready at {origin}. Use Update now for the signed release.", flush=True)
                else:
                    consent(second)
                wait("current", second, activated=True)
                assert client.get("/").status_code == 200
                assert_saved_data()
            print("Verified corrupt download rejection and actual restart into the signed second beta.", flush=True)

            content["/latest.json"] = third_feed
            with running():
                assert wait("available", second)["available_version"] == third
                consent(third)
                assert "reopened" in wait("error", second)["message"]
                assert (install / "current.txt").read_text(encoding="ascii") == second
                assert_saved_data()
            print("Verified failed startup recovery, saved SQLite data, and the existing browser profile.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--click-in-browser", action="store_true")
    parser.add_argument("--sign-tool", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="rp-update-") as work:
        verify(Path(work), args.iscc, args.click_in_browser, args.sign_tool)
