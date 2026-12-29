"""The colour grid: a small, fixed-size colour summary of a picture.

This module is pure image math without any Home Assistant import. All functions
block and must run in the executor.
"""

from __future__ import annotations

import io
import math
from array import array
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageOps

COLUMNS = 32
ROWS = 18
GRID_BYTES = COLUMNS * ROWS * 3
FORMAT_VERSION = 1

# "Almost black": more than this share of the pixels stays at or below the level
# in every channel.
BLACK_LEVEL = 16
BLACK_SHARE = 0.98

MAX_PIXELS = 50_000_000
MAX_MARGIN_SUM = 0.9
FOLDER_FORMATS = ("JPEG", "PNG", "WEBP")
THUMBNAIL_SIZE = (160, 90)
# Largest picture a single fetch hands out.
PICTURE_SIZE = (480, 270)

# Sample fields shown in the preview: columns and rows, end excluded.
SAMPLE_FIELDS: tuple[tuple[range, range], ...] = (
    (range(9, 23), range(0, 6)),
    (range(23, 32), range(0, 9)),
    (range(23, 32), range(9, 18)),
    (range(9, 23), range(12, 18)),
    (range(0, 9), range(0, 18)),
)


class ImageError(Exception):
    """A picture cannot be used. `reason` is a short, stable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Margins:
    """Shares (0..1) of the picture that are cut off before anything else."""

    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0
    left: float = 0.0

    def __post_init__(self) -> None:
        values = (self.top, self.right, self.bottom, self.left)
        if any(not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("margins must be zero or positive")
        if (
            self.top + self.bottom > MAX_MARGIN_SUM
            or self.left + self.right > MAX_MARGIN_SUM
        ):
            raise ValueError("margins leave no picture")


@dataclass(frozen=True)
class Raster:
    """A colour grid: rows from the top, each cell three sRGB bytes."""

    grid: bytes
    black: bool


def _to_linear(value: int) -> float:
    channel = value / 255
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def _to_srgb(value: float) -> int:
    value = min(max(value, 0.0), 1.0)
    if value <= 0.0031308:
        channel = value * 12.92
    else:
        channel = 1.055 * value ** (1 / 2.4) - 0.055
    return round(channel * 255)


_LINEAR = [_to_linear(v) for v in range(256)]


def _convert_colors(image: Image.Image) -> Image.Image:
    """Return an RGB picture in sRGB, honouring an embedded colour profile."""
    profile = image.info.get("icc_profile")
    if image.mode.startswith(("I", "F")):
        # 16 bit gray: a plain convert would clip instead of scaling.
        scale = 1 / 256 if image.mode.startswith("I") else 1
        return image.point(lambda v: v * scale, "L").convert("RGB")
    if image.mode in ("P", "1"):
        image = image.convert("RGB")
    if profile and image.mode in ("RGB", "CMYK", "L", "LAB"):
        try:
            converted = ImageCms.profileToProfile(
                image,
                ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            )
            if converted is not None:
                return converted
        except ImageCms.PyCMSError, OSError, ValueError:
            pass  # A broken profile is ignored; the values are read as sRGB.
    return image.convert("RGB")


def _flatten(image: Image.Image) -> Image.Image:
    """Turn any picture into opaque sRGB. Transparent areas count as black."""
    transparent = image.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (
        "transparency" in image.info
    )
    if not transparent:
        return _convert_colors(image)
    profile = image.info.get("icc_profile")
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    color = rgba.convert("RGB")
    if profile:
        color.info["icc_profile"] = profile
    color = _convert_colors(color)
    return Image.composite(color, Image.new("RGB", color.size), alpha)


def decode(data: bytes, formats: Sequence[str] = FOLDER_FORMATS) -> Image.Image:
    """Decode a picture into upright sRGB, refusing oversized or broken input."""
    try:
        with Image.open(io.BytesIO(data), formats=list(formats)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ImageError("too_many_pixels")
            source.load()
            upright = ImageOps.exif_transpose(source)
            return _flatten(upright)
    except ImageError:
        raise
    except Image.DecompressionBombError as err:
        raise ImageError("too_many_pixels") from err
    except Exception as err:  # Pillow raises many types for damaged files.
        raise ImageError("broken") from err


def crop_margins(image: Image.Image, margins: Margins) -> Image.Image:
    """Cut the margins off."""
    width, height = image.size
    left = min(round(width * margins.left), width - 1)
    top = min(round(height * margins.top), height - 1)
    right = max(width - round(width * margins.right), left + 1)
    bottom = max(height - round(height * margins.bottom), top + 1)
    if (left, top, right, bottom) == (0, 0, width, height):
        return image
    return image.crop((left, top, right, bottom))


def crop_to_16_9(image: Image.Image) -> Image.Image:
    """Cut the middle 16:9 part out of a picture."""
    width, height = image.size
    if width * 9 > height * 16:
        wanted = max(round(height * 16 / 9), 1)
        left = (width - wanted) // 2
        return image.crop((left, 0, left + wanted, height))
    if width * 9 < height * 16:
        wanted = max(round(width * 9 / 16), 1)
        top = (height - wanted) // 2
        return image.crop((0, top, width, top + wanted))
    return image


def compute_grid(image: Image.Image) -> bytes:
    """Average every cell in linear light and return it as sRGB bytes.

    The picture is processed one grid row at a time, which keeps the memory for
    the floating point copies small even for very large pictures.
    """
    width, height = image.size
    result = bytearray()
    for row in range(ROWS):
        top = min(row * height // ROWS, height - 1)
        bottom = max((row + 1) * height // ROWS, top + 1)
        strip = image.crop((0, top, width, bottom))
        channels = [
            array(
                "f",
                band.point(_LINEAR, "F")
                .resize((COLUMNS, 1), Image.Resampling.BOX)
                .tobytes(),
            )
            for band in strip.split()
        ]
        for column in range(COLUMNS):
            result.extend(_to_srgb(channel[column]) for channel in channels)
    return bytes(result)


def is_black(image: Image.Image) -> bool:
    """Tell whether the picture is almost completely black."""
    red, green, blue = image.split()
    brightest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    dark = sum(brightest.histogram()[: BLACK_LEVEL + 1])
    return dark > BLACK_SHARE * image.width * image.height


def raster_of(image: Image.Image) -> Raster:
    """Build the colour grid of an already prepared RGB picture."""
    return Raster(grid=compute_grid(image), black=is_black(image))


def thumbnail_jpeg(image: Image.Image) -> bytes:
    """Return a small preview of a prepared (16:9) picture."""
    small = image.resize(THUMBNAIL_SIZE, Image.Resampling.LANCZOS, reducing_gap=3.0)
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=75)
    return buffer.getvalue()


def picture_jpeg(image: Image.Image) -> tuple[bytes, int, int]:
    """Shrink a picture to at most PICTURE_SIZE; returns JPEG, width, height."""
    small = image.copy()
    small.thumbnail(PICTURE_SIZE, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=80)
    return buffer.getvalue(), small.width, small.height


def grid_picture(grid: bytes) -> tuple[bytes, int, int]:
    """The grid as a picture with hard cell edges; returns PNG, width, height."""
    image = Image.frombytes("RGB", (COLUMNS, ROWS), grid)
    big = image.resize(PICTURE_SIZE, Image.Resampling.NEAREST)
    return _png(big), big.width, big.height


def contact_sheet(
    thumbnails: Sequence[bytes | None], first_number: int, columns: int = 6
) -> bytes:
    """Put small previews next to each other, each with its number (JPEG)."""
    width, height = THUMBNAIL_SIZE
    rows = max(math.ceil(len(thumbnails) / columns), 1)
    sheet = Image.new("RGB", (columns * width, rows * height), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    for index, data in enumerate(thumbnails):
        x, y = index % columns * width, index // columns * height
        if data:
            with Image.open(io.BytesIO(data), formats=["JPEG"]) as small:
                sheet.paste(small, (x, y))
        label = str(first_number + index)
        right = draw.textlength(label, font_size=16) + x + 10
        draw.rectangle((x + 2, y + 2, right, y + 24), fill=(0, 0, 0))
        draw.text((x + 6, y + 4), label, fill=(255, 255, 255), font_size=16)
    buffer = io.BytesIO()
    sheet.save(buffer, "JPEG", quality=75)
    return buffer.getvalue()


def field_color(grid: bytes, columns: range, rows: range) -> tuple[int, int, int]:
    """Average a block of grid cells in linear light."""
    sums = [0.0, 0.0, 0.0]
    for row in rows:
        for column in columns:
            offset = (row * COLUMNS + column) * 3
            for channel in range(3):
                sums[channel] += _LINEAR[grid[offset + channel]]
    count = len(columns) * len(rows)
    red, green, blue = (_to_srgb(total / count) for total in sums)
    return red, green, blue


def render_preview(grid: bytes | None) -> bytes:
    """Draw the grid as tiles with the five sample fields next to it (PNG).

    Without a grid the picture is an empty gray area.
    """
    if grid and len(grid) != GRID_BYTES:
        raise ValueError("unexpected grid size")
    tile, gap, swatch = 20, 16, 72
    canvas = Image.new(
        "RGB", (COLUMNS * tile + gap + swatch, ROWS * tile), (24, 24, 24)
    )
    if not grid:
        return _png(canvas)
    draw = ImageDraw.Draw(canvas)
    for row in range(ROWS):
        for column in range(COLUMNS):
            offset = (row * COLUMNS + column) * 3
            x, y = column * tile, row * tile
            draw.rectangle(
                (x, y, x + tile - 2, y + tile - 2),
                fill=tuple(grid[offset : offset + 3]),
            )
    left = COLUMNS * tile + gap
    for index, (columns, rows) in enumerate(SAMPLE_FIELDS):
        color = field_color(grid, columns, rows)
        top = index * swatch
        draw.rectangle((left, top + 2, left + swatch - 1, top + swatch - 3), fill=color)
        luminance = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
        draw.text(
            (left + 8, top + 8),
            str(index + 1),
            fill=(0, 0, 0) if luminance > 140 else (255, 255, 255),
            font_size=18,
        )
    return _png(canvas)


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
