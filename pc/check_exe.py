"""Run the self-test of the built program on the build machine.

The program has no console and reports a crash in a message box that nobody
closes there. If it does not end in time, print the texts of the windows on the
screen and stop it.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

EXE = Path(__file__).resolve().parent / "dist" / "BildfarbenPC.exe"
TIMEOUT_SECONDS = 120


def window_texts() -> list[str]:
    """Titles and contents of the visible windows."""
    user32 = ctypes.windll.user32
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[str] = []

    def text_of(window: int) -> str:
        buffer = ctypes.create_unicode_buffer(4096)
        # WM_GETTEXT, but never wait for a hanging window.
        user32.SendMessageTimeoutW(
            wintypes.HWND(window), 0x000D, len(buffer), buffer, 0x0002, 1000, None
        )
        return buffer.value

    def child(window: int, _: int) -> bool:
        if text := text_of(window):
            found.append(f"  {text}")
        return True

    def top(window: int, _: int) -> bool:
        if user32.IsWindowVisible(wintypes.HWND(window)):
            found.append(text_of(window))
            user32.EnumChildWindows(wintypes.HWND(window), enum_proc(child), 0)
        return True

    user32.EnumWindows(enum_proc(top), 0)
    return found


def main() -> int:
    process = subprocess.Popen([str(EXE), "--self-test"])
    try:
        code = process.wait(TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        print(f"The self-test did not end within {TIMEOUT_SECONDS} s. Windows:")
        print("\n".join(window_texts()))
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False)
        return 1
    print(f"Self-test of the built program: exit code {code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
