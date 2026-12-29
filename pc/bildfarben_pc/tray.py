"""The icon near the clock and its menu (Windows only).

The window behind the icon also receives the messages about sleep and about the
screens being switched off.
"""

from __future__ import annotations

import ctypes
import uuid
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field

_WM_DESTROY, _WM_CLOSE, _WM_NULL = 0x0002, 0x0010, 0x0000
_WM_LBUTTONUP, _WM_RBUTTONUP = 0x0202, 0x0205
_WM_POWERBROADCAST = 0x0218
_WM_ICON, _WM_REFRESH = 0x8001, 0x8002
_SUSPEND, _RESUME_AUTOMATIC, _RESUME, _SETTING_CHANGE = 0x4, 0x12, 0x7, 0x8013
_ADD, _MODIFY, _DELETE = 0, 1, 2
_STRING, _CHECKED, _GRAYED, _POPUP, _SEPARATOR = 0x0, 0x8, 0x1, 0x10, 0x800
_RETURN_COMMAND, _RIGHT_BUTTON = 0x100, 0x2

_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class _WindowClass(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class _IconData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _PowerSetting(ctypes.Structure):
    _fields_ = [
        ("PowerSetting", ctypes.c_byte * 16),
        ("DataLength", wintypes.DWORD),
        ("Data", wintypes.DWORD),
    ]


# GUID_CONSOLE_DISPLAY_STATE: 0 off, 1 on, 2 dimmed.
_DISPLAY_STATE = (ctypes.c_byte * 16).from_buffer_copy(
    uuid.UUID("6fe69556-704a-47a0-8f24-c28d936fda47").bytes_le
)


@dataclass
class Item:
    """One line of the menu."""

    text: str = ""
    action: Callable[[], None] | None = None
    checked: bool = False
    enabled: bool = True
    children: list[Item] = field(default_factory=list)


def _libraries() -> tuple[ctypes.WinDLL, ctypes.WinDLL, ctypes.WinDLL]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.DefWindowProcW.restype = _LRESULT
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.PostMessageW.argtypes = user32.DefWindowProcW.argtypes
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_size_t,
        wintypes.LPCWSTR,
    ]
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.LPVOID,
    ]
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.RegisterPowerSettingNotification.restype = wintypes.HANDLE
    user32.RegisterPowerSettingNotification.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    return user32, shell32, kernel32


class Tray:
    """Runs the message loop of the program."""

    def __init__(
        self,
        icon_file: str,
        tooltip: Callable[[], str],
        menu: Callable[[], list[Item]],
        on_suspend: Callable[[bool], None],
        on_display: Callable[[bool], None],
    ) -> None:
        self._icon_file = icon_file
        self._tooltip = tooltip
        self._menu = menu
        self._on_suspend = on_suspend
        self._on_display = on_display
        self._user32, self._shell32, self._kernel32 = _libraries()
        self._window: int | None = None
        self._procedure = _WNDPROC(self._handle)
        self._taskbar_created = 0

    def _icon_data(self) -> _IconData:
        data = _IconData(cbSize=ctypes.sizeof(_IconData), hWnd=self._window, uID=1)
        data.uFlags = 0x1 | 0x2 | 0x4  # message, icon, tooltip
        data.uCallbackMessage = _WM_ICON
        data.szTip = self._tooltip()[:127]
        data.hIcon = self._icon
        return data

    def _notify(self, what: int) -> None:
        data = self._icon_data()
        self._shell32.Shell_NotifyIconW(what, ctypes.byref(data))

    def create(self) -> None:
        user32 = self._user32
        instance = self._kernel32.GetModuleHandleW(None)
        window_class = _WindowClass(
            lpfnWndProc=self._procedure,
            hInstance=instance,
            lpszClassName="BildfarbenPCTray",
        )
        user32.RegisterClassW(ctypes.byref(window_class))
        # A normal, never shown window: it receives power messages.
        self._window = user32.CreateWindowExW(
            0,
            window_class.lpszClassName,
            "Bildfarben",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            instance,
            None,
        )
        # IMAGE_ICON from a file.
        self._icon = user32.LoadImageW(None, self._icon_file, 1, 0, 0, 0x10 | 0x40)
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        user32.RegisterPowerSettingNotification(self._window, _DISPLAY_STATE, 0)
        self._notify(_ADD)

    def run(self) -> None:
        message = wintypes.MSG()
        while self._user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(message))
            self._user32.DispatchMessageW(ctypes.byref(message))

    def refresh(self) -> None:
        """Update the tooltip. Safe to call from any thread."""
        if self._window:
            self._user32.PostMessageW(self._window, _WM_REFRESH, 0, 0)

    def stop(self) -> None:
        if self._window:
            self._user32.PostMessageW(self._window, _WM_CLOSE, 0, 0)

    def _build(self, items: list[Item], actions: list[Callable[[], None]]) -> int:
        menu = self._user32.CreatePopupMenu()
        for item in items:
            if not item.text:
                self._user32.AppendMenuW(menu, _SEPARATOR, 0, None)
                continue
            flags = _STRING
            if item.checked:
                flags |= _CHECKED
            if not item.enabled:
                flags |= _GRAYED
            if item.children:
                child = self._build(item.children, actions)
                self._user32.AppendMenuW(menu, flags | _POPUP, child, item.text)
                continue
            number = 0
            if item.action:
                actions.append(item.action)
                number = len(actions)
            self._user32.AppendMenuW(menu, flags, number, item.text)
        return menu

    def _show_menu(self) -> None:
        actions: list[Callable[[], None]] = []
        menu = self._build(self._menu(), actions)
        point = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(point))
        # Without this the menu would not close when clicking elsewhere.
        self._user32.SetForegroundWindow(self._window)
        chosen = self._user32.TrackPopupMenu(
            menu,
            _RETURN_COMMAND | _RIGHT_BUTTON,
            point.x,
            point.y,
            0,
            self._window,
            None,
        )
        self._user32.PostMessageW(self._window, _WM_NULL, 0, 0)
        self._user32.DestroyMenu(menu)
        if chosen:
            actions[chosen - 1]()
            self._notify(_MODIFY)

    def _power(self, event: int, pointer: int) -> None:
        if event == _SUSPEND:
            self._on_suspend(True)
        elif event in (_RESUME_AUTOMATIC, _RESUME):
            self._on_suspend(False)
        elif event == _SETTING_CHANGE and pointer:
            setting = _PowerSetting.from_address(pointer)
            if bytes(setting.PowerSetting) == bytes(_DISPLAY_STATE):
                self._on_display(setting.Data != 0)

    def _handle(self, window: int, message: int, wparam: int, lparam: int) -> int:
        if message == _WM_ICON and lparam in (_WM_LBUTTONUP, _WM_RBUTTONUP):
            self._show_menu()
        elif message == _WM_REFRESH:
            self._notify(_MODIFY)
        elif message == _WM_POWERBROADCAST:
            self._power(wparam, lparam)
            return 1
        elif self._taskbar_created and message == self._taskbar_created:
            # Explorer restarted and forgot the icon.
            self._notify(_ADD)
        elif message == _WM_CLOSE:
            self._notify(_DELETE)
            self._user32.DestroyWindow(window)
        elif message == _WM_DESTROY:
            self._user32.PostQuitMessage(0)
        else:
            return self._user32.DefWindowProcW(window, message, wparam, lparam)
        return 0
