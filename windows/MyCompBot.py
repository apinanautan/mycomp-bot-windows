from __future__ import annotations

import ctypes
# Set Windows DPI awareness before importing tkinter or creating the first
# window. Otherwise Windows bitmap-scales the 16/32px window icons.
if hasattr(ctypes, "windll"):
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system-DPI-aware
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass
import ipaddress
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import queue
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
import uuid
import webbrowser
import winreg
import zlib
from urllib.parse import urlencode, urlsplit
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

import pystray
from PIL import Image, ImageDraw, ImageTk

if __package__:
    from . import app_update, remote_commander_presence, desktop_shortcut, tailscale_endpoint, plugin_setup_copy, tool_inventory, instruction_editor
else:
    import app_update
    import remote_commander_presence
    import desktop_shortcut
    import tailscale_endpoint
    import plugin_setup_copy
    import tool_inventory
    import instruction_editor


ROOT = Path(__file__).resolve().parent.parent
APP_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
APP_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "MyComp Bot"
CONFIG = APP_DATA / ".env"
ENGINE_LOG = APP_DATA / "engine.log"


def _last_engine_error() -> str:
    try:
        lines = [line.strip() for line in ENGINE_LOG.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
        return (lines[-1] if lines else "no output")[:160] + f" (see {ENGINE_LOG})"
    except OSError:
        return f"see {ENGINE_LOG}"


def _stop_orphan_engines(skip_pid: int | None) -> None:
    """Kill only leftover MyComp Bot engines (mycomp_bot_engine.server) that hold port 8645."""
    if os.name != "nt":
        return
    try:
        script = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | "
                  "Where-Object { $_.CommandLine -match 'mycomp_bot_engine\\.server' } | "
                  "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True, timeout=20,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass
RUNTIME = APP_DATA / "runtime"
COMMANDS, RESULTS = RUNTIME / "ui-commands", RUNTIME / "ui-results"
SHOW_WINDOW_REQUEST = RUNTIME / "show-window.request"
LOCAL_HEALTH = "http://127.0.0.1:8645/health"
TAILSCALE_EXE = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
TAILSCALE_HOST = ""
TAILSCALE_HTTPS_PORT = 443
TAILSCALE_PATH = "/"
TAILSCALE_PUBLIC_HEALTH = ""
TAILSCALE_AUTOFIX_INTERVAL = 60
TAILSCALE_REBIND_COOLDOWN = 300
REMOTE_COMMANDER_PACKAGE = "@wonderwhy-er/desktop-commander"
UI_AUTOMATION_HELPER = Path(__file__).resolve().with_name("UIAutomationBridge.ps1")
UI_AUTOMATION_HELPER_PY = Path(__file__).resolve().with_name("UIAutomationBridge.py")
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "MyComp Bot"
ISSUE_URL = "https://github.com/apinanautan/mycomp-bot-windows/issues/new?title=MyComp%20Bot%20error"
APP_ICON_PNG = ROOT / "windows" / "assets" / "mycomp-bot.png"
APP_ICON_ICO = ROOT / "windows" / "assets" / "mycomp-bot.ico"
_SINGLE_INSTANCE_MUTEX = None


def _refresh_existing_shortcut_icons() -> None:
    """Update the icon only on shortcuts pointing to this specific checkout."""
    if not APP_ICON_ICO.is_file():
        return
    try:
        result = desktop_shortcut.ensure_desktop_shortcut(ROOT)
        if result == "conflict":
            logging.getLogger(__name__).warning(
                "MyComp Bot desktop shortcut name is used by a different target; left unchanged"
            )
    except Exception as error:
        logging.getLogger(__name__).warning("Desktop shortcut creation failed: %s", error)
    try:
        import win32com.client
        shell = win32com.client.Dispatch("WScript.Shell")
        locations = [
            desktop_shortcut.windows_desktop_directory() / "MyComp Bot.lnk",
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" /
            "Start Menu" / "Programs" / "MyComp Bot.lnk",
        ]
        for path in locations:
            if not path.is_file():
                continue
            link = shell.CreateShortcut(str(path))
            if Path(link.TargetPath).resolve() != (ROOT / ".venv/Scripts/pythonw.exe").resolve():
                continue
            if str(ROOT / "windows/MyCompBot.py").casefold() not in str(link.Arguments).casefold():
                continue
            icon = f"{APP_ICON_ICO},0"
            current = str(link.IconLocation).split(",", 1)[0].replace("/", "\\").casefold()
            # Only migrate MyComp's own bundled icon. Never replace a
            # shortcut's independently chosen custom icon.
            is_managed = (
                current.endswith("\\windows\\assets\\mycomp-bot.ico")
                and "\\mycomp bot\\versions\\" in current
            )
            if link.IconLocation != icon and (not current or is_managed):
                link.IconLocation = icon
                link.Save()
    except Exception:
        # Shortcut updates are optional and must never prevent engine startup.
        pass


def _claim_single_instance(
    name: str = r"Local\MyCompBot.Windows.SingleInstance",
    request_path: Path = SHOW_WINDOW_REQUEST,
) -> bool:
    global _SINGLE_INSTANCE_MUTEX
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, True, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        request_path.parent.mkdir(parents=True, exist_ok=True)
        request_path.touch()
        return False
    _SINGLE_INSTANCE_MUTEX = handle
    request_path.unlink(missing_ok=True)
    return True


def _autostart_command() -> str:
    return subprocess.list2cmdline([
        str(ROOT / ".venv" / "Scripts" / "pythonw.exe"),
        str(Path(__file__).resolve()),
    ])


def _autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
            value, _ = winreg.QueryValueEx(key, AUTOSTART_NAME)
        return value == _autostart_command()
    except OSError:
        return False


def _set_autostart(enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, _autostart_command())
        else:
            try:
                winreg.DeleteValue(key, AUTOSTART_NAME)
            except FileNotFoundError:
                pass


def _autostart_browser_cdp() -> None:
    """Open (or reuse) MyComp Bot's own CDP Chrome at startup so browser tools work immediately."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("mycomp_cdp_autostart", ROOT / "capability_sources" / "browser_cdp.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.execute({"action": "launch"})
    except Exception:
        pass  # browser tools still auto-launch on first use


def _read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in CONFIG.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    except FileNotFoundError:
        pass
    return values


def _write_env(values: dict[str, str]) -> None:
    APP_DATA.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG.with_suffix(".tmp")
    lines = [f"{key}={value}" for key, value in sorted(values.items())]
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, CONFIG)


def _tailscale_command() -> str:
    return shutil.which("tailscale.exe") or str(TAILSCALE_EXE)


def _configure_tailscale_endpoint(public_base: str) -> None:
    global TAILSCALE_HOST, TAILSCALE_HTTPS_PORT, TAILSCALE_PATH, TAILSCALE_PUBLIC_HEALTH
    parsed = urlsplit(public_base)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".ts.net") or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Configure your Tailscale HTTPS domain before checking Funnel.")
    port = parsed.port or 443
    if port not in {443, 8443, 10000}:
        raise ValueError("Tailscale Funnel uses HTTPS ports 443, 8443, or 10000.")
    TAILSCALE_HOST = parsed.hostname
    TAILSCALE_HTTPS_PORT = port
    TAILSCALE_PATH = parsed.path.rstrip("/") or "/"
    TAILSCALE_PUBLIC_HEALTH = public_base.rstrip("/") + "/health"


def _public_funnel_ips() -> list[str]:
    query = urlencode({"name": TAILSCALE_HOST, "type": "A"})
    request = urllib.request.Request(
        f"https://cloudflare-dns.com/dns-query?{query}",
        headers={"accept": "application/dns-json"},
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        answers = json.load(response).get("Answer", [])
    addresses = []
    for answer in answers:
        if answer.get("type") != 1:
            continue
        try:
            address = ipaddress.ip_address(answer.get("data", ""))
        except ValueError:
            continue
        if address.version == 4 and address.is_global:
            addresses.append(str(address))
    if not addresses:
        raise RuntimeError("Public DNS returned no globally routable Funnel IPv4 address")
    return addresses


def _probe_public_funnel() -> str:
    curl = shutil.which("curl.exe") or "curl.exe"
    errors = []
    healthy_addresses = []
    for address in _public_funnel_ips():
        try:
            result = subprocess.run(
                [curl, "--silent", "--show-error", "--fail", "--max-time", "12", "--resolve",
                 f"{TAILSCALE_HOST}:{TAILSCALE_HTTPS_PORT}:{address}", TAILSCALE_PUBLIC_HEALTH],
                capture_output=True, text=True, timeout=15,
                creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
            )
            health = json.loads(result.stdout) if result.returncode == 0 else {}
            if health.get("status") == "ok" and health.get("service") == "mycomp-bot":
                healthy_addresses.append(address)
            else:
                detail = result.stderr.strip() or "unexpected health response"
                errors.append(f"{address}: {detail}")
        except Exception as error:
            errors.append(f"{address}: {error}")
    if errors:
        raise RuntimeError("Public Funnel probe failed on one or more IPs: " + "; ".join(errors))
    if not healthy_addresses:
        raise RuntimeError("Public Funnel probe failed: DNS returned no healthy IPs")
    return healthy_addresses[0]


def _funnel_route_is_mycomp(status: dict[str, object]) -> bool:
    web = status.get("Web", {})
    if not isinstance(web, dict):
        return False
    entry = web.get(f"{TAILSCALE_HOST}:{TAILSCALE_HTTPS_PORT}", {})
    handlers = entry.get("Handlers", {}) if isinstance(entry, dict) else {}
    route = handlers.get(TAILSCALE_PATH, {}) if isinstance(handlers, dict) else {}
    proxy = route.get("Proxy", "") if isinstance(route, dict) else ""
    return str(proxy).rstrip("/") == "http://127.0.0.1:8645"


def _repair_mycomp_funnel() -> None:
    tailscale = _tailscale_command()
    subprocess.run(
        [tailscale, "funnel", f"--https={TAILSCALE_HTTPS_PORT}",
         f"--set-path={TAILSCALE_PATH}", "off"],
        capture_output=True, text=True, timeout=15,
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    result = subprocess.run(
        [tailscale, "funnel", "--bg", "--yes", f"--https={TAILSCALE_HTTPS_PORT}",
         f"--set-path={TAILSCALE_PATH}", "http://127.0.0.1:8645/"],
        capture_output=True, text=True, timeout=20,
        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or f"tailscale exited {result.returncode}"
        raise RuntimeError("Could not restore only the MyComp /mycomp Funnel route: " + detail)


def _remote_commander_pid() -> int | None:
    """Select an actual local Node remote agent, never an npx wrapper."""
    pids = remote_commander_presence.remote_agent_pids()
    return pids[0] if pids else None



def _defaults() -> dict[str, str]:
    home = Path.home()
    return {
        "MYCOMP_ALLOWED_ROOTS": ",".join(str(home / name) for name in ("Documents", "Desktop", "Downloads")),
        "MYCOMP_SCHEMA_VERSION": "4",
        "MYCOMP_PERMISSION_LEVEL": "normal",
        "MYCOMP_AUTH_MODE": "oauth",
        "MYCOMP_PUBLIC_BASE_URL": "",
        "MYCOMP_TAILSCALE_AUTOFIX": "true",
        "MYCOMP_REMOTE_DESKTOP_COMMANDER_AUTOSTART": "true",
        "MYCOMP_OAUTH_REDIRECT_URIS": "",
        "MYCOMP_OWNER_CONSENT_TOKEN": secrets.token_urlsafe(32),
        "MYCOMP_ALLOW_SHELL": "true",
        "MYCOMP_ALLOWED_EXECUTABLES": r"C:\Windows\System32\cmd.exe,C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
        "MYCOMP_SHELL_PATH": r"C:\Windows\System32;C:\Windows;C:\Windows\System32\WindowsPowerShell\v1.0",
        "MYCOMP_SHELL_FOREGROUND_TIMEOUT_SECONDS": "120",
        "MYCOMP_SHELL_AUTO_WAIT_SECONDS": "5",
        "MYCOMP_BROWSER_CDP_ENABLED": "true",
        "MYCOMP_BROWSER_CDP_PORT": "9222",
    }


class WindowsInput:
    """Small, explicit user32 bridge; called only for commands from this app."""

    MOUSEEVENTF_MOVE = 0x0001
    MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
    MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
    MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)

    def cursor(self) -> dict[str, int]:
        point = wintypes.POINT()
        if not self.user32.GetCursorPos(ctypes.byref(point)):
            raise ctypes.WinError(ctypes.get_last_error())
        return {"x": point.x, "y": point.y}

    def move(self, x: float, y: float) -> dict[str, int]:
        if not self.user32.SetCursorPos(round(x), round(y)):
            raise ctypes.WinError(ctypes.get_last_error())
        return self.cursor()

    def mouse(self, flags: tuple[int, ...], x: float | None = None, y: float | None = None) -> dict[str, int]:
        if x is not None and y is not None:
            self.move(x, y)
        for flag in flags:
            self.user32.mouse_event(flag, 0, 0, 0, 0)
        return self.cursor()

    def scroll(self, vertical: int, horizontal: int) -> dict[str, int]:
        if vertical:
            self.user32.mouse_event(self.MOUSEEVENTF_WHEEL, 0, 0, int(vertical), 0)
        if horizontal:
            self.user32.mouse_event(self.MOUSEEVENTF_HWHEEL, 0, 0, int(horizontal), 0)
        return self.cursor()

    def type_text(self, text: str) -> dict[str, int]:
        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [
                ("uMsg", wintypes.DWORD),
                ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD),
            ]

        class INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("union",)
            _fields_ = [("type", wintypes.DWORD), ("union", INPUTUNION)]

        send_input = self.user32.SendInput
        send_input.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        send_input.restype = wintypes.UINT

        # Send UTF-16 code units one at a time. This is slower than one huge
        # SendInput array, but is reliable in modern WinUI/RichEdit controls.
        raw = text.encode("utf-16-le")
        units = [int.from_bytes(raw[index:index + 2], "little") for index in range(0, len(raw), 2)]
        for unit in units:
            events = (INPUT * 2)(
                INPUT(1, INPUTUNION(ki=KEYBDINPUT(0, unit, self.KEYEVENTF_UNICODE, 0, 0))),
                INPUT(1, INPUTUNION(ki=KEYBDINPUT(0, unit, self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP, 0, 0))),
            )
            sent = send_input(2, events, ctypes.sizeof(INPUT))
            if sent != 2:
                raise ctypes.WinError(ctypes.get_last_error())
            time.sleep(0.002)
        return {"characters": len(text), "utf16_units": len(units)}

    def key(self, key: str, modifiers: list[str]) -> dict[str, object]:
        codes = {
            "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
            "win": 0x5B, "windows": 0x5B, "meta": 0x5B,
            "enter": 0x0D, "return": 0x0D, "tab": 0x09,
            "escape": 0x1B, "esc": 0x1B, "space": 0x20,
            "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
            "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
            "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
            "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
            "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91,
            "printscreen": 0x2C, "pause": 0x13,
            "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
            "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77,
            "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
        }
        normalized = key.lower()
        code = codes.get(normalized, ord(key.upper()) if len(key) == 1 else None)
        if code is None:
            raise ValueError(f"unsupported Windows key: {key}")
        unknown = [item for item in modifiers if item.lower() not in codes]
        if unknown:
            raise ValueError(f"unsupported Windows modifier(s): {', '.join(unknown)}")
        held = [codes[item.lower()] for item in modifiers]
        for item in held:
            self.user32.keybd_event(item, 0, 0, 0)
            time.sleep(0.01)
        self.user32.keybd_event(code, 0, 0, 0)
        time.sleep(0.01)
        self.user32.keybd_event(code, 0, self.KEYEVENTF_KEYUP, 0)
        time.sleep(0.01)
        for item in reversed(held):
            self.user32.keybd_event(item, 0, self.KEYEVENTF_KEYUP, 0)
            time.sleep(0.01)
        return {"key": key, "modifiers": modifiers}

    def windows(self) -> list[dict[str, object]]:
        entries: list[dict[str, object]] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def callback(handle, _):
            if not self.user32.IsWindowVisible(handle):
                return True
            length = self.user32.GetWindowTextLengthW(handle)
            if not length:
                return True
            title = ctypes.create_unicode_buffer(length + 1)
            self.user32.GetWindowTextW(handle, title, len(title))
            rect = wintypes.RECT()
            self.user32.GetWindowRect(handle, ctypes.byref(rect))
            entries.append({"handle": int(handle), "title": title.value, "bounds": {"x": rect.left, "y": rect.top, "width": rect.right - rect.left, "height": rect.bottom - rect.top}})
            return len(entries) < 100
        self.user32.EnumWindows(callback_type(callback), 0)
        return entries


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class RGBQUAD(ctypes.Structure):
    _fields_ = [("rgbBlue", ctypes.c_ubyte), ("rgbGreen", ctypes.c_ubyte), ("rgbRed", ctypes.c_ubyte), ("rgbReserved", ctypes.c_ubyte)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", RGBQUAD * 1)]


class WindowsCapture:
    """Native Win32 virtual-desktop capture with a dependency-free PNG writer."""

    SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
    SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
    SRCCOPY, CAPTUREBLT, DIB_RGB_COLORS = 0x00CC0020, 0x40000000, 0

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self.user32.GetDC.argtypes = [wintypes.HWND]
        self.user32.GetDC.restype = wintypes.HDC
        self.user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        self.user32.ReleaseDC.restype = ctypes.c_int
        self.gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self.gdi32.CreateCompatibleDC.restype = wintypes.HDC
        self.gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        self.gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        self.gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        self.gdi32.SelectObject.restype = wintypes.HGDIOBJ
        self.gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        self.gdi32.BitBlt.restype = wintypes.BOOL
        self.gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(BITMAPINFO), wintypes.UINT]
        self.gdi32.GetDIBits.restype = ctypes.c_int
        self.gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        self.gdi32.DeleteObject.restype = wintypes.BOOL
        self.gdi32.DeleteDC.argtypes = [wintypes.HDC]
        self.gdi32.DeleteDC.restype = wintypes.BOOL

    def desktop_bounds(self) -> dict[str, int]:
        return {
            "x": self.user32.GetSystemMetrics(self.SM_XVIRTUALSCREEN),
            "y": self.user32.GetSystemMetrics(self.SM_YVIRTUALSCREEN),
            "width": self.user32.GetSystemMetrics(self.SM_CXVIRTUALSCREEN),
            "height": self.user32.GetSystemMetrics(self.SM_CYVIRTUALSCREEN),
        }

    @staticmethod
    def _png(width: int, height: int, bgrx: bytes) -> bytes:
        rows = bytearray((width * 4 + 1) * height)
        for row in range(height):
            source, target = row * width * 4, row * (width * 4 + 1)
            rows[target] = 0
            for column in range(width):
                source_offset, target_offset = source + column * 4, target + 1 + column * 4
                rows[target_offset] = bgrx[source_offset + 2]
                rows[target_offset + 1] = bgrx[source_offset + 1]
                rows[target_offset + 2] = bgrx[source_offset]
                rows[target_offset + 3] = 255
        def chunk(name: bytes, value: bytes) -> bytes:
            return struct.pack(">I", len(value)) + name + value + struct.pack(">I", zlib.crc32(name + value) & 0xFFFFFFFF)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, level=6)) + chunk(b"IEND", b"")

    def capture(self, region: dict[str, object] | None = None, format: str = "png",
                quality: int = 80, scale: float = 1.0) -> dict[str, object]:
        bounds = self.desktop_bounds()
        requested = region or bounds
        x, y = round(float(requested.get("x", bounds["x"]))), round(float(requested.get("y", bounds["y"])))
        width, height = round(float(requested.get("width", bounds["width"]))), round(float(requested.get("height", bounds["height"])))
        if width < 1 or height < 1 or width * height > 12_000_000:
            raise ValueError("capture region must be between 1 pixel and 12 million pixels")
        screen = self.user32.GetDC(0)
        memory = self.gdi32.CreateCompatibleDC(screen)
        bitmap = self.gdi32.CreateCompatibleBitmap(screen, width, height)
        if not screen or not memory or not bitmap:
            raise ctypes.WinError(ctypes.get_last_error())
        old_bitmap = self.gdi32.SelectObject(memory, bitmap)
        try:
            if not self.gdi32.BitBlt(memory, 0, 0, width, height, screen, x, y, self.SRCCOPY | self.CAPTUREBLT):
                raise ctypes.WinError(ctypes.get_last_error())
            info = BITMAPINFO()
            info.bmiHeader = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
            pixels = ctypes.create_string_buffer(width * height * 4)
            copied = self.gdi32.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(info), self.DIB_RGB_COLORS)
            if copied != height:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self.gdi32.SelectObject(memory, old_bitmap)
            self.gdi32.DeleteObject(bitmap)
            self.gdi32.DeleteDC(memory)
            self.user32.ReleaseDC(0, screen)
        self.directory.mkdir(parents=True, exist_ok=True)
        suffix = "jpg" if str(format).lower() in {"jpg", "jpeg"} else "png"
        path = self.directory / f"capture-{uuid.uuid4().hex}.{suffix}"
        payload = self._png(width, height, pixels.raw)
        clamped = max(0.1, min(float(scale or 1.0), 2.0))
        if suffix == "jpg" or clamped != 1.0:
            # JPEG plus an optional downscale keeps the encoded screenshot small
            # enough that returning it never floods the caller's context.
            with Image.open(io.BytesIO(payload)) as image:
                picture = image.convert("RGB")
                if clamped != 1.0:
                    picture = picture.resize((max(1, round(width * clamped)), max(1, round(height * clamped))), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                picture.save(buffer, "JPEG", quality=max(10, min(int(quality or 80), 95)), optimize=True)
                payload = buffer.getvalue()
        path.write_bytes(payload)
        return {"path": str(path), "width": width, "height": height, "bytes": len(payload),
                "format": suffix, "scale": clamped,
                "bounds": {"x": x, "y": y, "width": width, "height": height}, "backend": "win32-bitblt"}


class WindowsUIAutomation:
    """Runs UI Automation through the warm in-process bridge.

    The bridge module is imported once and kept resident so the UIA desktop, the
    window map and the element cache survive between MCP calls; the PowerShell
    helper remains the fallback when pywinauto is unavailable.
    """

    def __init__(self) -> None:
        self.module = None
        self.last_error = ""

    def _load(self):
        if self.module is not None:
            return self.module
        import importlib.util

        spec = importlib.util.spec_from_file_location("mycomp_uia_bridge", UI_AUTOMATION_HELPER_PY)
        if spec is None or spec.loader is None:
            raise RuntimeError("Windows UI Automation bridge is missing")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.module = module
        return module

    def preload(self) -> None:
        """Start the UIA warm-up during app startup.

        The first UIA window enumeration costs ~1.7 s of COM/pywinauto init. Doing
        it here means the first MCP call does not pay it, instead of making the
        first tool call look slow.
        """
        try:
            module = self._load()
        except Exception:
            return
        starter = getattr(module, "warm", None)
        if callable(starter):
            try:
                starter()
            except Exception:
                pass

    def _powershell(self, payload: dict[str, object]) -> dict[str, object]:
        if not UI_AUTOMATION_HELPER.is_file():
            raise RuntimeError("Windows UI Automation helper is missing")
        timeout = min(max(float(payload.get("timeout_seconds", 30)), 0.1), 120)
        process = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-File", str(UI_AUTOMATION_HELPER)],
            input=json.dumps(payload), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
        )
        try:
            response = json.loads(process.stdout)
        except json.JSONDecodeError as error:
            detail = process.stderr.strip() or process.stdout.strip() or "Windows UI Automation returned no JSON response"
            raise RuntimeError(detail) from error
        if process.returncode or not response.get("ok"):
            raise RuntimeError(str(response.get("error") or process.stderr.strip() or "Windows UI Automation failed"))
        result = response.get("result")
        if not isinstance(result, dict):
            raise RuntimeError("Windows UI Automation returned an invalid result")
        return result

    def execute(self, payload: dict[str, object]) -> dict[str, object]:
        backend = os.environ.get("MYCOMP_UIA_BACKEND", "auto").strip().lower()
        if backend != "powershell":
            try:
                module = self._load()
            except ImportError as error:
                if backend == "python":
                    raise RuntimeError(f"pywinauto is unavailable: {error}") from error
                self.last_error = str(error)
            else:
                return module.main(dict(payload))
        return self._powershell(payload)


class MyCompBot(tk.Tk):
    def _store_plugin_base_name(self) -> str:
        name = plugin_setup_copy.base_name(self.plugin_base_name.get())
        values = _read_env()
        if values.get("MYCOMP_PLUGIN_BASE_NAME") != name:
            values["MYCOMP_PLUGIN_BASE_NAME"] = name
            _write_env(values)
        self.plugin_base_name.set(name)
        return name

    def _save_plugin_base_name_click(self) -> None:
        try:
            name = self._store_plugin_base_name()
            self.plugin_copy_status.set(
                f"บันทึกชื่อหลัก {name} แล้ว (ยังไม่ได้เปลี่ยนชื่อปลั๊กอินใน ChatGPT)"
            )
        except (OSError, ValueError) as error:
            self.plugin_copy_status.set(f"บันทึกชื่อไม่ได้: {error}")

    def _copy_plugin_setup_field(self, kind: str) -> str | None:
        try:
            name = self._store_plugin_base_name()
            value = plugin_setup_copy.copy_value(kind, name, self.openai_tunnel.load())
            self.clipboard_clear()
            self.clipboard_append(value)
            self.update_idletasks()
            labels = {
                "tailscale_name": "ชื่อ Tailscale",
                "tunnel_name": "ชื่อ Tunnel",
                "tunnel_id": "Tunnel ID",
                "channel_name": "ชื่อ Channel (main)",
                "channel_id": "Channel ID",
            }
            self.plugin_copy_status.set(f"คัดลอก{labels[kind]}แล้ว")
            return value
        except (OSError, ValueError, KeyError) as error:
            self.plugin_copy_status.set(f"ยังคัดลอกไม่ได้: {error}")
            return None

    def _show_plugin_prompt(self, parent: tk.Misc, launch_chatgpt: bool = False) -> None:
        name = simpledialog.askstring(
            "ตั้งชื่อปลั๊กอิน",
            "ชื่อหลักปลั๊กอิน (เชื่อม Tailscale ด้วยตัวเองแล้ว):",
            initialvalue=self.plugin_base_name.get().strip() or "MyComp Bot",
            parent=parent,
        )
        if name is None:
            return  # Cancel: do not construct or copy any prompt.
        try:
            self.plugin_base_name.set(plugin_setup_copy.base_name(name))
            name = self._store_plugin_base_name()
        except (OSError, ValueError) as error:
            messagebox.showwarning("ชื่อปลั๊กอิน", str(error), parent=parent)
            return
        # Only the saved public base is passed; no API key, token or .env body.
        tailscale_base = _read_env().get("MYCOMP_PUBLIC_BASE_URL", "")
        try:
            prompt = self.openai_tunnel.plugin_prompt(name, tailscale_base)
        except (ValueError, OSError, TypeError, KeyError) as error:
            messagebox.showwarning(
                "ตั้งค่าปลั๊กอิน",
                f"กรุณาตรวจชื่อเครื่อง ชื่อปลั๊กอิน หรือค่าเชื่อมต่อที่บันทึกไว้\n{error}",
                parent=parent,
            )
            return
        viewer = tk.Toplevel(parent)
        viewer.title(f"พรอมต์ตั้งค่า MyComp Bot สำหรับ {socket.gethostname()}: {name.strip()}")
        viewer.geometry("820x570")
        viewer.columnconfigure(0, weight=1)
        viewer.rowconfigure(1, weight=1)
        instructions = (
            "ใช้ชื่อหลักที่กรอก: จัดชื่อเป็น [ชื่อหลัก] Tailscale / [ชื่อหลัก] Tunnel "
            "ตรวจ Tunnel ให้สำเร็จก่อน แล้วแบ่งจอเดียว ChatGPT ซ้าย / Chrome งานขวา "
            "(อย่าเปลี่ยนชื่อ Studio หรือแอปอื่น และอย่าใส่ API key ในแชท)"
        )
        ttk.Label(viewer, text=instructions, wraplength=770, justify="left").grid(
            row=0, column=0, columnspan=2, padx=12, pady=(12, 4), sticky="w"
        )
        text = tk.Text(viewer, wrap="word", font=("Segoe UI", 11))
        text.grid(row=1, column=0, padx=(12, 0), pady=8, sticky="nsew")
        scrollbar = ttk.Scrollbar(viewer, orient="vertical", command=text.yview)
        scrollbar.grid(row=1, column=1, sticky="ns", pady=8, padx=(0, 10))
        text.configure(yscrollcommand=scrollbar.set)
        text.insert("1.0", prompt)
        text.configure(state="disabled")

        def copy_prompt() -> None:
            viewer.clipboard_clear()
            viewer.clipboard_append(prompt)
            viewer.update_idletasks()

        actions = ttk.Frame(viewer)
        actions.grid(row=2, column=0, columnspan=2, padx=12, pady=(2, 12), sticky="e")
        ttk.Button(actions, text="คัดลอกพรอมต์ไปแชทเดิม", command=copy_prompt).pack(side="left", padx=5)
        ttk.Button(actions, text="คัดลอกชื่อ Tailscale", command=lambda: self._copy_plugin_setup_field("tailscale_name")).pack(side="left", padx=5)
        ttk.Button(actions, text="คัดลอกชื่อ Tunnel", command=lambda: self._copy_plugin_setup_field("tunnel_name")).pack(side="left", padx=5)
        ttk.Button(actions, text="คัดลอก Tunnel ID", command=lambda: self._copy_plugin_setup_field("tunnel_id")).pack(side="left", padx=5)
        # Keep the active ChatGPT conversation; never open a new chat/tab automatically.
        copy_prompt()

    def _openai_tunnel_settings(self):
        window = tk.Toplevel(self)
        window.title("OpenAI Tunnel")
        window.columnconfigure(1, weight=1)
        saved = self.openai_tunnel.load()
        tunnel_id = tk.StringVar(value=saved.get("tunnel_id", ""))
        key = tk.StringVar()
        enabled = tk.BooleanVar(value=saved.get("enabled", False))
        status = tk.StringVar(value=self.openai_tunnel.status())
        ttk.Label(window, text="Tunnel ID").grid(row=0, column=0, padx=12, pady=8, sticky="w")
        ttk.Entry(window, textvariable=tunnel_id, width=60).grid(row=0, column=1, padx=12, pady=8, sticky="ew")
        def paste_into(variable):
            try:
                variable.set(self.clipboard_get().strip())
            except tk.TclError:
                messagebox.showwarning("OpenAI Tunnel", "Clipboard is empty. Copy the value first.", parent=window)
        ttk.Button(window, text="📋 วาง", command=lambda: paste_into(tunnel_id)).grid(row=0, column=2, padx=(0, 6), pady=8)
        def copy_tunnel_id():
            self.clipboard_clear()
            self.clipboard_append(tunnel_id.get().strip())
            status.set("คัดลอก Tunnel ID แล้ว")
        ttk.Button(window, text="📄 คัดลอก", command=copy_tunnel_id).grid(row=0, column=3, padx=(0, 12), pady=8)
        ttk.Label(window, text="API key").grid(row=1, column=0, padx=12, pady=8, sticky="w")
        key_area = ttk.Frame(window)
        key_area.grid(row=1, column=1, padx=12, pady=8, sticky="ew")
        key_area.columnconfigure(0, weight=1)
        key_entry = ttk.Entry(key_area, textvariable=key, width=60, show="*")
        key_entry.grid(row=0, column=0, sticky="ew")
        # A visible green indicator, never the stored API key itself.
        # Check only whether an encrypted credential file exists.
        key_saved = self.openai_tunnel.secret.is_file()
        saved_key_label = tk.Label(
            key_area, text="✓ Saved API key", fg="#147d36", bg="white",
            font=("Segoe UI", 9, "bold"), cursor="xterm",
        )
        def update_saved_key_indicator(*_):
            if key_saved and not key.get():
                saved_key_label.place(relx=0.02, rely=0.5, anchor="w")
            else:
                saved_key_label.place_forget()
        key.trace_add("write", update_saved_key_indicator)
        saved_key_label.bind("<Button-1>", lambda event: key_entry.focus_set())
        update_saved_key_indicator()
        ttk.Button(window, text="📋 วาง", command=lambda: paste_into(key)).grid(row=1, column=2, padx=(0, 12), pady=8)
        # Show only a masked fingerprint so the user can confirm the right value; never the full key.
        check = tk.StringVar()
        check_label = tk.Label(window, textvariable=check, font=("Segoe UI", 9), anchor="w", justify="left")
        check_label.grid(row=6, column=0, columnspan=4, padx=12, pady=(4, 12), sticky="w")
        def saved_key_tail():
            try:
                from openai_tunnel import protect
                value = protect(self.openai_tunnel.secret.read_bytes(), decrypt=True).decode()
                return value[-4:]
            except Exception:
                return ""
        def update_check(*_):
            tid = tunnel_id.get().strip()
            tid_ok = bool(re.fullmatch(r"tunnel_[a-f0-9]{32}", tid))
            lines = [("✓ " if tid_ok else "✗ ") + "Tunnel ID: " + (tid[:13] + "…" + tid[-4:] if tid else "(ว่าง)")
                     + ("" if tid_ok else "  — ต้องขึ้นต้นด้วย tunnel_ และยาว 39 ตัว")]
            value = key.get().strip()
            if value:
                key_ok = bool(re.fullmatch(r"sk-[A-Za-z0-9_-]{20,}", value))
                lines.append(("✓ " if key_ok else "✗ ") + f"API key ใหม่: {value[:8]}…{value[-4:]}  ({len(value)} ตัวอักษร)"
                             + ("" if key_ok else "  — ต้องขึ้นต้นด้วย sk- และไม่มีช่องว่าง"))
            else:
                tail = saved_key_tail() if key_saved else ""
                lines.append(f"API key ที่บันทึกไว้: …{tail}" if tail else "API key: ยังไม่ได้ใส่")
            check.set(chr(10).join(lines))
            check_label.config(fg="#147d36" if all(line.startswith("✓") or line.startswith("API key ที่บันทึก") for line in lines) else "#b42318")
        tunnel_id.trace_add("write", update_check)
        key.trace_add("write", update_check)
        update_check()
        ttk.Checkbutton(window, text="Connect automatically while MyComp is running", variable=enabled).grid(row=2, column=0, columnspan=2, padx=12, pady=8)
        profile_name = tk.StringVar(value=self.openai_tunnel.active_profile_name or "")

        def save():
            nonlocal key_saved
            try:
                # The button promises connection. Saving-only is available
                # through "Save named ID/key" below this control.
                enabled.set(True)
                name = profile_name.get().strip()
                if name:
                    info = self.openai_tunnel.save_profile(name, tunnel_id.get(), key.get())
                    self.openai_tunnel.activate_profile(name)
                    key_saved = info["has_api_key"]
                elif self.openai_tunnel.active_profile_name:
                    raise ValueError("Select the active named profile before editing.")
                else:
                    self.openai_tunnel.save(tunnel_id.get(), key.get(), True)
                    key_saved = self.openai_tunnel.secret.is_file()
                key.set("")
                update_saved_key_indicator()
                update_check()
                self.openai_tunnel.tick()
                status.set(self.openai_tunnel.status())
            except (OSError, ValueError, KeyError) as error:
                messagebox.showerror(
                    "OpenAI Tunnel", "Could not save/activate profile: " + str(error),
                    parent=window,
                )
        ttk.Button(window, text="Save and connect", command=save).grid(row=3, column=0, padx=12, pady=8)
        ttk.Button(window, text="Test readiness", command=lambda: status.set(self.openai_tunnel.status())).grid(row=3, column=1, padx=12, pady=8)
        ttk.Label(window, textvariable=status, wraplength=650).grid(row=4, column=0, columnspan=2, padx=12, pady=8)
        ttk.Label(
            window,
            text="Save and connect starts the local Tunnel Client and main MCP connection. "
                 "The ChatGPT plugin must still be installed and authorized separately in the ChatGPT account/workspace. "
                 "The API key is encrypted for this Windows user.",
            wraplength=650,
        ).grid(row=5, column=0, columnspan=2, padx=12, pady=8)


    def _openai_tunnel_tick(self):
        if not self._closing:
            self.openai_tunnel.tick()
            self.after(5000, self._openai_tunnel_tick)

    def __init__(self) -> None:
        # A stable AppUserModelID makes Windows group the taskbar window under
        # MyComp Bot instead of showing the generic pythonw.exe application icon.
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "MyCompBot.Windows"
            )
        except (AttributeError, OSError):
            pass
        super().__init__()
        # Hide before building widgets so startup never opens a visible window.
        self.withdraw()
        if APP_ICON_ICO.is_file():
            self.iconbitmap(default=str(APP_ICON_ICO))
        if APP_ICON_PNG.is_file():
            # The original artwork remains 1024px; use native ICO frames at
            # Windows title-bar/taskbar dimensions instead of a bitmap upscale.
            self._window_icons = []
            with Image.open(APP_ICON_ICO if APP_ICON_ICO.is_file() else APP_ICON_PNG) as source:
                sizes = getattr(getattr(source, "ico", None), "sizes", lambda: set())()
                for size in (256, 64, 48, 32, 16):
                    if (size, size) in sizes:
                        icon = source.ico.getimage((size, size))
                    else:
                        icon = source.resize((size, size), Image.Resampling.LANCZOS)
                    self._window_icons.append(ImageTk.PhotoImage(icon.convert("RGBA")))
            self.iconphoto(True, *self._window_icons)
        self._native_window_icons: dict[int, int] = {}
        # The window is still withdrawn here. Tk creates/maps its native
        # toplevel wrapper when shown, so setting WM_SETICON before <Map>
        # does nothing (WM_GETICON returns zero and Windows draws a blurry
        # class-icon fallback). Apply native icons only after mapping.
        self.bind("<Map>", self._on_native_window_map, add="+")
        _refresh_existing_shortcut_icons()
        # The updater can retarget shortcuts after the new window starts.
        # Re-check the bundled icon once, after handoff completes.
        self.after(3000, _refresh_existing_shortcut_icons)
        if __package__:
            from .openai_tunnel import Tunnel
        else:
            from openai_tunnel import Tunnel
        self.openai_tunnel = Tunnel(APP_DATA)
        menu = tk.Menu(self)
        menu.add_command(label="OpenAI Tunnel", command=self._openai_tunnel_settings)
        self.config(menu=menu)
        self.after(5000, self._openai_tunnel_tick)
        self.title("MyComp Bot for Windows")
        self.geometry("720x610")
        self.minsize(620, 460)
        self.configure(background="#ffffff")
        style = ttk.Style(self)
        style.configure("MyComp.TFrame", background="#ffffff")
        style.configure("MyComp.TLabel", background="#ffffff", foreground="#263445", font=("Segoe UI", 9))
        style.configure("MyComp.Title.TLabel", background="#ffffff", foreground="#172434", font=("Segoe UI", 17, "bold"))
        style.configure("MyComp.TCheckbutton", background="#ffffff", foreground="#263445")
        style.configure("MyComp.TButton", font=("Segoe UI", 9), padding=(9, 5))
        style.configure("MyComp.TEntry", padding=5)
        style.configure("MyComp.TCombobox", padding=5)
        self.process: subprocess.Popen[str] | None = None
        self.tunnel: subprocess.Popen[str] | None = None
        self.tray_icon: pystray.Icon | None = None
        self.tunnel_queue: queue.Queue[str] = queue.Queue()
        self.tailscale_queue: queue.Queue[tuple[bool, bool, str]] = queue.Queue()
        self.connection_check_queue: queue.Queue[tuple[int, str, str, str]] = queue.Queue()
        self.connection_check_generation = 0
        self.connection_indicators: dict[str, tk.Label] = {}
        self.connection_checked_at = tk.StringVar(value="Check when window opens")
        self.tailscale_autofix = _read_env().get("MYCOMP_TAILSCALE_AUTOFIX", "true").lower() in {"1", "true", "yes", "on"}
        self.tailscale_busy = False
        self.next_tailscale_rebind = 0.0
        self.tailscale_status = tk.StringVar(value="Public connection: checking...")
        self.tailscale_discovery_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()
        logger = logging.getLogger("mycomp.tailscale")
        if not logger.handlers:
            APP_DATA.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(APP_DATA / "tailscale-autofix.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)
            logger.propagate = False
        self.tailscale_public_failures = 0
        self._tailscale_watchdog_stop = threading.Event()
        self.remote_commander_process: subprocess.Popen[str] | None = None
        self.remote_commander_log = None
        self.remote_commander_autostart = tk.BooleanVar(value=True)
        self.remote_commander_autostart_enabled = True
        self.remote_commander_pid: int | None = None
        self.remote_commander_status = tk.StringVar(value="Not started")
        self.remote_account_queue: queue.Queue[tuple[tuple[int, ...], remote_commander_presence.AccountHint]] = queue.Queue()
        self.remote_account_probe_pending = False
        self.remote_account_probe_next = 0.0
        self.update_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.update_busy = False
        self._update_automatic = False
        self._closing = False
        self.update_status = tk.StringVar(value=f"Version {APP_VERSION}")
        self.temporary_url: str | None = None
        self.input = WindowsInput()
        self.capture = WindowsCapture(RUNTIME / "screenshots")
        self.automation = WindowsUIAutomation()
        self.automation.preload()
        values = {**_defaults(), **_read_env()}
        if values.get("MYCOMP_BROWSER_CDP_ENABLED", "true").lower() in {"1", "true", "yes", "on"}:
            threading.Thread(target=_autostart_browser_cdp, daemon=True, name="cdp-autostart").start()
        self.owner_consent_token =values["MYCOMP_OWNER_CONSENT_TOKEN"] or secrets.token_urlsafe(32)
        self.remote_commander_autostart_enabled = (
            values["MYCOMP_REMOTE_DESKTOP_COMMANDER_AUTOSTART"].lower() in {"1", "true", "yes", "on"}
        )
        self.remote_commander_autostart.set(self.remote_commander_autostart_enabled)
        self.plugin_base_name = tk.StringVar(value=values.get("MYCOMP_PLUGIN_BASE_NAME", "MyComp Bot"))
        self.plugin_copy_status = tk.StringVar(value="คัดลอกชื่อไปสร้างปลั๊กอินเองได้; ไม่ต้องเปิดพรอมต์")
        self.domain = tk.StringVar(value=values["MYCOMP_PUBLIC_BASE_URL"])
        self.callback = tk.StringVar(value=values["MYCOMP_OAUTH_REDIRECT_URIS"])
        self.roots = tk.StringVar(value=values["MYCOMP_ALLOWED_ROOTS"])
        self.level = tk.StringVar(value=values["MYCOMP_PERMISSION_LEVEL"])
        self.autostart = tk.BooleanVar(value=_autostart_enabled())
        self.status = tk.StringVar(value="Stopped")
        self.endpoint = tk.StringVar(value="Configure your own public HTTPS domain or start a temporary tunnel.")
        self._build()
        self._refresh_endpoint()
        for directory in (COMMANDS, RESULTS):
            directory.mkdir(parents=True, exist_ok=True)
        self.after(0, self._start)
        if self.remote_commander_autostart.get():
            self.after(1500, lambda: self._start_remote_commander(manual=False))
        # Never start a temporary Cloudflare tunnel simply because an install
        # is missing the Tailscale URL; auto-detect the actual machine instead.
        self.after(250, self._start_tailscale_discovery)
        self.after(200, self._poll)
        # Check GitHub once per launch without delaying the desktop or engine.
        self.after(1200, self._request_startup_update)
        threading.Thread(target=self._autofix_watchdog_loop, daemon=True, name="mycomp-tailscale-watchdog").start()
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self._setup_tray()

    def _build(self) -> None:
        # Compact white settings panel with scrolling: all controls remain accessible
        # on smaller screens without forcing an oversized 780px-high window.
        container = ttk.Frame(self, style="MyComp.TFrame")
        container.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)
        healthbar = ttk.Frame(container, style="MyComp.TFrame", padding=(16, 10))
        healthbar.grid(row=0, column=0, columnspan=2, sticky="ew")
        for column, (name, title) in enumerate(
            (("tailscale", "Tailscale HTTPS"), ("tunnel", "OpenAI Tunnel"), ("desktop", "Remote Desktop"))
        ):
            healthbar.columnconfigure(column, weight=1)
            ttk.Label(healthbar, text=title, style="MyComp.TLabel").grid(
                row=0, column=column, sticky="w", padx=(0, 8)
            )
            indicator = tk.Label(
                healthbar, text="● Not checked", anchor="w", fg="#64748b",
                bg="#ffffff", font=("Segoe UI", 9), width=22,
            )
            indicator.grid(row=1, column=column, sticky="w", padx=(0, 8))
            self.connection_indicators[name] = indicator
        ttk.Button(
            healthbar, text="Check now", command=self._refresh_connection_status,
            style="MyComp.TButton",
        ).grid(row=0, column=3, rowspan=2, sticky="e", padx=(4, 0))
        ttk.Label(healthbar, text="ชื่อหลัก", style="MyComp.TLabel").grid(
            row=3, column=0, sticky="w", pady=(7, 0)
        )
        ttk.Entry(healthbar, textvariable=self.plugin_base_name).grid(
            row=3, column=1, columnspan=2, sticky="ew", padx=(5, 5), pady=(7, 0)
        )
        ttk.Button(
            healthbar, text="บันทึกชื่อ",
            command=self._save_plugin_base_name_click,
            style="MyComp.TButton",
        ).grid(row=3, column=3, sticky="e", pady=(7, 0))
        copy_bar = ttk.Frame(healthbar)
        copy_bar.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(8, 2))
        quick_actions = (
            ("คัดลอกชื่อ Tailscale", "tailscale_name"),
            ("คัดลอกชื่อ Tunnel", "tunnel_name"),
            ("คัดลอก Tunnel ID", "tunnel_id"),
            ("คัดลอก Channel main", "channel_name"),
            ("Channel ID (ถ้ามี)", "channel_id"),
        )
        for index, (label, kind) in enumerate(quick_actions):
            ttk.Button(
                copy_bar, text=label,
                command=lambda selected=kind: self._copy_plugin_setup_field(selected),
            ).grid(row=index // 3, column=index % 3, padx=(0, 5),
                   pady=(0, 4), sticky="ew")
        for index in range(3):
            copy_bar.columnconfigure(index, weight=1)
        ttk.Label(
            healthbar, textvariable=self.plugin_copy_status,
            style="MyComp.TLabel",
        ).grid(row=5, column=0, columnspan=4, sticky="w")
        ttk.Button(
            healthbar, text="สร้างพรอมต์ตั้งค่า MyComp Bot",
            command=lambda: self._show_plugin_prompt(self, launch_chatgpt=False),
            style="MyComp.TButton",
        ).grid(row=6, column=0, columnspan=4, sticky="ew", pady=(9, 0))
        ttk.Button(
            healthbar, text="Tools / MCP", command=self._show_tool_inventory,
            style="MyComp.TButton",
        ).grid(row=7, column=0, columnspan=2, sticky="ew", padx=(0,4), pady=(6, 0))
        ttk.Button(
            healthbar, text="Instructions", command=self._show_instructions,
            style="MyComp.TButton",
        ).grid(row=7, column=2, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Label(
            healthbar, textvariable=self.connection_checked_at, style="MyComp.TLabel",
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(5, 0))
        canvas = tk.Canvas(container, background="#ffffff", highlightthickness=0, borderwidth=0)
        canvas.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        frame = ttk.Frame(canvas, padding=(22, 20), style="MyComp.TFrame")
        frame.columnconfigure(1, weight=1)
        content = canvas.create_window((0, 0), window=frame, anchor="nw")
        frame.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(content, width=event.width))
        def _scroll(event):
            canvas.yview_scroll(-int(event.delta / 120), "units")
        canvas.bind("<Enter>", lambda event: canvas.bind_all("<MouseWheel>", _scroll))
        canvas.bind("<Leave>", lambda event: canvas.unbind_all("<MouseWheel>"))
        ttk.Label(frame, text="MyComp Bot", style="MyComp.Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, text="Desktop connection & automation settings", style="MyComp.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 16))
        for row, label, variable in ((2, "Your public HTTPS domain", self.domain), (3, "Your ChatGPT callback URI", self.callback), (4, "Allowed folders (comma separated)", self.roots)):
            ttk.Label(frame, style="MyComp.TLabel", text=label).grid(row=row, column=0, sticky="w", pady=5)
            ttk.Entry(frame, style="MyComp.TEntry", textvariable=variable).grid(row=row, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=5)
        ttk.Label(frame, style="MyComp.TLabel", text="Permission profile").grid(row=5, column=0, sticky="w", pady=5)
        ttk.Combobox(frame, style="MyComp.TCombobox", textvariable=self.level, values=("normal", "elevated", "full"), state="readonly").grid(row=5, column=1, sticky="w", padx=(12, 0), pady=5)
        ttk.Button(frame, style="MyComp.TButton", text="Save & Restart", command=self._save_restart).grid(row=5, column=2, sticky="e", pady=5)
        ttk.Separator(frame).grid(row=6, column=0, columnspan=3, sticky="ew", pady=14)
        ttk.Label(frame, style="MyComp.TLabel", text="Local service").grid(row=7, column=0, sticky="w")
        ttk.Label(frame, style="MyComp.TLabel", textvariable=self.status).grid(row=7, column=1, sticky="w", padx=(12, 0))
        ttk.Button(frame, style="MyComp.TButton", text="Start", command=self._start).grid(row=7, column=2, sticky="e")
        ttk.Button(frame, style="MyComp.TButton", text="Stop", command=self._stop).grid(row=8, column=2, sticky="e", pady=(6, 0))
        ttk.Label(frame, style="MyComp.TLabel", text="MCP endpoint").grid(row=9, column=0, sticky="nw", pady=(14, 0))
        ttk.Label(frame, style="MyComp.TLabel", textvariable=self.endpoint, wraplength=470).grid(row=9, column=1, sticky="w", padx=(12, 0), pady=(14, 0))
        ttk.Button(frame, style="MyComp.TButton", text="Copy", command=self._copy_endpoint).grid(row=9, column=2, sticky="e", pady=(14, 0))
        ttk.Button(frame, style="MyComp.TButton", text="Start Free Temporary Tunnel", command=self._start_tunnel).grid(row=10, column=1, sticky="w", pady=(12, 0))
        ttk.Button(frame, style="MyComp.TButton", text="Stop Tunnel", command=self._stop_tunnel).grid(row=10, column=2, sticky="e", pady=(12, 0))
        ttk.Button(frame, style="MyComp.TButton", text="Copy Owner Consent Code", command=self._copy_owner_consent_code).grid(row=11, column=2, sticky="e", pady=(12, 0))
        ttk.Checkbutton(frame, style="MyComp.TCheckbutton", text="Start MyComp Bot automatically when I sign in to Windows", variable=self.autostart, command=self._toggle_autostart).grid(row=12, column=0, columnspan=3, sticky="w", pady=(18, 0))
        ttk.Checkbutton(frame, style="MyComp.TCheckbutton", text="Start Remote Desktop Commander automatically with MyComp Bot", variable=self.remote_commander_autostart, command=self._toggle_remote_commander_autostart).grid(row=13, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(frame, style="MyComp.TLabel", text="Remote Desktop Commander").grid(row=14, column=0, sticky="w", pady=(10, 0))
        ttk.Button(
            frame, text="Start / Check Remote",
            command=lambda: self._start_remote_commander(manual=True),
            style="MyComp.TButton",
        ).grid(row=14, column=1, sticky="w", pady=(10, 0), padx=(12, 0))
        ttk.Label(
            frame, style="MyComp.TLabel", textvariable=self.remote_commander_status,
        ).grid(row=14, column=2, sticky="e", pady=(10, 0), padx=(6, 0))

        remote_panel = tk.Frame(
            frame, bg="#f4f8fc", highlightbackground="#e1eaf1", highlightthickness=1,
            padx=12, pady=9,
        )
        remote_panel.grid(row=15, column=0, columnspan=3, sticky="ew", pady=(9, 4))
        remote_panel.columnconfigure(0, weight=1)
        self.remote_agent_badge = tk.Label(
            remote_panel, text="● Checking local remote agents...", anchor="w",
            bg="#f4f8fc", fg="#64748b", font=("Segoe UI", 9, "bold"),
        )
        self.remote_agent_badge.grid(row=0, column=0, sticky="w")
        self.remote_account_badge = tk.Label(
            remote_panel, text="● Checking locally saved account...", anchor="w",
            bg="#f4f8fc", fg="#64748b", font=("Segoe UI", 9),
        )
        self.remote_account_badge.grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.remote_account_note = tk.Label(
            remote_panel,
            text="Green = local agent running. Account alias = saved device session, "
                 "not proof both ChatGPT accounts can connect.",
            anchor="w", justify="left", wraplength=630,
            bg="#f4f8fc", fg="#64748b", font=("Segoe UI", 8),
        )
        self.remote_account_note.grid(row=2, column=0, sticky="ew", pady=(4, 0))

        ttk.Button(frame, style="MyComp.TButton", text="Check Updates", command=self._request_update).grid(row=17, column=1, sticky="w", pady=(10, 0))
        ttk.Button(frame, style="MyComp.TButton", text="Repair Tailscale now", command=lambda: self._request_tailscale_check(manual=True)).grid(row=17, column=2, sticky="e", pady=(10, 0))
        ttk.Label(frame, style="MyComp.TLabel", textvariable=self.update_status, wraplength=600).grid(row=18, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(frame, style="MyComp.TLabel", text="Mouse/keyboard actions require Elevated. Accessibility uses Windows UI Automation; screen capture uses native Win32 capture. OCR uses RapidOCR with ONNX Runtime. Tailscale provides the public HTTPS connection.", wraplength=700).grid(row=19, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Label(frame, style="MyComp.TLabel", textvariable=self.tailscale_status, wraplength=700).grid(row=20, column=0, columnspan=3, sticky="w", pady=(8, 0))

    def _show_instructions(self) -> None:
        instruction_editor.show(self, APP_DATA)

    def _show_tool_inventory(self) -> None:
        def get_pid():
            process = self.process
            return process.pid if process is not None and process.poll() is None else None
        tool_inventory.show(self, ROOT, APP_DATA, get_pid)

    def _request_startup_update(self) -> None:
        """Run a quiet release check every time the desktop application starts."""
        self._request_update(automatic=True)

    def _request_update(self, *, automatic: bool = False, preview: bool = False) -> None:
        if self.update_busy or getattr(self, "_closing", False):
            return
        self._update_automatic = automatic
        self._update_preview = bool(preview and not automatic)
        self._update_manual_both = not automatic and not preview
        self.update_busy = True
        self.update_status.set("Checking Stable and Preview releases..." if self._update_manual_both else
                               "Checking Preview releases..." if self._update_preview else "Checking stable releases...")
        threading.Thread(target=self._check_update_worker, daemon=True, name="mycomp-update-check").start()

    def _check_update_worker(self) -> None:
        try:
            preview = self.__dict__.get("_update_preview", False)
            automatic = self.__dict__.get("_update_automatic", False)
            if automatic:
                release = app_update.latest_release()
            elif preview:
                release = app_update.latest_preview_release()
            elif self.__dict__.get("_update_manual_both", False):
                release = app_update.latest_manual_release()
            else:
                release = app_update.latest_release()
            newest = app_update.version_tuple(release["tag"])
            installed = app_update.version_tuple(APP_VERSION)
            if newest == installed and (ROOT / ".git").is_dir():
                # Even without a newer release, move a source checkout into a
                # managed app install so future one-click updates work safely.
                self.update_queue.put(("migrate", release))
            elif newest <= installed:
                self.update_queue.put(("current", release["tag"]))
            else:
                # A dirty source checkout is never an update destination. The
                # external updater installs the release into a managed app copy.
                self.update_queue.put(("available", release))
        except Exception as error:
            self.update_queue.put(("error", str(error)))

    def _prepare_update_worker(self, release: dict[str, str]) -> None:
        try:
            source = app_update.prepare_update(release, APP_DATA / "updates")
            self.update_queue.put(("ready", source))
        except Exception as error:
            self.update_queue.put(("error", str(error)))

    def _process_update_events(self) -> None:
        try:
            while True:
                event, value = self.update_queue.get_nowait()
                if event == "current":
                    self.update_busy = False
                    self.update_status.set(f"Version {APP_VERSION} — up to date")
                    if not getattr(self, "_update_automatic", False):
                        messagebox.showinfo("MyComp Bot update", f"MyComp Bot {APP_VERSION} is up to date.")
                elif event in ("available", "migrate"):
                    same_release = event == "migrate"
                    if value.get("channel") == "preview" and getattr(self, "_update_automatic", False):
                        self.update_busy = False
                        self.update_status.set("Preview requires a manual update")
                        continue
                    if getattr(self, "_update_automatic", False):
                        # A developer checkout is never silently replaced.
                        managed = (
                            (ROOT / ".mycomp-install-complete").is_file()
                            and ROOT.parent.name == "versions"
                            and ROOT.parent.parent.resolve() == APP_DATA.resolve()
                        )
                        if not same_release and managed:
                            self.update_status.set(f"Downloading {value['tag']} automatically...")
                            threading.Thread(
                                target=self._prepare_update_worker, args=(value,), daemon=True,
                                name="mycomp-auto-update-download",
                            ).start()
                        else:
                            self.update_busy = False
                            self.update_status.set(
                                f"Version {APP_VERSION} — {value['tag']} available; manual install required"
                            )
                        continue
                    prompt = (
                        f"MyComp Bot {value['tag']} is already the latest release.\n\n"
                        "Install a separate managed app copy now? Future updates will "
                        "work without touching this Git checkout."
                        if same_release else f"Install {value['tag']} ({'Preview' if value.get('channel') == 'preview' else 'Stable'})?"
                    )
                    prompt += ("\n\nMyComp Bot will download the release, create a separate "
                               "managed app copy, then close and reopen the app. Your Git "
                               "checkout and local changes will not be overwritten. "
                               "Existing user settings are kept.")
                    prompt += "\n\nSave your current work and finish active jobs before continuing."
                    if value.get("channel") == "preview":
                        prompt += "\n\nThis is an opt-in Preview release, not fully production-tested. Stable automatic updates remain unchanged."
                    if messagebox.askyesno("MyComp Bot update", prompt):
                        self.update_status.set(f"Downloading {value['tag']}...")
                        threading.Thread(target=self._prepare_update_worker, args=(value,), daemon=True).start()
                    else:
                        self.update_busy = False
                        self.update_status.set(f"Version {APP_VERSION} — {value['tag']} available")
                elif event == "ready":
                    try:
                        helper = APP_DATA / "updates" / f"apply-{uuid.uuid4().hex}.py"
                        shutil.copy2(Path(app_update.__file__), helper)
                        subprocess.Popen([
                            str(getattr(sys, "_base_executable", sys.executable)), str(helper),
                            "--root", str(ROOT), "--source", str(value),
                            "--parent-pid", str(os.getpid()), "--log", str(APP_DATA / "update.log"),
                        ], cwd=str(APP_DATA), creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
                        self._quit()
                        return
                    except Exception as error:
                        self.update_queue.put(("error", str(error)))
                elif event == "error":
                    self.update_busy = False
                    self.update_status.set(f"Update failed: {value}")
                    if not getattr(self, "_update_automatic", False):
                        messagebox.showerror("MyComp Bot update", str(value))
        except queue.Empty:
            pass

    def _toggle_remote_commander_autostart(self, enabled: bool | None = None) -> None:
        if enabled is None:
            enabled = bool(self.remote_commander_autostart.get())
        self.remote_commander_autostart_enabled = enabled
        self.remote_commander_autostart.set(enabled)
        values = _read_env()
        values["MYCOMP_REMOTE_DESKTOP_COMMANDER_AUTOSTART"] = "true" if enabled else "false"
        _write_env(values)
        if self.tray_icon is not None:
            self.tray_icon.update_menu()
        if enabled:
            self._start_remote_commander(manual=False)

    def _start_remote_commander(self, manual: bool = False) -> None:
        if self.remote_commander_process and self.remote_commander_process.poll() is None:
            self.remote_commander_pid = self.remote_commander_process.pid
            self.remote_commander_status.set(f"Running (PID {self.remote_commander_pid})")
            return
        try:
            existing_pid = _remote_commander_pid()
            if existing_pid is not None:
                self.remote_commander_pid = existing_pid
                self.remote_commander_status.set(f"Already running (PID {existing_pid})")
                return
            npx = shutil.which("npx.cmd") or shutil.which("npx")
            if not npx:
                raise RuntimeError("npx was not found. Install Node.js or add npx to PATH.")
            APP_DATA.mkdir(parents=True, exist_ok=True)
            self.remote_commander_log = (APP_DATA / "remote-desktop-commander.log").open("a", encoding="utf-8")
            arguments = ["-y", f"{REMOTE_COMMANDER_PACKAGE}@latest", "remote"]
            if npx.lower().endswith((".cmd", ".bat")) and os.name == "nt":
                command = f'call {subprocess.list2cmdline([npx])} {subprocess.list2cmdline(arguments)}'
                process = subprocess.Popen(
                    command, cwd=str(Path.home()), env=os.environ.copy(), shell=True,
                    stdin=subprocess.DEVNULL, stdout=self.remote_commander_log,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
            else:
                process = subprocess.Popen(
                    [npx, *arguments], cwd=str(Path.home()), env=os.environ.copy(),
                    stdin=subprocess.DEVNULL, stdout=self.remote_commander_log,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
            self.remote_commander_process = process
            self.remote_commander_pid = process.pid
            self.remote_commander_status.set(f"Starting (PID {process.pid}); log: {APP_DATA / 'remote-desktop-commander.log'}")
        except Exception as error:
            if self.remote_commander_log is not None:
                self.remote_commander_log.close()
                self.remote_commander_log = None
            self.remote_commander_status.set(f"Could not start: {error}")
            if manual:
                messagebox.showerror("Remote Desktop Commander", f"Could not start Remote Desktop Commander:\n{error}")

    def _values(self) -> dict[str, str]:
        return {**_defaults(), **_read_env(), "MYCOMP_OWNER_CONSENT_TOKEN": self.owner_consent_token, "MYCOMP_PUBLIC_BASE_URL": self.domain.get().strip(), "MYCOMP_OAUTH_REDIRECT_URIS": self.callback.get().strip(), "MYCOMP_ALLOWED_ROOTS": self.roots.get().strip(), "MYCOMP_PERMISSION_LEVEL": self.level.get(), "MYCOMP_UI_CAPABILITY": "windows_ui"}

    def _save_restart(self) -> None:
        _write_env(self._values()); self._refresh_endpoint()
        if self.process and self.process.poll() is None:
            self._stop(); self._start()

    def _toggle_autostart(self) -> None:
        try:
            _set_autostart(self.autostart.get())
        except OSError as exc:
            self.autostart.set(_autostart_enabled())
            messagebox.showerror("Windows startup", f"Could not update Windows startup: {exc}")

    def _engine_env(self) -> dict[str, str]:
        values = self._values()
        values["MYCOMP_AUTH_MODE"] = "oauth"
        if self.temporary_url:
            values["MYCOMP_PUBLIC_BASE_URL"] = self.temporary_url
        return {**os.environ, **values, "PYTHONPATH": str(ROOT / "src"), "MYCOMP_DATA_DIR": str(APP_DATA), "MYCOMP_CONFIG_DIR": str(APP_DATA), "MYCOMP_CAPABILITY_DIR": str(APP_DATA / "capabilities"), "MYCOMP_MAINTAINED_CAPABILITIES_DIR": str(ROOT / "capability_sources"), "MYCOMP_UI_CAPABILITY": "windows_ui"}

    def _start(self) -> None:
        if self.process and self.process.poll() is None:
            return
        executable = ROOT / ".venv" / "Scripts" / "python.exe"
        if not executable.exists():
            messagebox.showerror("Setup required", "Run windows\\Run MyComp Bot.ps1 first.")
            return
        _stop_orphan_engines(skip_pid=None)
        APP_DATA.mkdir(parents=True, exist_ok=True)
        log = open(ENGINE_LOG, "a", encoding="utf-8", errors="replace")
        log.write("\n--- engine start " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n"); log.flush()
        self.process = subprocess.Popen([str(executable), "-B", "-m", "mycomp_bot_engine.server"], cwd=ROOT, env=self._engine_env(), text=True, stdout=log, stderr=log, creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW))
        log.close()
        self.status.set("Starting…")

    def _stop(self) -> None:
        if self.process and self.process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill.exe", "/PID", str(self.process.pid), "/T", "/F"],
                               capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                self.process.terminate()
            try: self.process.wait(timeout=5)
            except subprocess.TimeoutExpired: self.process.kill()
        self.process = None; self.status.set("Stopped")

    def _refresh_endpoint(self) -> None:
        origin = self.temporary_url or self.domain.get().strip()
        self.endpoint.set(
            f"{origin.rstrip('/')}/mcp" if origin
            else "Discovering Tailscale public MCP URL..."
        )

    def _start_tailscale_discovery(self) -> None:
        configured = self.domain.get().strip()
        threading.Thread(
            target=self._tailscale_discovery_worker,
            args=(configured,),
            daemon=True,
            name="mycomp-tailscale-url-discovery",
        ).start()

    def _tailscale_discovery_worker(self, configured: str) -> None:
        try:
            url, note = tailscale_endpoint.read_current_url(
                _tailscale_command(), configured=configured
            )
            self.tailscale_discovery_queue.put((configured, url, note))
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
            self.tailscale_discovery_queue.put((configured, "", str(error)))

    def _accept_tailscale_discovery(self, configured: str, url: str, note: str) -> None:
        # Don't overwrite user edits made while the background query ran.
        if self.domain.get().strip() != configured:
            return
        if not url:
            self.tailscale_status.set("Tailscale auto-discovery unavailable: " + note)
            return
        if url != configured:
            self.domain.set(url)
            values = _read_env()
            values["MYCOMP_PUBLIC_BASE_URL"] = url
            _write_env(values)
            # OAuth issuer/resource metadata is constructed at Engine startup;
            # apply a newly discovered base URL to the running Engine exactly
            # once, otherwise the GUI URL and OAuth response would disagree.
            if self.process is not None and self.process.poll() is None:
                self._stop()
                self._start()
        self._refresh_endpoint()
        if "Custom public HTTPS URL retained" in note:
            self.tailscale_status.set(note)
            return
        self.tailscale_status.set(
            "Tailscale MCP URL detected: " + self.endpoint.get()
            + " | Verifying public Funnel, not yet connected..."
        )
        # After local engine startup, check the exact owned route and public
        # health asynchronously; never mark an unverified URL as connected.
        self.after(2800, lambda: self._request_tailscale_check(manual=False))

    def _copy_endpoint(self) -> None:
        text = self.endpoint.get()
        if text.startswith("http"):
            self.clipboard_clear(); self.clipboard_append(text); self.update()
            return
        messagebox.showinfo("Set up a public MCP URL first", "ChatGPT can only reach a public HTTPS endpoint. Enter your public HTTPS domain or start a Free Temporary Tunnel, then copy the /mcp URL.")

    def _open_chatgpt_plugins(self) -> None:
        self._copy_endpoint()
        if self.endpoint.get().startswith("http"):
            webbrowser.open("https://chatgpt.com/plugins")

    def _copy_owner_consent_code(self) -> None:
        self.clipboard_clear(); self.clipboard_append(self.owner_consent_token); self.update()
        messagebox.showinfo("Owner consent code copied", "Paste this code only on the MyComp Bot authorization page.")

    def _start_tunnel(self) -> None:
        if self.tunnel and self.tunnel.poll() is None:
            return
        cloudflared = shutil.which("cloudflared") or self._values().get("MYCOMP_CLOUDFLARED")
        if not cloudflared:
            messagebox.showerror("cloudflared not found", "Install cloudflared yourself, then make it available on PATH.")
            return
        self._start()
        self.tunnel = subprocess.Popen([cloudflared, "tunnel", "--url", "http://127.0.0.1:8645"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW))
        threading.Thread(target=self._read_tunnel, daemon=True).start()

    def _read_tunnel(self) -> None:
        assert self.tunnel and self.tunnel.stdout
        for line in self.tunnel.stdout:
            self.tunnel_queue.put(line)

    def _stop_tunnel(self) -> None:
        if self.tunnel and self.tunnel.poll() is None:
            self.tunnel.terminate()
        self.tunnel = None
        if self.temporary_url:
            self.temporary_url = None; self._refresh_endpoint()
            if self.process and self.process.poll() is None:
                self._stop(); self._start()

    def _show_connection_result(self, name: str, level: str, description: str) -> None:
        colors = {"green": "#15803d", "red": "#b91c1c", "amber": "#a16207", "pending": "#64748b"}
        circle = "●" if level != "pending" else "◌"
        label = self.connection_indicators.get(name)
        if label is not None:
            label.configure(text=f"{circle} {description}", foreground=colors.get(level, "#64748b"))

    def _refresh_connection_status(self) -> None:
        """One-shot checks on opening the full window; never on tray polling."""
        if self._closing:
            return
        self.connection_check_generation += 1
        generation = self.connection_check_generation
        self.connection_checked_at.set("Checking connectivity (green = proven by probe)...")
        for name in ("tailscale", "tunnel", "desktop"):
            self._show_connection_result(name, "pending", "Checking...")
        # Tk widgets must not be accessed from the worker thread.
        public_url = self.domain.get().strip()
        threading.Thread(
            target=self._connection_status_worker,
            args=(generation, public_url),
            daemon=True,
            name="mycomp-status-check",
        ).start()

    def _connection_status_worker(self, generation: int, public_url: str) -> None:
        """Only declare green when the corresponding end-to-end check passes."""
        try:
            with urllib.request.urlopen(LOCAL_HEALTH, timeout=4) as response:
                health = json.load(response)
                local_ok = (
                    response.status == 200
                    and health.get("status") == "ok"
                    and health.get("service") == "mycomp-bot"
                )
            if not local_ok:
                raise RuntimeError("local MCP health check failed")
            _configure_tailscale_endpoint(public_url)
            _probe_public_funnel()  # public DNS + HTTPS + expected health JSON, not process state
            result = ("green", "Public HTTPS OK")
        except Exception:
            result = ("red", "Public check failed")
        self.connection_check_queue.put((generation, "tailscale", *result))

        # /readyz is a local runtime probe, NOT evidence of a ChatGPT connector call.
        try:
            tunnel_status = self.openai_tunnel.status()
            if tunnel_status.startswith("API key rejected"):
                result = ("red", "API key invalid - paste a new key")
            elif tunnel_status.startswith(("Tunnel main active;", "Tunnel main connected;", "Tunnel connected;", "Runtime ready;")):
                result = ("amber", "Ready; not verified")
            elif tunnel_status.startswith(("Starting;", "Runtime running;", "Tunnel running;", "Tunnel main MCP probe failed;", "Tunnel control plane not ready")):
                result = ("amber", "Starting / unverified")
            else:
                result = ("red", "Not connected")
        except Exception:
            result = ("red", "Health check failed")
        self.connection_check_queue.put((generation, "tunnel", *result))

        # A running Desktop Commander PID is not proof that remote MCP tools work.
        try:
            pid = _remote_commander_pid()
            result = ("amber", "Running; unverified") if pid else ("red", "Agent not running")
        except Exception:
            result = ("red", "Agent check failed")
        self.connection_check_queue.put((generation, "desktop", *result))

    def _poll_connection_checks(self) -> None:
        try:
            while True:
                generation, name, level, description = self.connection_check_queue.get_nowait()
                if generation != self.connection_check_generation:
                    continue
                self._show_connection_result(name, level, description)
                if name == "desktop":
                    self.connection_checked_at.set(
                        "Checked at " + time.strftime("%H:%M:%S")
                        + "  •  Amber means runtime only; ChatGPT access not verified"
                    )
        except queue.Empty:
            pass

    def _local_remote_account_worker(self) -> None:
        """All IO off the Tk thread. Never call remote MCP or read a secret into UI."""
        try:
            agents = remote_commander_presence.remote_agent_pids()
            account = remote_commander_presence.saved_account_hint()
            self.remote_account_queue.put((agents, account))
        except Exception:
            self.remote_account_queue.put(((), remote_commander_presence.AccountHint()))

    def _poll_local_remote_accounts(self) -> None:
        """Refresh local agent/session facts every 15s without consuming MCP quota."""
        now = time.monotonic()
        if now >= self.remote_account_probe_next and not self.remote_account_probe_pending:
            self.remote_account_probe_next = now + 15
            self.remote_account_probe_pending = True
            threading.Thread(target=self._local_remote_account_worker, daemon=True).start()
        try:
            while True:
                pids, account = self.remote_account_queue.get_nowait()
                self.remote_account_probe_pending = False
                if pids:
                    count = len(pids)
                    self.remote_agent_badge.configure(
                        text=f"● Local remote agent running — {count} process(es)",
                        fg="#168452",
                    )
                    if count > 1:
                        self.remote_account_note.configure(
                            text="Multiple agent processes detected; this does NOT prove "
                                 "multiple accounts are connected. Other ChatGPT connections "
                                 "cannot be enumerated from Windows alone."
                        )
                    else:
                        self.remote_account_note.configure(
                            text="Green shows local agent process only. "
                                 "Each ChatGPT account must verify device access independently."
                        )
                    self.remote_commander_pid = pids[0]
                    if self.remote_commander_process is None:
                        self.remote_commander_status.set(f"Agent PID {pids[0]}")
                else:
                    self.remote_agent_badge.configure(
                        text="● No local remote agent detected", fg="#a24a44"
                    )
                    self.remote_account_note.configure(
                        text="Local agent is not running; a saved session alone cannot "
                             "receive remote commands."
                    )
                if account.session_saved:
                    alias = account.alias if account.alias else "Name not available"
                    suffix = account.device_id[:8] if account.device_id else "unknown"
                    self.remote_account_badge.configure(
                        text=f"● Saved device account: {alias}  ·  Device {suffix}…  (unverified online)",
                        fg="#b7791f",
                    )
                else:
                    self.remote_account_badge.configure(
                        text="● No saved local account session (pairing may be needed)",
                        fg="#64748b",
                    )
        except queue.Empty:
            pass

    def _poll(self) -> None:
        self._process_update_events()
        self._poll_connection_checks()
        if not self._closing:
            self._poll_local_remote_accounts()
        if self._closing:
            return
        if SHOW_WINDOW_REQUEST.exists():
            SHOW_WINDOW_REQUEST.unlink(missing_ok=True)
            self._show_from_tray()
        try:
            while True:
                line = self.tunnel_queue.get_nowait()
                marker = "https://"
                if marker in line and ".trycloudflare.com" in line:
                    url = marker + line.split(marker, 1)[1].split()[0].rstrip(".,)")
                    if url.endswith(".trycloudflare.com") and url != self.temporary_url:
                        self.temporary_url = url; self._refresh_endpoint(); self._stop(); self._start()
        except queue.Empty:
            pass
        for command in list(COMMANDS.glob("*.json"))[:20]:
            try:
                payload = json.loads(command.read_text(encoding="utf-8")); result = {"ok": True, "result": self._execute_ui(payload)}
            except Exception as error:
                result = {"ok": False, "error": str(error)}
            target = RESULTS / command.name
            target.write_text(json.dumps(result), encoding="utf-8")
            command.unlink(missing_ok=True)
        try:
            with urllib.request.urlopen(LOCAL_HEALTH, timeout=0.2) as response:
                healthy = response.status == 200
        except Exception:
            healthy = False
        try:
            while True:
                configured, url, note = self.tailscale_discovery_queue.get_nowait()
                self._accept_tailscale_discovery(configured, url, note)
        except queue.Empty:
            pass
        try:
            while True:
                manual, ok, detail = self.tailscale_queue.get_nowait()
                self.tailscale_busy = False
                self.tailscale_status.set(("Public connection OK: " if ok else "Public connection FAILED: ") + detail)
                if self.tray_icon is not None:
                    # Windows tray tooltips have a fixed-size buffer. Keep the
                    # full diagnostic in the window and log.
                    try:
                        self.tray_icon.title = "MyComp Bot - Tailscale OK" if ok else "MyComp Bot - Tailscale check failed"
                    except (OSError, ValueError):
                        logging.getLogger(__name__).exception("Could not update MyComp Bot tray tooltip")
                if manual:
                    (messagebox.showinfo if ok else messagebox.showerror)("Tailscale Funnel", detail)
        except queue.Empty:
            pass
        if self.process and self.process.poll() is not None:
            # Self-heal: restart a crashed engine (max 5 restarts per 10 minutes).
            now = time.monotonic()
            self.engine_restarts = [t for t in getattr(self, "engine_restarts", []) if now - t < 600]
            if len(self.engine_restarts) < 5:
                self.engine_restarts.append(now)
                self.process = None
                self._start()
                self.status.set(f"Engine restarted automatically ({len(self.engine_restarts)}/5)")
            else:
                self.status.set("Engine keeps stopping: " + _last_engine_error())
        elif healthy:
            self.status.set("Running on 127.0.0.1:8645")
        if self.remote_commander_process is not None:
            exit_code = self.remote_commander_process.poll()
            if exit_code is None:
                status = f"Running (PID {self.remote_commander_process.pid})"
                self.remote_commander_pid = self.remote_commander_process.pid
            else:
                status = f"Stopped (exit {exit_code}); see remote-desktop-commander.log"
                self.remote_commander_process = None
                self.remote_commander_pid = None
                if self.remote_commander_log is not None:
                    self.remote_commander_log.close()
                    self.remote_commander_log = None
            if self.remote_commander_status.get() != status:
                self.remote_commander_status.set(status)
        self.after(200, self._poll)

    def _tailscale_result(self, manual: bool, ok: bool, detail: str) -> None:
        logging.getLogger("mycomp.tailscale").info("%s %s", "OK" if ok else "FAILED", detail)
        self.tailscale_queue.put((manual, ok, detail))

    def _run_tailscale_check(self, manual: bool) -> None:
        try:
            self._check_tailscale(manual)
        finally:
            self.tailscale_busy = False

    def _autofix_watchdog_loop(self) -> None:
        """Check public Funnel independently of the Tk event loop.

        A blocked desktop dialog must not pause external health monitoring.
        Keep the configured public origin and all other Funnel routes intact.
        """
        while not self._tailscale_watchdog_stop.is_set():
            if self.tailscale_autofix and not self.tailscale_busy:
                try:
                    _configure_tailscale_endpoint(_read_env().get("MYCOMP_PUBLIC_BASE_URL", ""))
                except ValueError:
                    pass
                else:
                    self.tailscale_busy = True
                    try:
                        self._run_tailscale_check(manual=False)
                    finally:
                        self.tailscale_busy = False
            self._tailscale_watchdog_stop.wait(TAILSCALE_AUTOFIX_INTERVAL)

    def _request_tailscale_check(self, manual: bool) -> None:
        if self.tailscale_busy:
            if manual:
                messagebox.showinfo("Tailscale Funnel", "A Tailscale check is already running.")
            return
        try:
            _configure_tailscale_endpoint(self.domain.get().strip())
        except ValueError as error:
            if manual:
                messagebox.showerror("Tailscale Funnel", str(error))
            return
        self.tailscale_busy = True
        threading.Thread(target=self._run_tailscale_check, args=(manual,), daemon=True).start()

    def _check_tailscale(self, manual: bool) -> None:
        try:
            with urllib.request.urlopen(LOCAL_HEALTH, timeout=5) as response:
                local = json.load(response)
            if response.status != 200 or local.get("status") != "ok":
                raise RuntimeError("MyComp local service is not healthy; Funnel was left unchanged.")

            status_result = subprocess.run(
                [_tailscale_command(), "funnel", "status", "--json"],
                capture_output=True, text=True, timeout=15,
                creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
            )
            try:
                funnel_status = json.loads(status_result.stdout) if status_result.returncode == 0 else {}
            except json.JSONDecodeError:
                funnel_status = {}
            route_ok = _funnel_route_is_mycomp(funnel_status)

            try:
                public_ip = _probe_public_funnel()
                public_ok = True
            except Exception as error:
                public_ip, public_ok = "", False
                public_error = str(error)

            if route_ok and not public_ok and time.monotonic() < self.next_tailscale_rebind:
                raise RuntimeError("Public Funnel is unavailable; transport recovery is cooling down. Route was left unchanged. See tailscale-autofix.log.")
            should_repair = not route_ok or (not public_ok and (manual or self.tailscale_public_failures >= 1))
            if public_ok:
                self.tailscale_public_failures = 0
            elif not route_ok or manual or self.tailscale_public_failures >= 1:
                self.tailscale_public_failures += 1
            else:
                self.tailscale_public_failures += 1
                self._tailscale_result(manual, False, f"Public health check failed once; will retry in {TAILSCALE_AUTOFIX_INTERVAL}s before repairing. {public_error}")
                return

            if should_repair:
                # Never overwrite a different service already mounted on this
                # host/path, including the user's ChatGPT or Studio gateway.
                if not tailscale_endpoint.route_is_free_or_ours(
                    funnel_status, TAILSCALE_HOST, TAILSCALE_PATH
                ):
                    raise RuntimeError(
                        "Funnel path is owned by another service; "
                        "MyComp Bot did not overwrite it."
                    )
                _repair_mycomp_funnel()
                verify = subprocess.run(
                    [_tailscale_command(), "funnel", "status", "--json"],
                    capture_output=True, text=True, timeout=15,
                    creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
                )
                if verify.returncode or not _funnel_route_is_mycomp(json.loads(verify.stdout)):
                    raise RuntimeError("Tailscale command finished, but the /mycomp route is still missing or incorrect.")
                try:
                    public_ip = _probe_public_funnel()
                except Exception:
                    # Route repair cannot recover a stale Tailscale transport.
                    # Rebind preserves mappings and preferences; never reset/down
                    # other apps in the unattended heartbeat.
                    now = time.monotonic()
                    if now < self.next_tailscale_rebind:
                        raise RuntimeError("Public Funnel still fails after route repair; transport recovery is cooling down. See tailscale-autofix.log.")
                    self.next_tailscale_rebind = now + TAILSCALE_REBIND_COOLDOWN
                    logging.getLogger("mycomp.tailscale").warning("Public probe failed after route repair; rebinding Tailscale transport")
                    rebound = subprocess.run(
                        [_tailscale_command(), "debug", "rebind"], capture_output=True,
                        text=True, timeout=15,
                        creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
                    )
                    if rebound.returncode:
                        raise RuntimeError("Tailscale transport recovery failed: " + (rebound.stderr.strip() or rebound.stdout.strip()))
                    for attempt in range(3):
                        time.sleep(2)
                        try:
                            public_ip = _probe_public_funnel()
                            break
                        except Exception:
                            if attempt == 2:
                                raise
                self.tailscale_public_failures = 0
                detail = f"MyComp Funnel repaired and verified (public IP {public_ip})."
            else:
                detail = f"MyComp Funnel is healthy (public IP {public_ip})."
            self._tailscale_result(manual, True, detail)
        except Exception as error:
            self._tailscale_result(manual, False, str(error))

    def _toggle_tailscale_autofix(self) -> None:
        self.tailscale_autofix = not self.tailscale_autofix
        values = _read_env()
        values["MYCOMP_TAILSCALE_AUTOFIX"] = "true" if self.tailscale_autofix else "false"
        _write_env(values)
        if self.tray_icon is not None:
            self.tray_icon.update_menu()

    def _execute_ui(self, payload: dict[str, object]) -> dict[str, object]:
        action = str(payload.get("action")); x, y = payload.get("x"), payload.get("y")
        if action == "launch_app":
            target = str(payload.get("path") or payload.get("app") or payload.get("name") or "").strip()
            if not target:
                raise ValueError("launch_app requires path, app, or name")
            arguments = [str(item) for item in payload.get("arguments", [])]
            process = subprocess.Popen([target, *arguments], cwd=str(payload.get("cwd") or ROOT), creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            return {"launched": True, "process_id": process.pid, "target": target, "arguments": arguments}
        # wait_until and batch also run inside the UIA bridge: without them here the
        # app falls through to "unsupported Windows desktop action" and the v1.1.35/
        # v1.1.36 bridge features are unreachable from MCP.
        uia_actions = {"status", "list_windows", "observe", "observe_summary", "observe_changes", "inspect_elements", "find_element", "focus", "activate_app", "set_value", "menu_select", "set_window_frame", "close_window", "minimize_window", "wait_until", "batch"}
        if action in uia_actions or (action == "click" and x is None and y is None): return self.automation.execute(payload)
        if action == "mouse_move": return self.input.move(float(x), float(y))
        if action == "click": return self.input.mouse((WindowsInput.MOUSEEVENTF_LEFTDOWN, WindowsInput.MOUSEEVENTF_LEFTUP), float(x), float(y))
        if action == "double_click": return self.input.mouse((WindowsInput.MOUSEEVENTF_LEFTDOWN, WindowsInput.MOUSEEVENTF_LEFTUP, WindowsInput.MOUSEEVENTF_LEFTDOWN, WindowsInput.MOUSEEVENTF_LEFTUP), float(x), float(y))
        if action == "right_click": return self.input.mouse((WindowsInput.MOUSEEVENTF_RIGHTDOWN, WindowsInput.MOUSEEVENTF_RIGHTUP), float(x), float(y))
        if action == "scroll": return self.input.scroll(int(payload.get("vertical", 0)), int(payload.get("horizontal", 0)))
        if action == "drag":
            start, end = dict(payload["from"]), dict(payload["to"])
            self.input.move(float(start["x"]), float(start["y"])); self.input.mouse((WindowsInput.MOUSEEVENTF_LEFTDOWN,)); time.sleep(min(max(float(payload.get("duration_seconds", 0.4)), 0), 5)); return self.input.mouse((WindowsInput.MOUSEEVENTF_LEFTUP,), float(end["x"]), float(end["y"]))
        if action == "type_text":
            return self.input.type_text(str(payload.get("text", "")))
        if action == "paste_text":
            text = str(payload.get("text", ""))
            restore = bool(payload.get("restore_clipboard", True))
            previous_text = None
            had_text = False
            try:
                previous_text = self.clipboard_get()
                had_text = True
            except Exception:
                pass
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()
            time.sleep(0.08)
            self.input.key("v", ["ctrl"])
            time.sleep(0.20)
            if restore:
                self.clipboard_clear()
                if had_text and previous_text is not None:
                    self.clipboard_append(previous_text)
                self.update()
            return {
                "characters": len(text),
                "clipboard_restored": bool(restore and had_text),
            }
        if action in {"press_key", "hotkey"}:
            return self.input.key(str(payload.get("key", "")), [str(item) for item in payload.get("modifiers", [])])
        capture_options = {
            "format": str(payload.get("format", "jpeg")),
            "quality": int(payload.get("quality", 80) or 80),
            "scale": float(payload.get("scale", 1.0) or 1.0),
        }
        if action == "capture_display": return self.capture.capture(**capture_options)
        if action == "capture_region": return self.capture.capture(dict(payload.get("region") or {}), **capture_options)
        if action == "capture_window":
            selector = {}
            for source in (payload, payload.get("app") or {}, payload.get("window") or {}):
                for name in ("handle", "pid", "process_id", "name", "name_contains", "app_name"):
                    if source.get(name) is not None:
                        selector[name] = source[name]
            if not selector:
                raise ValueError("capture_window requires a window selector")
            response = self.automation.execute({"action": "list_windows", **selector, "max_items": 1})
            windows = response.get("windows", [])
            if not windows:
                raise ValueError("no matching window found")
            bounds = windows[0]["bounds"]
            capture = self.capture.capture(bounds, **capture_options)
            capture["window"] = windows[0]
            return capture
        if action == "ocr":
            # PNG keeps glyph edges; OCR reads from the file path either way.
            ocr_region = dict(payload.get("region") or {}) or None
            if ocr_region is None and payload.get("window"):
                selector = dict(payload.get("window") or {})
                response = self.automation.execute({"action": "list_windows", **selector, "max_items": 1})
                found = response.get("windows") or []
                if not found:
                    raise ValueError("no matching window found for OCR")
                ocr_region = found[0]["bounds"]
            capture = self.capture.capture(ocr_region, format="png")
            from rapidocr_onnxruntime import RapidOCR
            engine = getattr(self, "_ocr_engine", None)
            if engine is None:
                engine = RapidOCR()
                self._ocr_engine = engine
            results, _ = engine(capture["path"])
            needle = str(payload.get("text") or "")
            exact = bool(payload.get("exact", False))
            minimum = float(payload.get("min_confidence", 0) or 0)
            ox, oy = int(capture["bounds"]["x"]), int(capture["bounds"]["y"])
            items = []
            for entry in results or []:
                box, text, score = entry
                if float(score) < minimum:
                    continue
                if needle and ((text != needle) if exact else (needle.lower() not in text.lower())):
                    continue
                xs = [float(point[0]) for point in box]; ys = [float(point[1]) for point in box]
                left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
                items.append({"text": text, "confidence": float(score), "bounds": {"x": round(ox + left), "y": round(oy + top), "width": round(right-left), "height": round(bottom-top)}, "center": {"x": round(ox + (left+right)/2), "y": round(oy + (top+bottom)/2)}})
            return {"backend": "rapidocr-onnxruntime", "items": items, "count": len(items), "capture": capture}
        raise ValueError(f"unsupported Windows desktop action: {action}")

    def _tray_image(self) -> Image.Image:
        if APP_ICON_PNG.is_file():
            with Image.open(APP_ICON_PNG) as source:
                return source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        # Compatibility fallback for older source checkouts without icon assets.
        image = Image.new("RGB", (64, 64), "#1f2937")
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((8, 8, 56, 56), radius=12, fill="#2563eb")
        draw.text((18, 18), "MC", fill="white")
        return image

    def _restart_application(self) -> None:
        """Restart only MyComp Bot after its own normal shutdown."""
        if self.update_busy or getattr(self, "_closing", False):
            messagebox.showinfo("MyComp Bot restart", "Finish the current update before restarting.")
            return
        if not messagebox.askyesno("Restart MyComp Bot",
                "Restart MyComp Bot now?\n\nAI connections will be interrupted. Save your work and finish active jobs first. iClone and other applications will not be closed."):
            return
        try:
            if not (ROOT / ".venv/Scripts/pythonw.exe").is_file():
                raise ValueError("MyComp Bot launch environment is unavailable")
            folder = APP_DATA / "updates"
            folder.mkdir(parents=True, exist_ok=True)
            helper = folder / f"restart-{uuid.uuid4().hex}.py"
            shutil.copy2(Path(app_update.__file__), helper)
            subprocess.Popen([
                str(getattr(sys, "_base_executable", sys.executable)), str(helper),
                "--root", str(ROOT), "--restart-only", "--parent-pid", str(os.getpid()),
                "--log", str(APP_DATA / "update.log"),
            ], cwd=str(APP_DATA), creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        except Exception as error:
            messagebox.showerror("MyComp Bot restart", str(error))
            return
        self._quit()

    def _tray_menu(self):
        more = pystray.Menu(
            pystray.MenuItem("Tunnel / API key", lambda icon, item: self.after(0, self._openai_tunnel_settings)),
            pystray.MenuItem("Tools / MCP", lambda icon, item: self.after(0, self._show_tool_inventory)),
            pystray.MenuItem("Instructions", lambda icon, item: self.after(0, self._show_instructions)),
            pystray.MenuItem("Repair Tailscale now", lambda icon, item: self.after(0, lambda: self._request_tailscale_check(manual=True))),
            pystray.MenuItem("AutoFix Tailscale", lambda icon, item: self.after(0, self._toggle_tailscale_autofix), checked=lambda item: self.tailscale_autofix),
            pystray.MenuItem("Start Remote Desktop Commander now", lambda icon, item: self.after(0, lambda: self._start_remote_commander(manual=True))),
            pystray.MenuItem("Start Remote Desktop Commander automatically", lambda icon, item: self.after(0, lambda: self._toggle_remote_commander_autostart(not self.remote_commander_autostart_enabled)), checked=lambda item: self.remote_commander_autostart_enabled),
            pystray.MenuItem("Report Error on GitHub", lambda icon, item: webbrowser.open(ISSUE_URL)),
        )
        return pystray.Menu(
            pystray.MenuItem("Open MyComp Bot", lambda icon, item: self.after(0, self._show_from_tray), default=True),
            pystray.MenuItem("Check Updates", lambda icon, item: self.after(0, self._request_update)),
            pystray.MenuItem("Restart MyComp Bot", lambda icon, item: self.after(0, self._restart_application)),
            pystray.MenuItem("More", more),
            pystray.MenuItem("Exit", lambda icon, item: self.after(0, self._quit)),
        )

    def _setup_tray(self) -> None:
        self.tray_icon = pystray.Icon("MyCompBot", self._tray_image(), "MyComp Bot - Running", self._tray_menu())
        self.tray_icon.run_detached()

    def _hide_to_tray(self) -> None:
        self.withdraw()

    def _on_native_window_map(self, event: tk.Event) -> None:
        """Set icons only after Tk maps the actual visible native toplevel."""
        if event.widget is self:
            self.after_idle(self._apply_native_window_icon)

    def _apply_native_window_icon(self) -> None:
        """Bind DPI-sized titlebar and full-size taskbar HICONs to the mapped HWND."""
        if os.name != "nt" or not APP_ICON_ICO.is_file() or self.state() == "withdrawn":
            return
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_size_t, ctypes.c_void_p]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetAncestor.restype = ctypes.c_void_p
        hwnd = user32.GetAncestor(self.winfo_id(), 2) or self.winfo_id()
        # Windows draws a 20px titlebar icon at 125% display scaling.
        # Loading a 16px HICON makes DWM upscale it and blur the face.
        user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
        user32.GetDpiForWindow.restype = ctypes.c_uint
        dpi = user32.GetDpiForWindow(hwnd) or 96
        title_size = max(16, round(16 * dpi / 96))
        for slot, size in ((0, title_size), (1, 48)):
            handle = self._native_window_icons.get(slot)
            if not handle:
                handle = user32.LoadImageW(None, str(APP_ICON_ICO), 1, size, size, 0x10)
                if not handle:
                    continue
                self._native_window_icons[slot] = handle
            user32.SendMessageW(hwnd, 0x0080, slot, handle)

    def _show_from_tray(self) -> None:
        self.deiconify()
        self.update_idletasks()
        self._apply_native_window_icon()
        self.lift()
        self.focus_force()
        _refresh_existing_shortcut_icons()
        self._refresh_connection_status()
    def _quit(self) -> None:
        self.openai_tunnel.stop()
        self._tailscale_watchdog_stop.set()
        self._closing = True
        if self.tray_icon is not None:
            self.tray_icon.stop()
            self.tray_icon = None
        self._stop_tunnel()
        self._stop()
        self.quit()
        self.destroy()


if __name__ == "__main__":
    if _claim_single_instance():
        application = MyCompBot()
        if "--show" in sys.argv[1:]:
            application.after_idle(application._show_from_tray)
        application.mainloop()
        if application._closing:
            # Detached tray threads must not keep the old process and its
            # single-instance mutex alive after an update handoff.
            os._exit(0)
    else:
        print("MyComp Bot is already running (another copy holds the single-instance lock). "
              "Close it from the tray or Task Manager, then start again.", file=sys.stderr, flush=True)
