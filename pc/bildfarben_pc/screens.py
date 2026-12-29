"""Which screens there are, and capturing the chosen one (Windows only)."""

from __future__ import annotations

import ctypes
import logging
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image

from . import dxgi
from .session import CaptureFailed

_LOGGER = logging.getLogger(__name__)

# How long to wait for the very first picture of a new capture.
_FIRST_FRAME_SECONDS = 1.0

_ACTIVE_PATHS = 2  # QDC_ONLY_ACTIVE_PATHS
_SOURCE_NAME, _TARGET_NAME, _SDR_WHITE = 1, 2, 11


class _Luid(ctypes.Structure):
    _fields_ = [("low", wintypes.DWORD), ("high", wintypes.LONG)]


class _PathSource(ctypes.Structure):
    _fields_ = [
        ("adapter", _Luid),
        ("id", ctypes.c_uint32),
        ("mode", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
    ]


class _PathTarget(ctypes.Structure):
    _fields_ = [
        ("adapter", _Luid),
        ("id", ctypes.c_uint32),
        ("other", ctypes.c_uint32 * 9),
    ]


class _Path(ctypes.Structure):
    _fields_ = [
        ("source", _PathSource),
        ("target", _PathTarget),
        ("flags", ctypes.c_uint32),
    ]


class _Mode(ctypes.Structure):
    _fields_ = [("data", ctypes.c_byte * 64)]


class _Header(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("size", ctypes.c_uint32),
        ("adapter", _Luid),
        ("id", ctypes.c_uint32),
    ]


class _SourceName(ctypes.Structure):
    _fields_ = [("header", _Header), ("gdi_name", ctypes.c_wchar * 32)]


class _TargetName(ctypes.Structure):
    _fields_ = [
        ("header", _Header),
        ("flags", ctypes.c_uint32),
        ("technology", ctypes.c_uint32),
        ("manufacturer", ctypes.c_uint16),
        ("product", ctypes.c_uint16),
        ("connector", ctypes.c_uint32),
        ("friendly_name", ctypes.c_wchar * 64),
        ("device_path", ctypes.c_wchar * 128),
    ]


class _SdrWhite(ctypes.Structure):
    _fields_ = [("header", _Header), ("level", ctypes.c_uint32)]


@dataclass(frozen=True)
class Display:
    """One connected screen."""

    # Stays the same across restarts, unlike the number Windows gives it.
    id: str
    name: str
    output: dxgi.Output
    # SDR white in scRGB units; only matters on an HDR desktop.
    sdr_white: float


def _info(request: ctypes.Structure, kind: int, adapter: _Luid, number: int) -> bool:
    header = request.header
    header.type, header.size = kind, ctypes.sizeof(request)
    header.adapter, header.id = adapter, number
    return ctypes.windll.user32.DisplayConfigGetDeviceInfo(ctypes.byref(header)) == 0


def _configuration() -> dict[str, tuple[str, str, float]]:
    """Per `\\\\.\\DISPLAYn`: device path, monitor name, SDR white."""
    user32 = ctypes.windll.user32
    paths_count, modes_count = ctypes.c_uint32(), ctypes.c_uint32()
    if user32.GetDisplayConfigBufferSizes(
        _ACTIVE_PATHS, ctypes.byref(paths_count), ctypes.byref(modes_count)
    ):
        return {}
    paths = (_Path * paths_count.value)()
    modes = (_Mode * modes_count.value)()
    if user32.QueryDisplayConfig(
        _ACTIVE_PATHS,
        ctypes.byref(paths_count),
        paths,
        ctypes.byref(modes_count),
        modes,
        None,
    ):
        return {}
    found = {}
    for path in paths[: paths_count.value]:
        source, target, white = _SourceName(), _TargetName(), _SdrWhite()
        if not _info(source, _SOURCE_NAME, path.source.adapter, path.source.id):
            continue
        named = _info(target, _TARGET_NAME, path.target.adapter, path.target.id)
        level = (
            white.level
            if _info(white, _SDR_WHITE, path.target.adapter, path.target.id)
            else 1000
        )
        found[source.gdi_name] = (
            target.device_path if named else "",
            target.friendly_name if named else "",
            level / 1000,
        )
    return found


def displays() -> list[Display]:
    """All screens, the primary one first."""
    configuration = _configuration()
    result = []
    for number, output in enumerate(dxgi.outputs(), 1):
        path, name, white = configuration.get(output.gdi_name, ("", "", 1.0))
        result.append(
            Display(path or output.gdi_name, name or f"Display {number}", output, white)
        )
    return sorted(result, key=lambda display: not display.output.primary)


class DesktopScreen:
    """The chosen screen. A missing one is reported, never replaced."""

    def __init__(self, chosen: Callable[[], str | None]) -> None:
        self._chosen = chosen
        self._duplication: dxgi.Duplication | None = None
        self._open_id: str | None = None
        self._last: Image.Image | None = None

    def _open(self) -> dxgi.Duplication:
        wanted = self._chosen()
        available = displays()
        for display in available:
            if wanted is None or display.id == wanted:
                self._open_id = wanted
                return dxgi.Duplication(display.output.gdi_name, display.sdr_white)
        raise CaptureFailed("display_missing")

    def _grab_once(self) -> Image.Image:
        duplication = self._duplication
        if duplication and (not duplication.current or self._chosen() != self._open_id):
            self.close()
            duplication = None
        if duplication is None:
            duplication = self._duplication = self._open()
        image = duplication.frame(0)
        deadline = time.monotonic() + _FIRST_FRAME_SECONDS
        while image is None and self._last is None and time.monotonic() < deadline:
            image = duplication.frame(100)
        if image is not None:
            self._last = image
        if self._last is None:
            raise CaptureFailed("capture_failed")
        return self._last

    def grab(self) -> Image.Image:
        # A mode change ends a capture; a new one usually works right away.
        for attempt in (1, 2):
            try:
                return self._grab_once()
            except CaptureFailed:
                self.close()
                raise
            except (OSError, LookupError) as err:
                _LOGGER.debug("Capture attempt %s: %s", attempt, err)
                self.close()
        raise CaptureFailed("capture_failed")

    def close(self) -> None:
        if self._duplication:
            self._duplication.close()
        self._duplication = None
        # Nothing old may ever be delivered later.
        self._last = None


def enable_dpi_awareness() -> None:
    """Real pixel sizes on scaled screens; needed for HDR capture as well."""
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
