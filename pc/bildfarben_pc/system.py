"""The few things the program asks Windows for, all for the current user only."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import winreg
from ctypes import wintypes
from pathlib import Path

APP = "BildfarbenPC"

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_GENERIC, _LOCAL_MACHINE = 1, 2
_SESSION_INFO_EX = 25
_LOCKED = 0


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


class _SessionInfo(ctypes.Structure):
    _fields_ = [
        ("Level", wintypes.DWORD),
        ("padding", wintypes.DWORD),
        ("SessionId", wintypes.ULONG),
        ("SessionState", ctypes.c_int),
        ("SessionFlags", wintypes.LONG),
    ]


class Profile:
    """Where one installation keeps its settings and key.

    A second profile (`--profile name`) keeps tests away from the real one.
    """

    def __init__(self, name: str = "") -> None:
        self.name = f"{APP}-{name}" if name else APP
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        self._file = Path(base) / self.name / "settings.json"

    def load(self) -> dict[str, str]:
        """Address and chosen screen. The key is not in here."""
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, **changes: str | None) -> None:
        data = self.load() | changes
        data = {key: value for key, value in data.items() if value is not None}
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps(data), encoding="utf-8")

    def forget(self) -> None:
        """Remove the key and the settings."""
        ctypes.windll.advapi32.CredDeleteW(self.name, _GENERIC, 0)
        self._file.unlink(missing_ok=True)

    def read_key(self) -> str | None:
        """The key, from the Windows credential store."""
        advapi32 = ctypes.windll.advapi32
        found = ctypes.POINTER(_Credential)()
        if not advapi32.CredReadW(self.name, _GENERIC, 0, ctypes.byref(found)):
            return None
        try:
            credential = found.contents
            raw = ctypes.string_at(
                credential.CredentialBlob, credential.CredentialBlobSize
            )
            return raw.decode("utf-8")
        finally:
            advapi32.CredFree(found)

    def write_key(self, key: str) -> None:
        raw = key.encode("utf-8")
        blob = (ctypes.c_byte * len(raw)).from_buffer_copy(raw)
        credential = _Credential(
            Type=_GENERIC,
            TargetName=self.name,
            CredentialBlobSize=len(raw),
            CredentialBlob=blob,
            Persist=_LOCAL_MACHINE,
            UserName=APP,
        )
        if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(credential), 0):
            raise ctypes.WinError()

    def _command(self) -> str:
        if getattr(sys, "frozen", False):
            command = [sys.executable]
        else:
            command = [sys.executable, "-m", "bildfarben_pc"]
        if self.name != APP:
            command += ["--profile", self.name.removeprefix(f"{APP}-")]
        return subprocess.list2cmdline(command)

    @property
    def autostart(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
                winreg.QueryValueEx(key, self.name)
        except OSError:
            return False
        return True

    def set_autostart(self, enabled: bool) -> None:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, self.name, 0, winreg.REG_SZ, self._command())
            elif self.autostart:
                winreg.DeleteValue(key, self.name)


def session_locked() -> bool:
    """Whether the session shows the lock screen."""
    wtsapi32 = ctypes.windll.wtsapi32
    buffer = ctypes.POINTER(_SessionInfo)()
    size = wintypes.DWORD()
    # Server 0 and session -1: this computer, this session.
    if not wtsapi32.WTSQuerySessionInformationW(
        None,
        wintypes.DWORD(0xFFFFFFFF),
        _SESSION_INFO_EX,
        ctypes.byref(buffer),
        ctypes.byref(size),
    ):
        return False
    try:
        return buffer.contents.SessionFlags == _LOCKED
    finally:
        wtsapi32.WTSFreeMemory(buffer)


def single_instance(name: str) -> bool:
    """False if the program already runs. The handle lives as long as we do."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, f"Local\\{name}")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def german() -> bool:
    return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x07
