"""Artificial pictures for tests. No real images are used anywhere."""

import io

from PIL import Image

from custom_components.image_colors.raster import COLUMNS

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


def solid(color, size=(320, 180), mode="RGB") -> Image.Image:
    return Image.new(mode, size, color)


def encode(image: Image.Image, fmt="PNG", **params) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, fmt, **params)
    return buffer.getvalue()


def picture(color=RED, size=(320, 180), fmt="PNG") -> bytes:
    return encode(solid(color, size), fmt)


def cell(grid: bytes, column: int, row: int) -> tuple[int, int, int]:
    offset = (row * COLUMNS + column) * 3
    red, green, blue = grid[offset : offset + 3]
    return red, green, blue
