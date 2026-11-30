"""Launch and update the installed Windows runtime from versioned application files."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, suppress
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import ssl
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import urlopen

import httpx

from backend.core.desktop_updates import DesktopUpdater, ReleaseConfig, Update, version_order, write_current

RELEASE = Path(__file__).resolve().parents[1]
UPDATE_EXIT = 75
UPDATE_PATH = "/api/desktop/update"
STOP_PATHS = {"/api/load/stop", "/api/journey/dry-run/stop"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def app_data() -> Path:
    return Path(os.environ.get("PUSHER_APP_DATA_DIR") or (Path(os.environ["LOCALAPPDATA"]) / "RampPilot")).resolve()


def origin() -> str:
    port = int(os.environ.get("PUSHER_LOCAL_PORT") or os.environ.get("PUSHER_DEV_FRONTEND_PORT") or "3000")
    if not 1024 <= port <= 65535:
        raise ValueError("Choose a valid RampPilot loopback port.")
    return f"http://127.0.0.1:{port}"


def database_path(data: Path) -> Path:
    return Path(os.environ.get("PUSHER_DB_PATH") or data / "local_runtime.db").resolve()


class UpdateGate:
    def __init__(self, app, updater, install: Path, release: Path) -> None:
        self.app = app
        self.updater = updater
        self.install = install
        self.release = release
        self.writes = 0

    def ready_to_restart(self, *, active_runs: bool, dry_runs: bool) -> bool:
        return self.updater.phase == "waiting" and not (self.writes or active_runs or dry_runs)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return

        from starlette.responses import JSONResponse

        phase = self.updater.phase
        activated = (self.install / "current.txt").read_text(encoding="ascii").strip() == self.release.name
        if (not activated or phase == "restarting"
                or phase == "waiting" and scope["path"] not in STOP_PATHS):
            response = JSONResponse({"detail": "RampPilot is finishing work before installing an update."}, status_code=503)
            await response(scope, receive, send)
            return
        if scope["path"] == UPDATE_PATH:
            await self.app(scope, receive, send)
            return
        self.writes += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.writes -= 1


async def serve(install: Path, data: Path, handoff: Path, update_error: bool) -> int:
    import uvicorn

    config = ReleaseConfig.read(RELEASE)
    address = origin()
    os.environ.update({
        "HOST": "127.0.0.1",
        "PORT": address.rsplit(":", 1)[1],
        "ALLOWED_ORIGINS": json.dumps([address]),
        "PUSHER_MODE": "local_app",
        "PUSHER_OFFLINE_DEV": "false",
        "PUSHER_REQUIRE_POSTGRES": "false",
        "PUSHER_SERVE_UI": "true",
        "PUSHER_UI_DIST_DIR": str(RELEASE / "frontend" / "dist"),
        "PUSHER_APP_DATA_DIR": str(data),
        "PUSHER_DB_PATH": str(database_path(data)),
        "DATABASE_URL": "",
        "SUPABASE_SECRET_KEY": "",
        "SUPABASE_JWT_SECRET": "",
        "SUPABASE_URL": config.supabase_url,
        "SUPABASE_PUBLISHABLE_KEY": config.supabase_publishable_key,
        "SUPABASE_JWKS_URL": config.supabase_url.rstrip("/") + "/auth/v1/.well-known/jwks.json" if config.supabase_url else "",
    })
    from backend.core.dry_run_control import active_dry_runs
    from backend.core.run_manager import run_manager
    from backend.main import app

    async with httpx.AsyncClient(verify=ssl.create_default_context(), trust_env=False, timeout=20,
                                 headers={"Accept-Encoding": "identity", "User-Agent": "RampPilot/Windows"}) as client:
        updater = DesktopUpdater(config, install, client)
        app.state.desktop_updater = updater
        gate = UpdateGate(app, updater, install, RELEASE)
        server = uvicorn.Server(uvicorn.Config(gate, host="127.0.0.1", port=int(os.environ["PORT"]),
                                               access_log=False, timeout_graceful_shutdown=20))
        if update_error:
            updater.phase = "error"
            updater.message = "The new version could not start. RampPilot reopened your previous version."

        async def check_releases():
            while True:
                await updater.check()
                await asyncio.sleep(60)

        check = asyncio.create_task(check_releases()) if not update_error else None

        async def watch():
            while True:
                await asyncio.sleep(0.2)
                if gate.ready_to_restart(active_runs=run_manager.has_active_runs(), dry_runs=bool(active_dry_runs)):
                    try:
                        handoff.write_text(json.dumps(updater.handoff), encoding="utf-8")
                    except OSError:
                        updater.phase = "error"
                        updater.message = "RampPilot couldn’t save the restart request. Try the update again."
                        continue
                    updater.phase = "restarting"
                    server.should_exit = True
                    return

        monitor = asyncio.create_task(watch())
        try:
            await server.serve()
        finally:
            for task in (monitor, check, updater.task):
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
        return UPDATE_EXIT if server.started and handoff.is_file() else 0


def running_version(address: str) -> str | None:
    try:
        with urlopen(address + "/readyz", timeout=1) as response:
            if json.load(response).get("execution_location") != "local_pc":
                return None
        with urlopen(address + UPDATE_PATH, timeout=1) as response:
            version = json.load(response).get("installed_version")
        with urlopen(address + "/", timeout=1) as response:
            if response.headers.get_content_type() == "text/html":
                return version
        return None
    except (OSError, ValueError, URLError):
        return None


def process_ready(child: subprocess.Popen, address: str, version: str) -> bool:
    deadline = time.monotonic() + 25
    while child.poll() is None and time.monotonic() < deadline:
        if running_version(address) == version and child.poll() is None:
            return True
        time.sleep(0.25)
    return False


def open_browser(data: Path, address: str) -> None:
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if not root:
            continue
        for relative in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
            browser = Path(root) / relative
            if browser.is_file():
                subprocess.Popen([str(browser), f"--app={address}", f"--user-data-dir={data / 'browser-profile'}",
                                  "--no-first-run"], cwd=data)
                return
    os.startfile(address)


def backup_database(source: Path, destination: Path) -> None:
    with closing(sqlite3.connect(source)) as old, closing(sqlite3.connect(destination)) as new:
        old.backup(new)


def supervise(install: Path, data: Path, *, show_window: bool) -> int:
    from ctypes import WinDLL, WinError, get_last_error, wintypes
    import msvcrt

    address = origin()
    data.mkdir(parents=True, exist_ok=True)
    with (data / "desktop.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            if show_window and running_version(address):
                open_browser(data, address)
            return 0
        kernel32 = WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        mutex = kernel32.CreateMutexW(None, False, "Local\\RampPilotDesktopRuntime")
        if not mutex:
            raise WinError(get_last_error())
        try:
            return manage_versions(install, data, address, show_window=show_window)
        finally:
            kernel32.CloseHandle(mutex)


def manage_versions(install: Path, data: Path, address: str, *, show_window: bool) -> int:
    db = database_path(data)
    release = RELEASE
    with TemporaryDirectory(dir=data) as scratch, (data / "desktop.log").open("a", encoding="utf-8") as log:
        logging.basicConfig(stream=log, level=logging.INFO)
        handoff = Path(scratch) / "handoff.txt"
        backup = Path(scratch) / "backup.db"

        def launch(directory: Path, recovery: bool = False) -> subprocess.Popen:
            handoff.unlink(missing_ok=True)
            cmd = [str(directory / "runtime" / "python.exe"), "-m", "desktop.runtime", "--serve",
                   "--install", str(install), "--handoff", str(handoff)]
            if recovery:
                cmd.append("--update-error")
            return subprocess.Popen(cmd, cwd=directory, stdout=log, stderr=log,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        current = ReleaseConfig.read(release)
        process = launch(release)
        if not process_ready(process, address, current.version):
            stop_process(process)
            return 1
        if show_window:
            open_browser(data, address)
        while process.wait() == UPDATE_EXIT:
            candidate: subprocess.Popen | None = None
            setup_path: Path | None = None
            backed_up = False
            try:
                request = json.loads(handoff.read_text(encoding="utf-8"))
                release_update = Update.verified(request["manifest"].encode(), current)
                if version_order(release_update.version) <= version_order(current.version):
                    raise ValueError("The next release must be newer.")
                if not re.fullmatch(r"[a-f0-9]{32}\.exe", request["installer"]):
                    raise ValueError("Invalid staged installer name.")
                setup_path = install / "pending" / request["installer"]
                if setup_path.resolve().parent != (install / "pending").resolve():
                    raise ValueError("The staged installer is outside the installation.")
                with setup_path.open("rb") as package:
                    if setup_path.stat().st_size != release_update.size or hashlib.file_digest(package, "sha256").hexdigest() != release_update.sha256:
                        raise ValueError("The installer changed after verification.")
                subprocess.run([str(setup_path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                                "/RAMPPILOTSTAGE", f"/DIR={install}"], check=True, timeout=180,
                               stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                next_release = install / "versions" / release_update.version
                if next_release.resolve().parent != (install / "versions").resolve():
                    raise ValueError("The staged release is outside the installation.")
                staged = ReleaseConfig.read(next_release)
                if (staged.version != release_update.version or staged.feed != current.feed
                        or staged.public_key != current.public_key):
                    raise ValueError("The update has a different release identity.")
                if db.exists():
                    backup.unlink(missing_ok=True)
                    backup_database(db, backup)
                    backed_up = True
                candidate = launch(next_release)
                if not process_ready(candidate, address, staged.version):
                    raise RuntimeError("The update failed its startup check.")
                write_current(install, staged.version)
                process, release, current = candidate, next_release, staged
            except Exception:
                logging.exception("Desktop update did not activate.")
                if candidate is not None:
                    stop_process(candidate)
                    if backed_up:
                        backup_database(backup, db)
                process = launch(release, recovery=True)
                if not process_ready(process, address, current.version):
                    stop_process(process)
                    return 1
            finally:
                if setup_path is not None and setup_path.resolve().parent == (install / "pending").resolve():
                    with suppress(OSError):
                        setup_path.unlink(missing_ok=True)
        return process.returncode


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--install", type=Path, default=RELEASE.parent.parent)
    parser.add_argument("--handoff", type=Path)
    parser.add_argument("--update-error", action="store_true")
    parser.add_argument("--no-window", action="store_true")
    args = parser.parse_args()
    if args.serve:
        return asyncio.run(serve(args.install.resolve(), app_data(), args.handoff, args.update_error))
    return supervise(args.install.resolve(), app_data(), show_window=not args.no_window)


if __name__ == "__main__":
    sys.exit(main())
