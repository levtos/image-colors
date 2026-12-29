"""The program's picture conversion, with artificial screen memory."""

import numpy as np
import pytest
from bildfarben_pc import frames
from PIL import Image

from custom_components.image_colors.raster import decode, raster_of

from .helpers import BLUE, GREEN, RED, encode, solid


def pattern() -> Image.Image:
    random = np.random.default_rng(29)
    blocks = random.integers(0, 256, (18, 32, 3), dtype=np.uint8)
    return Image.fromarray(blocks, "RGB").resize((643, 361), Image.Resampling.BILINEAR)


def bgra(image: Image.Image, padding: int = 0) -> tuple[bytes, int]:
    """Screen memory: blue first, rows possibly longer than the picture."""
    rgb = np.asarray(image)
    height, width, _ = rgb.shape
    memory = np.full((height, width + padding, 4), 7, dtype=np.uint8)
    memory[:, :width, :3] = rgb[:, :, ::-1]
    return memory.tobytes(), (width + padding) * 4


def scrgb(rgb: np.ndarray, padding: int = 0) -> tuple[bytes, int]:
    height, width, _ = rgb.shape
    memory = np.full((height, width + padding, 4), 9, dtype=np.float16)
    memory[:, :width, :3] = rgb
    return memory.tobytes(), (width + padding) * 8


def converted(colour: tuple[float, float, float], white: float = 2.5) -> tuple:
    data, pitch = scrgb(np.array([[colour]], dtype=np.float16), padding=3)
    return frames.from_scrgb(data, 1, 1, pitch, white).getpixel((0, 0))


@pytest.mark.parametrize("padding", [0, 13])
def test_screen_memory_gives_the_same_grid_as_a_picture_file(padding):
    image = pattern()
    data, pitch = bgra(image, padding)
    seen = frames.from_bgra(data, *image.size, pitch)
    assert seen.tobytes() == image.tobytes()
    assert raster_of(seen).grid == raster_of(decode(encode(image, "PNG"))).grid


def test_sdr_content_survives_an_hdr_desktop():
    values = np.arange(256) / 255
    linear = np.where(
        values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4
    )
    rgb = np.repeat((linear * 2.5).astype(np.float32)[None, :, None], 3, axis=2)
    data, pitch = scrgb(rgb.astype(np.float16), padding=5)
    result = np.asarray(frames.from_scrgb(data, 256, 1, pitch, 2.5), dtype=int)
    assert np.abs(result[0, :, 0] - np.arange(256)).max() <= 1


def test_highlights_keep_their_hue():
    assert converted((2.5, 2.5, 2.5)) == (255, 255, 255)
    assert converted((10.0, 10.0, 10.0)) == (255, 255, 255)
    red, green, blue = converted((10.0, 5.0, 0.0))
    assert red == 255 and 180 < green < 195 and blue == 0


def test_colours_outside_srgb_and_broken_values():
    assert converted((-0.5, 2.5, -0.1)) == GREEN
    assert converted((float("nan"), 0.0, float("inf"))) == BLUE
    assert converted((0.0, 0.0, 0.0)) == (0, 0, 0)


@pytest.mark.parametrize(
    ("rotation", "corner"), [(1, (0, 0)), (2, (1, 0)), (3, (3, 1)), (4, (0, 3))]
)
def test_a_turned_screen_is_stood_up(rotation, corner):
    native = solid((0, 0, 0), (4, 2))
    native.putpixel((0, 0), RED)
    turned = frames.upright(native, rotation)
    assert turned.size == ((2, 4) if rotation in (2, 4) else (4, 2))
    assert turned.getpixel(corner) == RED
