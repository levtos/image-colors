"""DXGI Desktop Duplication through ctypes (Windows only).

The same public interface screen recorders use: nothing is injected into other
processes, no overlay is drawn and no administrator rights are needed.
"""

from __future__ import annotations

import ctypes
import time
import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image

from . import frames

_HRESULT = ctypes.c_long
_UINT = wintypes.UINT
_VOID = ctypes.c_void_p

_NOT_FOUND = 0x887A0002
_ACCESS_LOST = 0x887A0026
_WAIT_TIMEOUT = 0x887A0027

_FORMAT_HALF = 10  # DXGI_FORMAT_R16G16B16A16_FLOAT
_FORMAT_BGRA = 87  # DXGI_FORMAT_B8G8R8A8_UNORM
_HDR_COLOR_SPACE = 12  # DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020
# Asked at once, a new capture hands out an empty, black picture.
_SETTLE_SECONDS = 0.05


class DXGIError(OSError):
    def __init__(self, code: int) -> None:
        super().__init__(f"DXGI error 0x{code & 0xFFFFFFFF:08X}")
        self.code = code & 0xFFFFFFFF


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_byte * 16)]

    @classmethod
    def of(cls, text: str) -> _GUID:
        return cls((ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))


_IID_FACTORY1 = _GUID.of("770aae78-f26f-4dba-a829-253c83d1b387")
_IID_OUTPUT1 = _GUID.of("00cddea8-939b-4b83-a340-a685226666cc")
_IID_OUTPUT5 = _GUID.of("80a07424-ab52-42eb-833c-0c42fd282d98")
_IID_OUTPUT6 = _GUID.of("068346e8-aaec-4b84-add7-137f513f77a1")
_IID_TEXTURE2D = _GUID.of("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class _OutputDesc(ctypes.Structure):
    _fields_ = [
        ("DeviceName", ctypes.c_wchar * 32),
        ("DesktopCoordinates", wintypes.RECT),
        ("AttachedToDesktop", wintypes.BOOL),
        ("Rotation", _UINT),
        ("Monitor", _VOID),
    ]


class _OutputDesc1(ctypes.Structure):
    _fields_ = _OutputDesc._fields_ + [
        ("BitsPerColor", _UINT),
        ("ColorSpace", _UINT),
        ("Primaries", ctypes.c_float * 8),
        ("Luminance", ctypes.c_float * 3),
    ]


class _FrameInfo(ctypes.Structure):
    _fields_ = [
        ("LastPresentTime", ctypes.c_longlong),
        ("LastMouseUpdateTime", ctypes.c_longlong),
        ("AccumulatedFrames", _UINT),
        ("RectsCoalesced", wintypes.BOOL),
        ("ProtectedContentMaskedOut", wintypes.BOOL),
        ("PointerPosition", wintypes.LONG * 2),
        ("PointerVisible", wintypes.BOOL),
        ("TotalMetadataBufferSize", _UINT),
        ("PointerShapeBufferSize", _UINT),
    ]


class _TextureDesc(ctypes.Structure):
    _fields_ = [
        ("Width", _UINT),
        ("Height", _UINT),
        ("MipLevels", _UINT),
        ("ArraySize", _UINT),
        ("Format", _UINT),
        ("SampleCount", _UINT),
        ("SampleQuality", _UINT),
        ("Usage", _UINT),
        ("BindFlags", _UINT),
        ("CPUAccessFlags", _UINT),
        ("MiscFlags", _UINT),
    ]


class _Mapped(ctypes.Structure):
    _fields_ = [("data", _VOID), ("RowPitch", _UINT), ("DepthPitch", _UINT)]


def _method(pointer: _VOID, index: int, restype, *argtypes):
    """The method at `index` in the table of a COM object."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(_VOID))).contents
    prototype = ctypes.WINFUNCTYPE(restype, _VOID, *argtypes)
    function = prototype(table[index])
    return lambda *arguments: function(pointer, *arguments)


def _check(code: int) -> None:
    if code < 0:
        raise DXGIError(code)


def _release(pointer: _VOID) -> None:
    if pointer:
        _method(pointer, 2, ctypes.c_ulong)()
        pointer.value = None


def _query(pointer: _VOID, iid: _GUID) -> _VOID:
    result = _VOID()
    query = _method(pointer, 0, _HRESULT, ctypes.POINTER(_GUID), ctypes.POINTER(_VOID))
    _check(query(ctypes.byref(iid), ctypes.byref(result)))
    return result


def _factory() -> _VOID:
    factory = _VOID()
    create = ctypes.windll.dxgi.CreateDXGIFactory1
    create.restype = _HRESULT
    _check(create(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory)))
    return factory


def _enumerate(parent: _VOID, index: int) -> Iterator[_VOID]:
    """Adapters of a factory or outputs of an adapter."""
    number = 0
    while True:
        child = _VOID()
        method = _method(parent, index, _HRESULT, _UINT, ctypes.POINTER(_VOID))
        code = method(number, ctypes.byref(child))
        if code & 0xFFFFFFFF == _NOT_FOUND:
            return
        _check(code)
        try:
            yield child
        finally:
            _release(child)
        number += 1


def _describe(output: _VOID) -> _OutputDesc:
    desc = _OutputDesc()
    get = _method(output, 7, _HRESULT, ctypes.POINTER(_OutputDesc))
    _check(get(ctypes.byref(desc)))
    return desc


@dataclass(frozen=True)
class Output:
    """A screen as the desktop knows it."""

    gdi_name: str
    left: int
    top: int
    width: int
    height: int

    @property
    def primary(self) -> bool:
        return (self.left, self.top) == (0, 0)


@contextmanager
def _walk() -> Iterator[Generator[tuple[_VOID, _VOID, _OutputDesc]]]:
    factory = _factory()

    def pairs() -> Generator[tuple[_VOID, _VOID, _OutputDesc]]:
        for adapter in _enumerate(factory, 12):
            for output in _enumerate(adapter, 7):
                desc = _describe(output)
                if desc.AttachedToDesktop:
                    yield adapter, output, desc

    walking = pairs()
    try:
        yield walking
    finally:
        walking.close()
        _release(factory)


def outputs() -> list[Output]:
    with _walk() as found:
        return [
            Output(
                desc.DeviceName,
                desc.DesktopCoordinates.left,
                desc.DesktopCoordinates.top,
                desc.DesktopCoordinates.right - desc.DesktopCoordinates.left,
                desc.DesktopCoordinates.bottom - desc.DesktopCoordinates.top,
            )
            for _, _, desc in found
        ]


class Duplication:
    """The picture of one output."""

    def __init__(self, gdi_name: str, sdr_white: float) -> None:
        self._sdr_white = sdr_white
        self._factory = _VOID()
        self._device = _VOID()
        self._context = _VOID()
        self._duplication = _VOID()
        self._staging = _VOID()
        self._staging_shape: tuple[int, int, int] = (0, 0, 0)
        self._rotation = 1
        self.hdr = False
        try:
            self._open(gdi_name)
        except BaseException:
            self.close()
            raise
        time.sleep(_SETTLE_SECONDS)

    def _open(self, gdi_name: str) -> None:
        self._factory = _factory()
        for adapter in _enumerate(self._factory, 12):
            for output in _enumerate(adapter, 7):
                desc = _describe(output)
                if desc.AttachedToDesktop and desc.DeviceName == gdi_name:
                    self._rotation = desc.Rotation
                    self._create_device(adapter)
                    self.hdr = self._is_hdr(output)
                    self._duplicate(output)
                    return
        raise LookupError("screen not found")

    def _create_device(self, adapter: _VOID) -> None:
        create = ctypes.windll.d3d11.D3D11CreateDevice
        create.restype = _HRESULT
        create.argtypes = [
            _VOID,
            _UINT,
            _VOID,
            _UINT,
            _VOID,
            _UINT,
            _UINT,
            ctypes.POINTER(_VOID),
            _VOID,
            ctypes.POINTER(_VOID),
        ]
        # An explicit adapter needs driver type "unknown" (0); SDK version 7.
        _check(
            create(
                adapter,
                0,
                None,
                0,
                None,
                0,
                7,
                ctypes.byref(self._device),
                None,
                ctypes.byref(self._context),
            )
        )

    @staticmethod
    def _is_hdr(output: _VOID) -> bool:
        try:
            output6 = _query(output, _IID_OUTPUT6)
        except DXGIError:
            return False
        try:
            desc = _OutputDesc1()
            get = _method(output6, 27, _HRESULT, ctypes.POINTER(_OutputDesc1))
            _check(get(ctypes.byref(desc)))
            return desc.ColorSpace == _HDR_COLOR_SPACE
        finally:
            _release(output6)

    def _duplicate(self, output: _VOID) -> None:
        if self.hdr:
            # Ask for the untouched half floats, so highlights are not clipped.
            output5 = _query(output, _IID_OUTPUT5)
            try:
                formats = (_UINT * 2)(_FORMAT_HALF, _FORMAT_BGRA)
                duplicate = _method(
                    output5,
                    26,
                    _HRESULT,
                    _VOID,
                    _UINT,
                    _UINT,
                    ctypes.POINTER(_UINT),
                    ctypes.POINTER(_VOID),
                )
                _check(
                    duplicate(
                        self._device,
                        0,
                        len(formats),
                        formats,
                        ctypes.byref(self._duplication),
                    )
                )
                return
            finally:
                _release(output5)
        output1 = _query(output, _IID_OUTPUT1)
        try:
            duplicate = _method(output1, 22, _HRESULT, _VOID, ctypes.POINTER(_VOID))
            _check(duplicate(self._device, ctypes.byref(self._duplication)))
        finally:
            _release(output1)

    @property
    def current(self) -> bool:
        """False once screens or their modes changed."""
        return bool(_method(self._factory, 13, wintypes.BOOL)())

    def frame(self, timeout_ms: int) -> Image.Image | None:
        """The picture if the screen showed one since the last call, else None."""
        info = _FrameInfo()
        resource = _VOID()
        acquire = _method(
            self._duplication,
            8,
            _HRESULT,
            _UINT,
            ctypes.POINTER(_FrameInfo),
            ctypes.POINTER(_VOID),
        )
        code = acquire(timeout_ms, ctypes.byref(info), ctypes.byref(resource))
        if code & 0xFFFFFFFF == _WAIT_TIMEOUT:
            return None
        _check(code)
        try:
            # No presentation time: only the mouse moved, or nothing is there yet.
            if not info.LastPresentTime:
                return None
            texture = _query(resource, _IID_TEXTURE2D)
            try:
                image = self._read(texture)
            finally:
                _release(texture)
            return image
        finally:
            _release(resource)
            _method(self._duplication, 14, _HRESULT)()

    def _read(self, texture: _VOID) -> Image.Image:
        desc = _TextureDesc()
        _method(texture, 10, None, ctypes.POINTER(_TextureDesc))(ctypes.byref(desc))
        self._prepare_staging(desc)
        _method(self._context, 47, None, _VOID, _VOID)(self._staging, texture)
        mapped = _Mapped()
        map_ = _method(
            self._context,
            14,
            _HRESULT,
            _VOID,
            _UINT,
            _UINT,
            _UINT,
            ctypes.POINTER(_Mapped),
        )
        _check(map_(self._staging, 0, 1, 0, ctypes.byref(mapped)))
        try:
            data = ctypes.string_at(mapped.data, mapped.RowPitch * desc.Height)
        finally:
            _method(self._context, 15, None, _VOID, _UINT)(self._staging, 0)
        if desc.Format == _FORMAT_HALF:
            image = frames.from_scrgb(
                data, desc.Width, desc.Height, mapped.RowPitch, self._sdr_white
            )
        else:
            image = frames.from_bgra(data, desc.Width, desc.Height, mapped.RowPitch)
        return frames.upright(image, self._rotation)

    def _prepare_staging(self, desc: _TextureDesc) -> None:
        """A texture in ordinary memory, to read the picture from."""
        shape = (desc.Width, desc.Height, desc.Format)
        if self._staging and shape == self._staging_shape:
            return
        _release(self._staging)
        wanted = _TextureDesc(
            desc.Width,
            desc.Height,
            1,
            1,
            desc.Format,
            1,
            0,
            3,  # D3D11_USAGE_STAGING
            0,
            0x20000,  # D3D11_CPU_ACCESS_READ
            0,
        )
        create = _method(
            self._device,
            5,
            _HRESULT,
            ctypes.POINTER(_TextureDesc),
            _VOID,
            ctypes.POINTER(_VOID),
        )
        _check(create(ctypes.byref(wanted), None, ctypes.byref(self._staging)))
        self._staging_shape = shape

    def close(self) -> None:
        for pointer in (
            self._staging,
            self._duplication,
            self._context,
            self._device,
            self._factory,
        ):
            _release(pointer)
