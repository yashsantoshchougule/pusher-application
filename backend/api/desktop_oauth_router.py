"""Hand off desktop OAuth to Windows and return only its PKCE code to the initiating app."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import subprocess
from base64 import b64encode
from dataclasses import dataclass
from html import escape
from pathlib import Path
from secrets import compare_digest
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from backend.api.auth_router import OAUTH_MINIMAL_SCOPES

PREFIX = "/api/desktop/oauth"
CALLBACK = PREFIX + "/callback"
ATTEMPT_SECONDS = 300
COMPLETION_SECONDS = 45
TOKEN = r"^[a-f0-9]{32}$"
router = APIRouter(prefix=PREFIX, include_in_schema=False)

# The callback contains both successful query results and possible provider error fragments.
# It takes no third-party assets and removes both from the address before making any request.
CALLBACK_SCRIPT = """
(async () => {
  const status = document.querySelector('p');
  const nonce = location.pathname.split('/').pop();
  const query = new URLSearchParams(location.search);
  const fragment = new URLSearchParams(location.hash.slice(1));
  const denied = [query, fragment].some(params => params.has('error') || params.has('error_code'));
  history.replaceState(null, '', '/api/desktop/oauth/callback');
  if (!/^[a-f0-9]{32}$/.test(nonce)) return;
  try {
    const response = await fetch('/api/desktop/oauth/callback', {
      method: 'POST',
      referrerPolicy: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nonce, code: denied ? null : query.get('code'), denied }),
    });
    if (response.ok) status.textContent = denied
      ? 'Sign-in was cancelled in your browser. Return to RampPilot to try again.'
      : 'Return to your RampPilot window to finish sign-in. You can close this tab.';
  } catch { /* Show the retry instruction already on the page. */ }
})();
"""
CALLBACK_SCRIPT_HASH = b64encode(hashlib.sha256(CALLBACK_SCRIPT.encode()).digest()).decode()
LAUNCH_SCRIPT = """
(async () => {
  const link = document.querySelector('a');
  for (let retry = 0; retry < 12; retry++) {
    try {
      const response = await fetch(location.pathname, {
        method: 'POST', referrerPolicy: 'same-origin', signal: AbortSignal.timeout(750),
      });
      if (response.status === 204) break;
      if (response.status === 410) {
        link.replaceWith('This sign-in attempt has ended. Return to RampPilot to try again.');
        return;
      }
    } catch { /* Allow a short delay for Chrome to update the Windows title. */ }
    await new Promise(resolve => setTimeout(resolve, 125));
  }
  location.replace(link.href);
})();
"""
LAUNCH_SCRIPT_HASH = b64encode(hashlib.sha256(LAUNCH_SCRIPT.encode()).digest()).decode()


def chrome_path() -> Path | None:
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        folder = os.environ.get(key)
        if folder and Path(folder).is_absolute():
            chrome = Path(folder) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if chrome.is_file():
                return chrome
    return None


def open_windows_browser(url: str) -> None:
    """Open a regular Chrome tab so Chrome can choose its own last-used profile."""
    chrome = chrome_path()
    if chrome:
        try:
            subprocess.Popen([str(chrome), url], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    os.startfile(url)


class GoogleSignInWindows:
    def __init__(self, origin: str, nonce: str):
        from desktop.app_window import Windows

        self.windows = Windows()
        self.app = self.windows.find(origin, exact=True)
        self.chrome = chrome_path()
        self.browser = None
        url = f"{origin}{PREFIX}/launch/{nonce}"
        if self.chrome:
            try:
                subprocess.Popen([str(self.chrome), "--new-window", url], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                self.chrome = None
        os.startfile(url)

    def browser_closed(self) -> bool:
        return bool(self.browser and not self.windows.owns(self.browser))

    def identify_browser(self, caption: str) -> bool:
        if self.browser or not self.chrome:
            return True
        matching = self.windows.chrome_windows(self.chrome, caption=caption)
        if len(matching) != 1:
            return False
        self.browser = matching.pop()
        active = self.windows.active()
        if self.windows.owns(self.browser) and (not active or (self.app and active == self.app.handle)):
            self.windows.focus(self.browser, flash_on_failure=True)
        return True

    def return_to_app(self) -> None:
        if self.app and self.windows.owns(self.app):
            self.windows.focus(self.app, flash_on_failure=True)


class AttemptKey(BaseModel):
    key: str = Field(pattern=TOKEN)


class BrowserRequest(AttemptKey):
    nonce: str = Field(pattern=TOKEN)
    url: str = Field(max_length=2048)


class BrowserResult(BaseModel):
    nonce: str = Field(pattern=TOKEN)
    code: str | None = Field(default=None, min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_-]+$")
    denied: bool = False


@dataclass
class Attempt:
    nonce: str
    key: str
    expires: float
    authorization_url: str
    result: BrowserResult | None = None
    google: GoogleSignInWindows | None = None
    delivered: bool = False


class DesktopOAuth:
    def __init__(self, address: str, supabase_url: str, launch=open_windows_browser, *, google_launch=None):
        self.address = address
        self.supabase_url = supabase_url.rstrip("/")
        self.launch = launch
        self.google_launch = google_launch
        self.attempt: Attempt | None = None
        self.expiry: asyncio.TimerHandle | None = None

    def begin(self, payload: BrowserRequest) -> Attempt:
        self.clear()
        attempt = Attempt(payload.nonce, payload.key, monotonic() + ATTEMPT_SECONDS, payload.url)
        self.attempt = attempt
        self.expiry = asyncio.get_running_loop().call_later(ATTEMPT_SECONDS, self.clear)
        return attempt

    def await_completion(self, attempt: Attempt) -> None:
        attempt.delivered = True
        attempt.result = None
        attempt.expires = monotonic() + COMPLETION_SECONDS
        if self.expiry:
            self.expiry.cancel()
        self.expiry = asyncio.get_running_loop().call_later(COMPLETION_SECONDS, self.clear)

    def clear(self) -> None:
        self.attempt = None
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None

    def pending(self) -> Attempt | None:
        if self.attempt and monotonic() >= self.attempt.expires:
            self.clear()
        return self.attempt

    def validate_url(self, payload: BrowserRequest) -> str:
        try:
            parts = urlsplit(payload.url)
            parameters = parse_qs(parts.query, keep_blank_values=True, strict_parsing=True, max_num_fields=6)
        except ValueError:
            raise HTTPException(400, "Invalid desktop sign-in request.") from None
        provider = parameters.get("provider", [""])[0]
        challenge = parameters.pop("code_challenge", [])
        expected = {
            "provider": [provider],
            "redirect_to": [self.address + CALLBACK + "/" + payload.nonce],
            "scopes": [OAUTH_MINIMAL_SCOPES.get(provider)],
            "code_challenge_method": ["s256"],
            "prompt": ["select_account"],
        }
        if (
            provider not in OAUTH_MINIMAL_SCOPES or parameters != expected
            or re.search(r"[\x00-\x20\x7f]", payload.url)
            or parts.fragment or not payload.url.startswith(self.supabase_url + "/auth/v1/authorize?")
            or len(challenge) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge[0])
            or compare_digest(payload.key, payload.nonce)
        ):
            raise HTTPException(400, "Invalid desktop sign-in request.")
        return provider


def desktop_oauth(request: Request, *, same_origin: bool = True) -> DesktopOAuth:
    service = getattr(request.app.state, "desktop_oauth", None)
    if service is None or request.headers.get("host") != service.address.removeprefix("http://"):
        raise HTTPException(404, "Desktop sign-in is unavailable.")
    if same_origin and request.headers.get("origin") != service.address:
        raise HTTPException(403, "Start sign-in from RampPilot on this PC.")
    return service


@router.post("", status_code=204)
async def launch_browser(payload: BrowserRequest, request: Request):
    service = desktop_oauth(request)
    provider = service.validate_url(payload)
    attempt = service.begin(payload)
    try:
        if provider == "google" and service.google_launch:
            attempt.google = service.google_launch(service.address, payload.nonce)
        else:
            service.launch(payload.url)
    except OSError:
        service.clear()
        raise HTTPException(503, "RampPilot could not open a browser. Open Chrome and try again.") from None


def google_browser_attempt(request: Request, nonce: str, *, same_origin: bool = True) -> Attempt:
    service = desktop_oauth(request, same_origin=same_origin)
    attempt = service.pending()
    if not attempt or not attempt.google or attempt.result or attempt.delivered or nonce != attempt.nonce:
        raise HTTPException(410, "This sign-in attempt is closed. Try again in RampPilot.")
    return attempt


@router.get("/launch/{nonce}")
async def google_browser_page(nonce: str, request: Request):
    attempt = google_browser_attempt(request, nonce, same_origin=False)
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        f'<title>RampPilot Google sign-in {attempt.nonce}</title>'
        f'<p><a href="{escape(attempt.authorization_url, quote=True)}">Continue to Google</a></p>'
        f'<script>{LAUNCH_SCRIPT}</script></html>',
        headers={
            "Content-Security-Policy": f"default-src 'none'; script-src 'sha256-{LAUNCH_SCRIPT_HASH}'; "
                                      "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        },
    )


@router.post("/launch/{nonce}")
async def identify_google_browser(nonce: str, request: Request):
    attempt = google_browser_attempt(request, nonce)
    identified = attempt.google.identify_browser(f"RampPilot Google sign-in {attempt.nonce}")
    return Response(status_code=204 if identified else 202)


@router.post("/status")
async def read_result(payload: AttemptKey, request: Request):
    service = desktop_oauth(request)
    attempt = service.pending()
    if not attempt or attempt.delivered or not compare_digest(attempt.key, payload.key):
        raise HTTPException(410, "This sign-in attempt is closed. Try again in RampPilot.")
    if attempt.result is None:
        if attempt.google and attempt.google.browser_closed():
            service.clear()
            return {"status": "closed"}
        return {"status": "waiting"}
    result = attempt.result
    if result.denied:
        service.clear()
        return {"status": "denied"}
    if attempt.google:
        service.await_completion(attempt)
    else:
        service.clear()
    return {"status": "ready", "code": result.code}


@router.post("/complete", status_code=204)
async def complete(payload: AttemptKey, request: Request):
    service = desktop_oauth(request)
    attempt = service.pending()
    if not attempt or not attempt.delivered or not attempt.google or not compare_digest(attempt.key, payload.key):
        raise HTTPException(410, "This sign-in attempt is closed. Try again in RampPilot.")
    service.clear()
    try:
        attempt.google.return_to_app()
    except OSError:
        # The session is already accepted. A disappearing Windows desktop must not invalidate it.
        pass


@router.delete("", status_code=204)
async def cancel(payload: AttemptKey, request: Request):
    service = desktop_oauth(request)
    attempt = service.pending()
    if attempt and compare_digest(attempt.key, payload.key):
        service.clear()


@router.get("/callback")
@router.get("/callback/{nonce}")
async def provider_callback(request: Request):
    desktop_oauth(request, same_origin=False)
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>RampPilot sign-in</title><main><h1>RampPilot sign-in</h1>'
        '<p>If sign-in does not finish, return to RampPilot and try again.</p></main>'
        f'<script>{CALLBACK_SCRIPT}</script></html>',
        headers={
            "Content-Security-Policy": f"default-src 'none'; script-src 'sha256-{CALLBACK_SCRIPT_HASH}'; "
                                      "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        },
    )


@router.post("/callback", status_code=204)
async def relay_callback(payload: BrowserResult, request: Request):
    service = desktop_oauth(request)
    attempt = service.pending()
    if not attempt or attempt.result or attempt.delivered or not compare_digest(attempt.nonce, payload.nonce):
        raise HTTPException(410, "This sign-in attempt is closed. Try again in RampPilot.")
    if bool(payload.code) == payload.denied:
        raise HTTPException(400, "Invalid desktop sign-in result.")
    attempt.result = payload
