"""Regression checks for the shared RampPilot Windows launcher."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import pytest

from desktop import app_window


def test_only_ramppilot_app_browser_processes_are_candidates():
    profile = Path("RampPilot") / "browser-profile"
    arguments = ["chrome.exe", "--app=http://127.0.0.1:3000", f"--user-data-dir={profile}"]
    assert app_window.browser_origin("chrome.exe", arguments) == "http://127.0.0.1:3000"
    assert app_window.browser_origin("msedge.exe", arguments) == "http://127.0.0.1:3000"
    assert app_window.browser_origin("other.exe", arguments) is None
    assert app_window.browser_origin("chrome.exe", arguments[:-1]) is None
    assert app_window.browser_origin("chrome.exe", ["chrome.exe", "http://127.0.0.1:3000", arguments[-1]]) is None
    assert app_window.browser_origin("chrome.exe", [*arguments[:2], "--user-data-dir=normal-profile"]) is None
    assert app_window.browser_origin("chrome.exe", [arguments[0], "--app=https://example.test", arguments[-1]]) is None


@pytest.fixture
def desktop(monkeypatch):
    class TestDesktop:
        window = None

        def __init__(self):
            self.opened = []
            self.focused = []
            self.waited = []

        def find(self, _origin):
            return self.window

        def focus(self, window):
            self.focused.append(window)

        def start(self, _data, origin):
            self.opened.append(origin)
            self.window = app_window.AppWindow(100 + len(self.opened), 123, origin)

        def wait_until_closed(self, window):
            self.waited.append(window)
            self.window = None

    windows = TestDesktop()
    lock = Lock()
    monkeypatch.setattr(app_window, "Windows", lambda: windows)
    monkeypatch.setattr(app_window, "window_launch_lock", lambda: lock)
    monkeypatch.setattr(app_window, "start_browser", windows.start)
    return windows


def test_concurrent_launches_with_different_ports_share_one_window(desktop, tmp_path):
    first = "http://127.0.0.1:3000"
    second = "http://127.0.0.1:43811"
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(app_window.open_app_window, tmp_path, port) for port in (first, second)]
        for job in jobs:
            job.result(timeout=3)
    assert len(desktop.opened) == 1
    assert desktop.focused == [desktop.window]
    assert app_window.focus_existing_window(second)
    assert desktop.focused == [desktop.window, desktop.window]


def test_a_closed_window_can_reopen(desktop, tmp_path):
    address = "http://127.0.0.1:3000"
    app_window.open_app_window(tmp_path, address, wait_until_closed=True)
    assert [window.handle for window in desktop.waited] == [101]
    assert desktop.window is None
    app_window.open_app_window(tmp_path, address)
    assert desktop.window.handle == 102
    assert desktop.opened == [address, address]


def test_focus_restores_a_minimized_window_without_resizing_an_open_one():
    windows = object.__new__(app_window.Windows)
    window = app_window.AppWindow(101, 123, "http://127.0.0.1:3000")
    events = []
    windows.iconic = lambda handle: handle == 101
    windows.restore = lambda handle, state: events.append(("restore", handle, state))
    windows.foreground = lambda handle: events.append(("focus", handle))
    windows.focus(window)
    windows.iconic = lambda _handle: False
    windows.focus(window)
    assert events == [("restore", 101, 9), ("focus", 101), ("focus", 101)]


def test_failed_foreground_request_flashes_only_the_target_taskbar_icon():
    windows = object.__new__(app_window.Windows)
    window = app_window.BrowserWindow(101, 123)
    flashes = []
    windows.iconic = lambda _handle: False
    windows.foreground = lambda _handle: False
    windows.flash = lambda info: flashes.append((info._obj.window, info._obj.flags, info._obj.count))
    windows.focus(window, flash_on_failure=True)
    assert flashes == [(101, 2, 3)]
