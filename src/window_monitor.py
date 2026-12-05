"""Win32 active window detection for Roblox without external dependencies."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional, Tuple

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

ROBLOX_PROCESS_NAMES = {
    "robloxplayerbeta.exe",
    "robloxplayerlauncher.exe",
    "robloxstudiobeta.exe",
    "eurotrucks2_unused",  # placeholder removed below
}
ROBLOX_PROCESS_NAMES.discard("eurotrucks2_unused")


@dataclass
class ForegroundInfo:
    hwnd: int
    pid: int
    title: str
    process_name: str
    is_roblox: bool


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _get_process_name(pid: int) -> str:
    if pid <= 0:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf_size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
            full_path = buf.value
            return full_path.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(handle)


def get_foreground_info() -> ForegroundInfo:
    hwnd = int(user32.GetForegroundWindow())
    if not hwnd:
        return ForegroundInfo(0, 0, "", "", False)

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    title = _get_window_title(hwnd)
    proc_name = _get_process_name(int(pid.value))
    proc_lower = proc_name.lower()
    title_lower = title.strip().lower()

    is_roblox = (
        proc_lower in ROBLOX_PROCESS_NAMES
        or (proc_lower in ("applicationframehost.exe", "windows10universal.exe") and title_lower == "roblox")
        or (title_lower == "roblox" and "roblox" in proc_lower)
    )
    return ForegroundInfo(
        hwnd=hwnd,
        pid=int(pid.value),
        title=title,
        process_name=proc_name,
        is_roblox=is_roblox,
    )


def is_roblox_active() -> bool:
    return get_foreground_info().is_roblox


def get_window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    if not hwnd:
        return None
    rect = wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    return None


def get_roblox_window_rect() -> Optional[Tuple[int, int, int, int]]:
    """Return (left, top, width, height) of the active Roblox window if found."""
    info = get_foreground_info()
    if info.is_roblox:
        return get_window_rect(info.hwnd)

    # Fallback: enumerate top-level windows to locate a visible Roblox window
    found_hwnd: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc = _get_process_name(int(pid.value)).lower()
        title = _get_window_title(hwnd).strip().lower()
        if proc in ROBLOX_PROCESS_NAMES or (proc == "applicationframehost.exe" and title == "roblox"):
            found_hwnd.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(enum_proc, 0)
    if found_hwnd:
        return get_window_rect(found_hwnd[0])
    return None


def get_primary_screen_size() -> Tuple[int, int]:
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def enable_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match screen capture across 125%/150% DPI scaling."""
    try:
        # Per-Monitor V2 DPI Awareness (Windows 10 1703+)
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass
