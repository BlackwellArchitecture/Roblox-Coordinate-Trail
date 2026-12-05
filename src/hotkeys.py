"""Anti-cheat-safe Windows global hotkeys via Win32 RegisterHotKey (no keyboard hooks)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable, Dict

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

user32 = ctypes.windll.user32

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

HOTKEY_TOGGLE_MINIMAP = 101  # Ctrl+Shift+M
HOTKEY_LOCK_MINIMAP = 102    # Ctrl+Shift+L
HOTKEY_TOGGLE_SCAN = 103     # Ctrl+Shift+R
HOTKEY_DROP_WAYPOINT = 104   # Ctrl+Shift+W


class GlobalHotkeyManager(QObject, QAbstractNativeEventFilter):
    """Registers Win32 hotkeys on the main window HWND without installing low-level hooks."""

    toggle_minimap = Signal()
    toggle_lock_minimap = Signal()
    toggle_scanning = Signal()
    drop_waypoint = Signal()

    def __init__(self, parent=None) -> None:
        QObject.__init__(self, parent)
        QAbstractNativeEventFilter.__init__(self)
        self._hwnd: int = 0
        self._registered: Dict[int, str] = {}

    def register_for_hwnd(self, hwnd: int) -> Dict[str, bool]:
        self.unregister_all()
        self._hwnd = int(hwnd)
        results: Dict[str, bool] = {}

        specs = [
            (HOTKEY_TOGGLE_MINIMAP, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("M"), "Ctrl+Shift+M"),
            (HOTKEY_LOCK_MINIMAP, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("L"), "Ctrl+Shift+L"),
            (HOTKEY_TOGGLE_SCAN, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("R"), "Ctrl+Shift+R"),
            (HOTKEY_DROP_WAYPOINT, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("W"), "Ctrl+Shift+W"),
        ]
        for hk_id, mods, vk, label in specs:
            ok = bool(user32.RegisterHotKey(self._hwnd, hk_id, mods, vk))
            results[label] = ok
            if ok:
                self._registered[hk_id] = label
        return results

    def unregister_all(self) -> None:
        if self._hwnd:
            for hk_id in list(self._registered.keys()):
                user32.UnregisterHotKey(self._hwnd, hk_id)
        self._registered.clear()

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    if hk_id == HOTKEY_TOGGLE_MINIMAP:
                        self.toggle_minimap.emit()
                        return True, 0
                    if hk_id == HOTKEY_LOCK_MINIMAP:
                        self.toggle_lock_minimap.emit()
                        return True, 0
                    if hk_id == HOTKEY_TOGGLE_SCAN:
                        self.toggle_scanning.emit()
                        return True, 0
                    if hk_id == HOTKEY_DROP_WAYPOINT:
                        self.drop_waypoint.emit()
                        return True, 0
            except Exception:
                pass
        return False, 0
