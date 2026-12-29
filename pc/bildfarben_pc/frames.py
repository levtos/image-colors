"""Turn the raw memory of a captured screen into an upright sRGB picture."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image

# DXGI_MODE_ROTATION: how the picture has to be turned to look upright.
_ROTATIONS = {
    2: Image.Transpose.ROTATE_270,  # a quarter turn clockwise
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.ROTATE_90,
}

# Linear light (0..1) to sRGB bytes.
_STEPS = 4096
_linear = np.linspace(0.0, 1.0, _STEPS)
_ENCODE = np.round(
    np.where(
        _linear <= 0.0031308, _linear * 12.92, 1.055 * _linear ** (1 / 2.4) - 0.055
    )
    * 255
).astype(np.uint8)
# Every possible half float, by its bit pattern.
_HALVES = np.arange(65536, dtype=np.uint16).view(np.float16).astype(np.float32)


def upright(image: Image.Image, rotation: int) -> Image.Image:
    turn = _ROTATIONS.get(rotation)
    return image.transpose(turn) if turn is not None else image


def from_bgra(data: bytes, width: int, height: int, pitch: int) -> Image.Image:
    """An ordinary (SDR) desktop: eight bits each of blue, green, red, unused."""
    return Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", pitch, 1)


def _encode(linear: np.ndarray) -> np.ndarray:
    """sRGB bytes of linear light that is already within 0..1."""
    return _ENCODE[(linear * (_STEPS - 1) + 0.5).astype(np.uint16)]


@lru_cache(maxsize=4)
def _table(white: float) -> tuple[np.ndarray, np.ndarray]:
    """For each half float: its light relative to white, and its sRGB byte."""
    with np.errstate(invalid="ignore"):
        linear = np.nan_to_num(_HALVES / white, nan=0.0, posinf=1e4, neginf=0.0)
    # Colours outside sRGB are negative here.
    linear = np.clip(linear, 0.0, 1e4).astype(np.float32)
    return linear, _encode(np.minimum(linear, 1.0))


def from_scrgb(
    data: bytes, width: int, height: int, pitch: int, white: float
) -> Image.Image:
    """An HDR desktop: linear half floats, `white` being the SDR white level.

    Everything up to SDR white keeps its colour. Brighter pixels are scaled down
    as a whole, so a highlight keeps its hue instead of turning yellow or cyan.
    """
    values = np.frombuffer(data, dtype=np.uint16, count=pitch // 2 * height)
    bits = values.reshape(height, pitch // 2)[:, : width * 4]
    bits = bits.reshape(height, width, 4)[:, :, :3]
    white = max(white, 1e-3)
    linear, encoded = _table(white)
    result = encoded.take(bits)
    # The bit patterns of positive half floats rise with their values.
    above = (bits > np.float16(white).view(np.uint16)) & (bits <= 0x7C00)
    bright = above.any(axis=2)
    if bright.any():
        pixels = linear.take(bits[bright])
        result[bright] = _encode(pixels / pixels.max(axis=1, keepdims=True))
    return Image.fromarray(result, "RGB")
