"""Verify the Windows sign-in relay through the normal API and security middleware."""

from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import State

from backend.api import desktop_oauth_router as oauth
from backend.api.auth_router import OAUTH_MINIMAL_SCOPES
from backend.main import app
from desktop import app_window

ADDRESS = "http://127.0.0.1:3000"
PROJECT = "https://project.example.test"
ORIGIN = {"Origin": ADDRESS}
NONCE = "1" * 32
KEY = "2" * 32


def browser_request(provider="google", nonce=NONCE, key=KEY):
    query = urlencode({
        "provider": provider,
        "redirect_to": ADDRESS + oauth.CALLBACK + "/" + nonce,
        "scopes": OAUTH_MINIMAL_SCOPES[provider],
        "code_challenge": "A" * 43,
        "code_challenge_method": "s256",
        "prompt": "select_account",
    })
    return {"nonce": nonce, "key": key, "url": PROJECT + "/auth/v1/authorize?" + query}


@pytest.fixture
def desktop(monkeypatch):
    launched = []
    relay = oauth.DesktopOAuth(ADDRESS, PROJECT, launched.append)
    monkeypatch.setattr(app, "state", State({"desktop_oauth": relay}))
    return TestClient(app, base_url=ADDRESS), relay, launched


@pytest.mark.parametrize("provider", ["google", "github"])
def test_browser_returns_one_code_to_the_initiating_app(desktop, provider, caplog):
    client, _, launched = desktop
    payload = browser_request(provider)
    assert client.get("/api/auth/oauth/config").json()["desktop_browser"] is True
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=payload).status_code == 204
    assert launched == [payload["url"]]
    code = "fixture-auth-code"
    callback = client.get(oauth.CALLBACK + "/" + NONCE, params={"code": code})
    assert callback.status_code == 200
    assert "script-src 'sha256-" in callback.headers["Content-Security-Policy"]
    assert callback.headers["Referrer-Policy"] == "no-referrer"
    assert callback.headers["Cache-Control"] == "no-store"
    assert code not in callback.text
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json={"key": KEY}).json() == {"status": "waiting"}
    result = {"nonce": NONCE, "code": code}
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json=result).status_code == 204
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json=result).status_code == 410
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json={"key": NONCE}).status_code == 410
    delivered = client.post(oauth.PREFIX + "/status", headers=ORIGIN, json={"key": KEY})
    assert delivered.json() == {"status": "ready", "code": code}
    assert delivered.headers["Cache-Control"] == "no-store"
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json={"key": KEY}).status_code == 410
    assert code not in caplog.text and NONCE not in caplog.text and KEY not in caplog.text


def test_capability_and_launch_are_restricted_to_the_desktop_origin(desktop):
    client, relay, launched = desktop
    payload = browser_request()
    assert client.post(oauth.PREFIX, json=payload).status_code == 403
    assert client.post(oauth.PREFIX, headers={"Origin": "https://elsewhere.example"}, json=payload).status_code == 403
    assert client.post(oauth.PREFIX, headers={**ORIGIN, "Host": "127.0.0.1:3001"}, json=payload).status_code == 404
    app.state.desktop_oauth = None
    assert client.get("/api/auth/oauth/config").json()["desktop_browser"] is False
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=payload).status_code == 404
    assert relay.attempt is None and not launched


@pytest.mark.parametrize(("original", "changed"), [
    (PROJECT, "https://elsewhere.example"),
    ("/authorize?", "/other?"),
    ("prompt=select_account", "prompt=consent"),
    ("prompt=select_account", "prompt=select_account&provider=github"),
    ("prompt=select_account", "prompt=select_account#changed"),
    ("s256", "plain"),
    ("openid+email+profile", "admin"),
    (NONCE, "0" * 32),
    ("https://", " https://"),
    ("https://", "https://["),
])
def test_invalid_authorization_url_is_never_opened(desktop, original, changed):
    client, _, launched = desktop
    payload = browser_request()
    payload["url"] = payload["url"].replace(original, changed)
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=payload).status_code == 400
    assert not launched


def test_cancel_replacement_and_denial_keep_attempts_separate(desktop):
    client, _, _ = desktop
    old = browser_request()
    new = browser_request(nonce="3" * 32, key="4" * 32)
    for payload in (old, new):
        assert client.post(oauth.PREFIX, headers=ORIGIN, json=payload).status_code == 204
    assert client.request("DELETE", oauth.PREFIX, headers=ORIGIN, json={"key": old["key"]}).status_code == 204
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json={"nonce": old["nonce"], "denied": True}).status_code == 410
    assert client.request("DELETE", oauth.PREFIX, headers=ORIGIN, json={"key": new["key"]}).status_code == 204
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json={"nonce": new["nonce"], "denied": True}).status_code == 410
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=new).status_code == 204
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json={"nonce": new["nonce"], "denied": True}).status_code == 204
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json={"key": new["key"]}).json() == {"status": "denied"}


def test_expired_attempt_and_failed_browser_launch_clear_state(desktop, monkeypatch):
    client, relay, _ = desktop
    monkeypatch.setattr(oauth, "monotonic", lambda: 100)
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=browser_request()).status_code == 204
    monkeypatch.setattr(oauth, "monotonic", lambda: 100 + oauth.ATTEMPT_SECONDS)
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json={"nonce": NONCE, "code": "late"}).status_code == 410
    assert relay.attempt is None

    def fail(_url):
        raise OSError("Fixture browser is unavailable")

    relay.launch = fail
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=browser_request()).status_code == 503
    assert relay.attempt is None


def test_regular_chrome_launch_and_default_browser_fallback(tmp_path, monkeypatch):
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    called = []
    monkeypatch.setattr(oauth.subprocess, "Popen", lambda args, **_: called.append(args))
    monkeypatch.setattr(oauth.os, "startfile", called.append, raising=False)
    oauth.open_windows_browser(PROJECT)
    assert called == [[str(chrome), PROJECT]]
    chrome.unlink()
    oauth.open_windows_browser(PROJECT)
    assert called[-1] == PROJECT


def test_google_activates_only_after_its_code_is_delivered(desktop):
    client, relay, launches = desktop
    activations = []
    relay.google_launch = lambda origin, nonce: SimpleNamespace(
        browser_closed=lambda: False, return_to_app=lambda: activations.append((origin, nonce)),
    )
    payload = browser_request()
    completion = oauth.PREFIX + "/complete"
    key = {"key": KEY}
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=payload).status_code == 204
    assert not launches
    assert client.post(completion, headers=ORIGIN, json=key).status_code == 410
    result = {"nonce": NONCE, "code": "fixture-auth-code"}
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json=result).status_code == 204
    assert client.post(completion, headers=ORIGIN, json=key).status_code == 410
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json=key).json() == {
        "status": "ready", "code": result["code"],
    }
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json=result).status_code == 410
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json=key).status_code == 410
    assert client.post(completion, headers=ORIGIN, json={"key": NONCE}).status_code == 410
    assert client.post(completion, headers={"Origin": "https://elsewhere.example"}, json=key).status_code == 403
    assert activations == []
    assert client.post(completion, headers=ORIGIN, json=key).status_code == 204
    assert client.post(completion, headers=ORIGIN, json=key).status_code == 410
    assert activations == [(ADDRESS, NONCE)]


def test_closed_or_expired_google_attempt_cannot_activate(desktop, monkeypatch):
    client, relay, _ = desktop
    clock = 100
    monkeypatch.setattr(oauth, "monotonic", lambda: clock)
    tracked = SimpleNamespace(browser_closed=lambda: True, return_to_app=lambda: pytest.fail("Unexpected focus"))
    relay.google_launch = lambda *_: tracked
    key = {"key": KEY}
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=browser_request()).status_code == 204
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json=key).json() == {"status": "closed"}
    result = {"nonce": NONCE, "code": "late-code"}
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json=result).status_code == 410
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=browser_request()).status_code == 204
    assert client.post(oauth.CALLBACK, headers=ORIGIN, json=result).status_code == 204
    assert client.post(oauth.PREFIX + "/status", headers=ORIGIN, json=key).json()["status"] == "ready"
    clock += oauth.COMPLETION_SECONDS
    assert client.post(oauth.PREFIX + "/complete", headers=ORIGIN, json=key).status_code == 410


def test_google_window_tracks_new_chrome_and_returns_to_original(monkeypatch, tmp_path):
    app_window_ref = app_window.AppWindow(10, 11, ADDRESS)
    normal_browser = app_window.BrowserWindow(20, 21)
    sign_in_browser = app_window.BrowserWindow(30, 21)
    open_windows = {normal_browser}
    alive = {app_window_ref, normal_browser, sign_in_browser}
    focused = []
    calls = []
    chrome = tmp_path / "chrome.exe"

    def find(origin, *, exact):
        assert (origin, exact) == (ADDRESS, True)
        return app_window_ref

    def find_chrome(executable, *, caption):
        assert (executable, caption) == (chrome, "fixture")
        return set(open_windows)

    windows = SimpleNamespace(
        find=find, chrome_windows=find_chrome,
        owns=lambda window: window in alive, active=lambda: app_window_ref.handle,
        focus=lambda window, *, flash_on_failure: focused.append((window, flash_on_failure)),
    )
    monkeypatch.setattr(app_window, "Windows", lambda: windows)
    monkeypatch.setattr(oauth, "chrome_path", lambda: chrome)
    monkeypatch.setattr(oauth.subprocess, "Popen", lambda args, **_: calls.append(args))
    tracker = oauth.GoogleSignInWindows(ADDRESS, NONCE)
    assert calls == [[str(chrome), "--new-window", ADDRESS + oauth.PREFIX + "/launch/" + NONCE]]
    open_windows.add(sign_in_browser)
    assert not tracker.identify_browser("fixture") and focused == []
    open_windows.remove(normal_browser)
    assert tracker.identify_browser("fixture")
    assert not tracker.browser_closed()
    alive.remove(sign_in_browser)
    assert tracker.browser_closed()
    tracker.return_to_app()
    alive.remove(app_window_ref)
    tracker.return_to_app()
    assert focused == [(sign_in_browser, True), (app_window_ref, True)]


def test_google_launch_page_exposes_only_the_validated_url(desktop):
    client, relay, _ = desktop
    relay.google_launch = lambda *_: SimpleNamespace(
        identify_browser=lambda caption: caption == f"RampPilot Google sign-in {NONCE}",
    )
    path = oauth.PREFIX + "/launch/" + NONCE
    payload = browser_request()
    assert client.get(path).status_code == 410
    assert client.post(oauth.PREFIX, headers=ORIGIN, json=payload).status_code == 204
    launch_page = client.get(path)
    assert launch_page.status_code == 200
    assert f"<title>RampPilot Google sign-in {NONCE}</title>" in launch_page.text
    assert oauth.escape(payload["url"], quote=True) in launch_page.text
    assert KEY not in launch_page.text
    assert launch_page.headers["Referrer-Policy"] == "no-referrer"
    assert launch_page.headers["Cache-Control"] == "no-store"
    assert client.post(path).status_code == 403
    assert client.post(path, headers=ORIGIN).status_code == 204
