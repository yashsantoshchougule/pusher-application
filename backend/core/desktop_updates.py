"""Signed update discovery and staging for the installed Windows runtime."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import httpx

MAX_MANIFEST_BYTES = 16 * 1024
MAX_PACKAGE_BYTES = 384 * 1024 * 1024
VERSION = r"(0|[1-9][0-9]{0,5})"
RELEASE_PATTERN = re.compile(rf"{VERSION}\.{VERSION}\.{VERSION}(?:-beta\.([1-9][0-9]{{0,5}}))?")


def version_order(value: str) -> tuple[int, int, int, int, int]:
    match = RELEASE_PATTERN.fullmatch(value)
    if not match:
        raise ValueError("Unsupported release version.")
    major, minor, patch, beta = match.groups()
    return int(major), int(minor), int(patch), int(beta is None), int(beta or 0)


def https_url(value: str) -> str:
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.fragment
            or "\\" in value or any(c.isspace() or ord(c) < 32 for c in value)):
        raise ValueError("The update address must be HTTPS.")
    return value


def write_current(install: Path, folder: str) -> None:
    version_order(folder)
    with TemporaryDirectory(dir=install) as work:
        marker = Path(work) / "current.txt"
        marker.write_text(folder, encoding="ascii")
        marker.replace(install / "current.txt")


@dataclass(frozen=True)
class ReleaseConfig:
    version: str
    feed: str
    public_key: str
    supabase_url: str
    supabase_publishable_key: str

    @classmethod
    def read(cls, directory: Path) -> ReleaseConfig:
        release = cls(**json.loads((directory / "release.json").read_text(encoding="utf-8")))
        version_order(release.version)
        https_url(release.feed)
        release.verifier()
        return release

    def verifier(self) -> Ed25519PublicKey:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(self.public_key, validate=True))


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    sha256: str
    size: int

    @classmethod
    def verified(cls, document: bytes, config: ReleaseConfig) -> Update:
        outer = json.loads(document)
        payload = base64.b64decode(outer["manifest"], validate=True)
        config.verifier().verify(base64.b64decode(outer["signature"], validate=True), payload)
        update = cls(**json.loads(payload))
        version_order(update.version)
        https_url(update.url)
        if (type(update.size) is not int or not 0 < update.size <= MAX_PACKAGE_BYTES
                or not re.fullmatch(r"[a-f0-9]{64}", update.sha256)):
            raise ValueError("Invalid update size or digest.")
        return update


async def download(client: httpx.AsyncClient, address: str, sink, limit: int) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    for _ in range(6):
        async with client.stream("GET", https_url(address), follow_redirects=False) as response:
            if response.is_redirect:
                address = urljoin(address, response.headers["location"])
                continue
            response.raise_for_status()
            async for chunk in response.aiter_raw(chunk_size=128 * 1024):
                size += len(chunk)
                if size > limit:
                    raise ValueError("Update download exceeded its size limit.")
                digest.update(chunk)
                sink.write(chunk)
            return size, digest.hexdigest()
    raise ValueError("Too many redirects while downloading the update.")


class DesktopUpdater:
    def __init__(self, config: ReleaseConfig, install: Path, client: httpx.AsyncClient) -> None:
        self.config = config
        self.install = install
        self.client = client
        self.phase = "checking"
        self.message = ""
        self.update: Update | None = None
        self.manifest: str | None = None
        self.handoff: dict[str, str] | None = None
        self.task: asyncio.Task | None = None

    def snapshot(self) -> dict:
        return {
            "installed_version": self.config.version,
            "available_version": self.update.version if self.update else None,
            "phase": self.phase,
            "message": self.message,
        }

    async def check(self) -> None:
        idle = {"checking", "current", "check_failed", "available"}
        if self.phase not in idle:
            return
        data = BytesIO()
        try:
            async with asyncio.timeout(15):
                await download(self.client, self.config.feed, data, MAX_MANIFEST_BYTES)
                latest = Update.verified(data.getvalue(), self.config)
            if self.phase not in idle:
                return
            if version_order(latest.version) > version_order(self.config.version):
                self.update = latest
                self.manifest = data.getvalue().decode("utf-8")
                self.phase = "available"
            else:
                self.update = None
                self.phase = "current"
        except Exception:
            if self.phase in {"checking", "current", "check_failed"}:
                self.phase = "check_failed"

    def begin(self, version: str) -> bool:
        if (self.phase not in {"available", "error"} or self.update is None or self.manifest is None
                or self.update.version != version):
            return False
        self.phase = "downloading"
        self.message = ""
        self.task = asyncio.create_task(self.stage(self.update, self.manifest))
        return True

    async def stage(self, update: Update, manifest: str) -> None:
        try:
            pending = self.install / "pending"
            pending.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=pending) as work:
                setup = Path(work) / "setup.exe"
                with setup.open("wb") as output:
                    async with asyncio.timeout(600):
                        size, digest = await download(self.client, update.url, output, update.size)
                if size != update.size or digest != update.sha256:
                    raise ValueError("The installer does not match its signed manifest.")
                name = f"{uuid4().hex}.exe"
                setup.rename(pending / name)
                self.handoff = {"installer": name, "manifest": manifest}
            self.phase = "waiting"
        except Exception:
            self.handoff = None
            self.phase = "error"
            self.message = "RampPilot couldn’t verify or prepare the update. You can keep using this version or try again."
