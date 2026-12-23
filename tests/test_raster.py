import io

import pytest
from PIL import Image, ImageCms, ImageDraw

from custom_components.image_colors import raster

from .helpers import BLACK, BLUE, GREEN, RED, WHITE, cell, encode, picture, solid


def grid_of(data: bytes, margins=None, folder=False) -> bytes:
    image = raster.decode(data)
    image = raster.crop_margins(image, margins or raster.Margins())
    if folder:
        image = raster.crop_to_16_9(image)
    return raster.compute_grid(image)


def test_grid_has_the_fixed_format():
    grid = grid_of(picture(RED, size=(1920, 1080)))
    assert len(grid) == raster.GRID_BYTES == 1728
    assert grid == bytes(RED) * 576


def test_cells_are_read_row_by_row_from_the_top_left():
    image = solid(BLACK, (320, 180))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 9, 9), fill=RED)
    draw.rectangle((310, 0, 319, 9), fill=GREEN)
    draw.rectangle((0, 170, 9, 179), fill=BLUE)
    grid = grid_of(encode(image))
    assert cell(grid, 0, 0) == RED
    assert cell(grid, 31, 0) == GREEN
    assert cell(grid, 0, 17) == BLUE
    assert cell(grid, 31, 17) == BLACK
    assert grid[:3] == bytes(RED)


def test_mean_is_taken_in_linear_light():
    image = solid(BLACK, (64, 36))
    draw = ImageDraw.Draw(image)
    for x in range(0, 64, 2):
        draw.line((x, 0, x, 35), fill=WHITE)
    # Half white, half black is 188 in sRGB, not the naive 128.
    assert cell(grid_of(encode(image)), 5, 5) == (188, 188, 188)


@pytest.mark.parametrize("size", [(1, 1), (7, 5), (333, 101), (3840, 2160)])
def test_any_picture_size_works(size):
    assert grid_of(picture(GREEN, size=size)) == bytes(GREEN) * 576


def test_margins_are_cut_before_scaling():
    image = solid(BLUE, (400, 200))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 399, 19), fill=RED)  # 10 % top
    draw.rectangle((0, 160, 399, 199), fill=RED)  # 20 % bottom
    draw.rectangle((0, 0, 19, 199), fill=RED)  # 5 % left
    draw.rectangle((340, 0, 399, 199), fill=RED)  # 15 % right
    margins = raster.Margins(top=0.1, right=0.15, bottom=0.2, left=0.05)
    assert grid_of(encode(image), margins) == bytes(BLUE) * 576


@pytest.mark.parametrize(
    "values",
    [{"top": -0.1}, {"top": 0.5, "bottom": 0.45}, {"left": float("nan")}],
)
def test_impossible_margins_are_refused(values):
    with pytest.raises(ValueError):
        raster.Margins(**values)


@pytest.mark.parametrize("size", [(400, 180), (320, 320)])
def test_folder_pictures_are_cut_to_16_9_in_the_middle(size):
    image = solid(RED, size)
    inner = (320, 180)
    left, top = (size[0] - inner[0]) // 2, (size[1] - inner[1]) // 2
    image.paste(solid(GREEN, inner), (left, top))
    assert grid_of(encode(image), folder=True) == bytes(GREEN) * 576


def test_exif_rotation_is_applied():
    stored = solid(BLUE, (180, 320))
    ImageDraw.Draw(stored).rectangle((0, 0, 179, 159), fill=RED)
    exif = Image.Exif()
    exif[0x0112] = 6  # show rotated 90 degrees clockwise
    grid = grid_of(encode(stored, "PNG", exif=exif))
    # The stored top half ends up on the right.
    assert cell(grid, 31, 9) == RED
    assert cell(grid, 0, 9) == BLUE


def test_embedded_colour_profile_is_converted(monkeypatch):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    used = []
    real = ImageCms.profileToProfile

    def spy(image, source, target, **kwargs):
        used.append(kwargs["outputMode"])
        return real(image, source, target, **kwargs)

    monkeypatch.setattr(ImageCms, "profileToProfile", spy)
    data = encode(solid((200, 100, 50)), "PNG", icc_profile=profile)
    assert cell(grid_of(data), 0, 0) == (200, 100, 50)
    assert used == ["RGB"]


def test_broken_colour_profile_is_ignored():
    data = encode(solid(RED), "PNG", icc_profile=b"not a profile")
    assert grid_of(data) == bytes(RED) * 576


def test_transparent_areas_count_as_black():
    data = encode(Image.new("RGBA", (64, 36), (255, 255, 255, 0)))
    assert grid_of(data) == bytes(576 * 3)


@pytest.mark.parametrize("mode", ["L", "P", "1"])
def test_other_colour_modes(mode):
    data = encode(solid(WHITE).convert(mode))
    assert grid_of(data) == bytes(WHITE) * 576


def test_16_bit_gray_is_scaled_not_clipped():
    data = encode(Image.new("I;16", (64, 36), 32768))
    assert cell(grid_of(data), 0, 0) == (128, 128, 128)


def test_cmyk_jpeg():
    data = encode(Image.new("CMYK", (64, 36), (0, 0, 0, 0)), "JPEG")
    assert cell(grid_of(data), 0, 0) == (255, 255, 255)


def _with_bright_pixels(count: int, level=200) -> Image.Image:
    image = solid((16, 16, 16), (100, 100))
    for index in range(count):
        image.putpixel((index % 100, index // 100), (level, 0, 0))
    return image


def test_black_needs_more_than_98_percent_dark_pixels():
    assert raster.is_black(_with_bright_pixels(199))
    assert not raster.is_black(_with_bright_pixels(200))


def test_black_checks_every_channel():
    assert raster.is_black(solid((16, 16, 16)))
    assert not raster.is_black(solid((0, 17, 0)))
    assert not raster.is_black(solid((0, 0, 17)))


def test_raster_of_black_picture_keeps_the_grid():
    result = raster.raster_of(raster.decode(picture((10, 10, 10))))
    assert result.black
    assert result.grid == bytes((10, 10, 10)) * 576


@pytest.mark.parametrize("data", [b"", b"nonsense", picture()[:40]])
def test_damaged_pictures_are_refused(data):
    with pytest.raises(raster.ImageError) as error:
        raster.decode(data)
    assert error.value.reason == "broken"


def test_unsupported_formats_are_refused():
    with pytest.raises(raster.ImageError):
        raster.decode(picture(fmt="BMP"))
    with pytest.raises(raster.ImageError):
        raster.decode(picture(fmt="PNG"), formats=("JPEG",))


def test_oversized_pictures_are_refused(monkeypatch):
    monkeypatch.setattr(raster, "MAX_PIXELS", 100)
    with pytest.raises(raster.ImageError) as error:
        raster.decode(picture())
    assert error.value.reason == "too_many_pixels"


def test_thumbnail_is_a_small_jpeg():
    image = raster.decode(picture(size=(1280, 720)))
    with Image.open(io.BytesIO(raster.thumbnail_jpeg(image))) as small:
        assert small.format == "JPEG"
        assert small.size == raster.THUMBNAIL_SIZE


def test_sample_fields_match_the_contract():
    spans = [(c.start, c.stop, r.start, r.stop) for c, r in raster.SAMPLE_FIELDS]
    assert spans == [
        (9, 23, 0, 6),
        (23, 32, 0, 9),
        (23, 32, 9, 18),
        (9, 23, 12, 18),
        (0, 9, 0, 18),
    ]


def test_preview_shows_tiles_and_sample_fields():
    image = solid(BLACK, (320, 180))
    ImageDraw.Draw(image).rectangle((0, 0, 89, 179), fill=BLUE)  # field 5
    png = raster.render_preview(grid_of(encode(image)))
    with Image.open(io.BytesIO(png)) as preview:
        assert preview.format == "PNG"
        assert preview.size == (728, 360)
        assert preview.getpixel((5, 5)) == BLUE
        assert preview.getpixel((720, 4 * 72 + 60)) == BLUE  # swatch 5
        assert preview.getpixel((720, 60)) == BLACK  # swatch 1


def test_preview_refuses_a_wrong_grid():
    with pytest.raises(ValueError):
        raster.render_preview(b"123")
