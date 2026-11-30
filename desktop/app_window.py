"""Find and activate the one RampPilot window in this Windows desktop session."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import subprocess
import time
from typing import NamedTuple

import psutil


class AppWindow(NamedTuple):
    handle: int
    pid: int
    origin: str


class BrowserWindow(NamedTuple):
    handle: int
    pid: int


class FlashInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("window", wintypes.HWND), ("flags", wintypes.DWORD),
                ("count", wintypes.UINT), ("timeout", wintypes.DWORD)]


TITLES = {"RampPilot · Operator Console", "Pusher · Operator Console"}
BROWSERS = ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")
LOCAL_APP = re.compile(r"--app=(http://127\.0\.0\.1:[0-9]{1,5})/?")


def browser_origin(executable: str, command: list[str]) -> str | None:
    if executable.lower() not in {"chrome.exe", "msedge.exe"}:
        return None
    if not any(
        arg.startswith("--user-data-dir=")
        and Path(arg.split("=", 1)[1]).name.lower() == "browser-profile"
        for arg in command[1:]
    ):
        return None
    for arg in command[1:]:
        match = LOCAL_APP.fullmatch(arg)
        if match:
            return match[1]
    return None


def winapi(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class Windows:
    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        window = wintypes.HWND
        boolean = wintypes.BOOL
        self.callback = ctypes.WINFUNCTYPE(boolean, window, wintypes.LPARAM)
        self.enumerate = winapi(user32, "EnumWindows", boolean, self.callback, wintypes.LPARAM)
        self.visible = winapi(user32, "IsWindowVisible", boolean, window)
        self.iconic = winapi(user32, "IsIconic", boolean, window)
        self.title = winapi(user32, "GetWindowTextW", ctypes.c_int, window, wintypes.LPWSTR, ctypes.c_int)
        self.class_name = winapi(user32, "GetClassNameW", ctypes.c_int, window, wintypes.LPWSTR, ctypes.c_int)
        self.process = winapi(user32, "GetWindowThreadProcessId", wintypes.DWORD, window, ctypes.POINTER(wintypes.DWORD))
        self.restore = winapi(user32, "ShowWindowAsync", boolean, window, ctypes.c_int)
        self.foreground = winapi(user32, "SetForegroundWindow", boolean, window)
        self.active = winapi(user32, "GetForegroundWindow", window)
        self.flash = winapi(user32, "FlashWindowEx", boolean, ctypes.POINTER(FlashInfo))

    def find(self, preferred_origin: str | None = None, *, exact: bool = False) -> AppWindow | None:
        found = None
        title = ctypes.create_unicode_buffer(160)

        @self.callback
        def inspect(handle, _):
            nonlocal found
            if not self.visible(handle) or not self.title(handle, title, len(title)):
                return True
            caption = title.value
            if caption not in TITLES and not caption.startswith(("127.0.0.1", "http://127.0.0.1:")):
                return True
            pid = wintypes.DWORD()
            self.process(handle, ctypes.byref(pid))
            try:
                process = psutil.Process(pid.value)
                origin = browser_origin(process.name(), process.cmdline())
            except psutil.Error:
                return True
            if origin and (caption in TITLES or caption in {
                "127.0.0.1", origin, origin + "/", origin.removeprefix("http://"),
            }):
                if preferred_origin is None or origin == preferred_origin:
                    found = AppWindow(handle, pid.value, origin)
                    return False
                if found is None and not exact:
                    found = AppWindow(handle, pid.value, origin)
            return True

        self.enumerate(inspect, 0)
        return found

    def chrome_windows(self, executable: Path, *, caption: str) -> set[BrowserWindow]:
        windows = set()
        name = ctypes.create_unicode_buffer(80)
        title = ctypes.create_unicode_buffer(160)
        checked = {}

        @self.callback
        def inspect(handle, _):
            if not self.visible(handle) or not self.class_name(handle, name, len(name)) or name.value != "Chrome_WidgetWin_1":
                return True
            if not self.title(handle, title, len(title)) or not (
                title.value == caption or title.value.startswith(caption + " - ")
            ):
                return True
            pid = wintypes.DWORD()
            self.process(handle, ctypes.byref(pid))
            if pid.value not in checked:
                try:
                    process = psutil.Process(pid.value)
                    checked[pid.value] = Path(process.exe()) == executable and not any(
                        arg.startswith(("--app=", "--app-id=", "--user-data-dir=")) for arg in process.cmdline()[1:]
                    )
                except psutil.Error:
                    checked[pid.value] = False
            if checked[pid.value]:
                windows.add(BrowserWindow(handle, pid.value))
            return True

        self.enumerate(inspect, 0)
        return windows

    def focus(self, window: AppWindow | BrowserWindow, *, flash_on_failure: bool = False) -> None:
        if self.iconic(window.handle):
            self.restore(window.handle, 9)  # SW_RESTORE
        if not self.foreground(window.handle) and flash_on_failure:
            self.flash(ctypes.byref(FlashInfo(ctypes.sizeof(FlashInfo), window.handle, 2, 3, 0)))  # FLASHW_TRAY

    def owns(self, window: AppWindow | BrowserWindow) -> bool:
        pid = wintypes.DWORD()
        self.process(window.handle, ctypes.byref(pid))
        return pid.value == window.pid

    def wait_until_closed(self, window: AppWindow) -> None:
        while self.owns(window):
            time.sleep(0.4)


@contextmanager
def window_launch_lock():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE
    create = winapi(kernel32, "CreateMutexW", handle, wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    wait = winapi(kernel32, "WaitForSingleObject", wintypes.DWORD, handle, wintypes.DWORD)
    release = winapi(kernel32, "ReleaseMutex", wintypes.BOOL, handle)
    close = winapi(kernel32, "CloseHandle", wintypes.BOOL, handle)
    mutex = create(None, False, "Local\\RampPilotAppWindowLaunch")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if wait(mutex, 25000) not in (0, 0x80):  # Acquired, including recovery after a crashed launcher.
            raise OSError("RampPilot is still opening. Try the shortcut again in a moment.")
        try:
            yield
        finally:
            release(mutex)
    finally:
        close(mutex)


def focus_existing_window(origin: str) -> bool:
    windows = Windows()
    existing = windows.find(origin)
    if existing is None:
        return False
    windows.focus(existing)
    return True


def start_browser(data: Path, origin: str) -> None:
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if not root:
            continue
        for relative in BROWSERS:
            browser = Path(root) / relative
            if browser.is_file():
                subprocess.Popen([str(browser), f"--app={origin}", f"--user-data-dir={data / 'browser-profile'}",
                                  "--no-first-run"], cwd=data)
                return
    raise OSError("The RampPilot window requires Chrome or Edge for Windows.")


def open_app_window(data: Path, origin: str, *, wait_until_closed: bool = False) -> None:
    windows = Windows()
    with window_launch_lock():
        window = windows.find(origin)
        if window is None:
            start_browser(data, origin)
            deadline = time.monotonic() + 18
            while window is None and time.monotonic() < deadline:
                time.sleep(0.15)
                window = windows.find(origin)
            if window is None:
                raise OSError("RampPilot's window did not open. Try the shortcut again.")
        else:
            windows.focus(window)
    if wait_until_closed and window.origin == origin:
        windows.wait_until_closed(window)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--focus-only", action="store_true")
    parser.add_argument("--wait", action="store_true")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--origin")
    args = parser.parse_args()
    if args.origin is None or (not args.focus_only and args.data is None):
        parser.error("--data and --origin are required to open the app")
    try:
        if args.focus_only:
            return 0 if focus_existing_window(args.origin) else 1
        open_app_window(args.data, args.origin, wait_until_closed=args.wait)
    except OSError as error:
        parser.exit(2, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
