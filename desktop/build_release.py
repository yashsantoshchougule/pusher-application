"""Build the Windows installer and signed update metadata from one release payload."""

from __future__ import annotations

import argparse
import base64
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
import jwt

from backend.core.desktop_updates import ReleaseConfig, Update, https_url, version_order

ROOT = Path(__file__).resolve().parents[1]


def b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def is_public_auth_key(value: str) -> bool:
    if value.startswith("sb_publishable_"):
        return True
    try:
        return jwt.decode(value, options={"verify_signature": False}).get("role") == "anon"
    except jwt.InvalidTokenError:
        return False


def untrusted_binaries(files: list[Path], work: Path) -> list[Path]:
    if not files:
        return []
    paths = work / "signing-inputs.json"
    paths.write_text(json.dumps([str(path) for path in files]), encoding="ascii")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {**os.environ, "RAMPPILOT_SIGNING_INPUTS": str(paths)}
    process = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
         "$paths = Get-Content -LiteralPath $env:RAMPPILOT_SIGNING_INPUTS -Raw | ConvertFrom-Json; "
         "foreach ($path in $paths) { "
         "if ((Get-AuthenticodeSignature -LiteralPath $path).Status -ne 'Valid') { $path } }"],
        env=env, capture_output=True, encoding="utf-8", check=True,
    )
    return [Path(path) for path in process.stdout.splitlines() if path]


def sign_binaries(files: list[Path], command: list[str], work: Path) -> None:
    unsigned = untrusted_binaries(files, work)
    for file in unsigned:
        subprocess.run([*command, str(file)], check=True)
    if untrusted_binaries(unsigned, work):
        raise RuntimeError("One or more release binaries do not have a trusted Windows signature.")


def stage_payload(stage: Path, config: ReleaseConfig, work: Path) -> None:
    python_home = Path(sys.base_prefix)
    runtime = stage / "runtime"
    runtime.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(python_home / name, runtime)
    for name in ("Lib", "DLLs"):
        shutil.copytree(python_home / name, runtime / name, ignore=shutil.ignore_patterns(
            "site-packages", "__pycache__", "test", "tests", "tkinter", "idlelib", "ensurepip",
        ))
    (runtime / "python312._pth").write_text("Lib\nDLLs\nvendor\n..\n", encoding="ascii")
    requirements = work / "requirements.txt"
    uv = shutil.which("uv.exe")
    subprocess.run([uv, "export", "--quiet", "--locked", "--no-dev", "--no-emit-project", "--output-file", str(requirements)],
                   check=True, cwd=ROOT)
    subprocess.run([uv, "pip", "install", "--target", str(runtime / "vendor"), "--python", sys.executable,
                    "--require-hashes", "--only-binary", ":all:", "-r", str(requirements)], check=True, cwd=ROOT)

    for source in (ROOT / "backend").rglob("*.py"):
        destination = stage / source.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    (stage / "desktop").mkdir()
    for name in ("runtime.py", "app_window.py"):
        shutil.copy2(ROOT / "desktop" / name, stage / "desktop" / name)
    (stage / "release.json").write_text(json.dumps(asdict(config)), encoding="utf-8")

    build_env = {**os.environ, "VITE_SUPABASE_URL": config.supabase_url,
                 "VITE_SUPABASE_ANON_KEY": config.supabase_publishable_key}
    node = shutil.which("node.exe")
    vite = ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"
    subprocess.run([node, str(vite), "build", "--logLevel", "warn", "--mode", "desktop", "--outDir", str(stage / "frontend" / "dist")],
                   cwd=ROOT / "frontend", env=build_env, check=True)


def build(args) -> None:
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise SystemExit("Build with 64-bit Windows Python 3.12.")
    version_order(args.version)
    https_url(args.feed_url)
    https_url(args.installer_url)
    key = load_pem_private_key(args.signing_key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("The release signing key must be Ed25519.")
    supabase_url = os.environ.get("RAMPPILOT_PUBLIC_SUPABASE_URL", "").rstrip("/")
    publishable_key = os.environ.get("RAMPPILOT_PUBLIC_SUPABASE_KEY", "")
    if args.test_build:
        if any(urlsplit(address).hostname != "127.0.0.1" for address in (args.feed_url, args.installer_url)):
            raise SystemExit("Test builds use a disposable loopback release feed.")
    else:
        https_url(supabase_url)
        if urlsplit(supabase_url).path or urlsplit(supabase_url).query:
            raise SystemExit("Set RAMPPILOT_PUBLIC_SUPABASE_URL to the Supabase project origin.")
        if not is_public_auth_key(publishable_key):
            raise SystemExit("Set RAMPPILOT_PUBLIC_SUPABASE_KEY to a Supabase publishable or legacy anon key.")
        if not args.sign_tool:
            raise SystemExit("Use --sign-tool for public Windows releases.")
    config = ReleaseConfig(args.version, args.feed_url, b64(key.public_key().public_bytes_raw()),
                           supabase_url, publishable_key)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    filename = f"RampPilot-{config.version}-Windows-x64"
    installer = output / f"{filename}-Setup.exe"
    feed = output / "latest.json"
    if any(path.exists() for path in (installer, feed)):
        raise SystemExit("Choose a fresh release output folder.")

    with TemporaryDirectory(dir=output) as temp:
        work = Path(temp)
        stage = work / "payload"
        stage_payload(stage, config, work)
        if args.sign_tool:
            binaries = [path for path in (stage / "runtime").rglob("*")
                        if path.is_file() and path.suffix.lower() in {".exe", ".dll", ".pyd"}]
            sign_binaries(binaries, args.sign_tool, work)
        subprocess.run([str(stage / "runtime" / "python.exe"), "-B", "-c",
                        "import backend.main, desktop.runtime; print('Runtime imports verified')"],
                       cwd=stage, check=True)
        command = [str(args.iscc.resolve()), "/Q", f"/DVersion={config.version}", f"/DPayload={stage}", f"/DOutput={work}"]
        if args.test_build:
            command.append("/DTestBuild")
        subprocess.run([*command, str(ROOT / "desktop" / "RampPilot.iss")], check=True, cwd=ROOT)
        setup = work / installer.name
        if args.sign_tool:
            sign_binaries([setup], args.sign_tool, work)
        with setup.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        update = Update(config.version, args.installer_url, digest, setup.stat().st_size)
        body = json.dumps(asdict(update), separators=(",", ":"), sort_keys=True).encode()
        descriptor = work / "latest.json"
        descriptor.write_text(json.dumps({"manifest": b64(body), "signature": b64(key.sign(body))}) + "\n", encoding="utf-8")
        setup.replace(installer)
        descriptor.replace(feed)
    print(f"Built RampPilot {config.version} in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--feed-url", required=True)
    parser.add_argument("--installer-url", required=True)
    parser.add_argument("--signing-key", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--test-build", action="store_true")
    parser.add_argument("--sign-tool", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    build(options)
