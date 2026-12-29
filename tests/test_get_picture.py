"""The action that fetches one small picture."""

import asyncio
import base64
import io
import json
import logging

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from PIL import Image

from custom_components.image_colors import tv
from custom_components.image_colors.const import DOMAIN
from custom_components.image_colors.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import TV_ENTITY, settle, switch
from .folders import THREE, setup_folder
from .helpers import BLACK, RED, picture

SENSOR = "sensor.test_colour_grid"


async def get_picture(hass) -> dict:
    response = await hass.services.async_call(
        DOMAIN,
        "get_picture",
        {"entity_id": SENSOR},
        blocking=True,
        return_response=True,
    )
    return response[SENSOR]


async def reason(hass) -> str:
    with pytest.raises(HomeAssistantError) as error:
        await get_picture(hass)
    return error.value.translation_key


def pixels(answer: dict) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(answer["image"]))).convert("RGB")


async def test_one_small_picture(hass, tv_entry, fake_tv):
    fake_tv.picture = picture(RED, (960, 540), "JPEG")
    before = hass.states.get(SENSOR)

    answer = await get_picture(hass)

    assert (answer["width"], answer["height"]) == (480, 270)
    assert answer["content_type"] == "image/jpeg"
    assert answer["source_type"] == "tv"
    assert answer["black"] is False and answer["reason"] is None
    assert pixels(answer).size == (480, 270)
    assert pixels(answer).getpixel((10, 10))[0] > 240
    # Neither the grid nor the switch changed.
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR) == before
    assert hass.states.get("switch.test_active").state == "off"
    assert fake_tv.commands == 1


async def test_margins_do_not_cut_the_picture(hass, tv_entry, fake_tv):
    fake_tv.picture = picture(RED, (320, 180), "JPEG")
    hass.config_entries.async_update_entry(tv_entry, options={"margin_top": 40})
    answer = await get_picture(hass)
    assert (answer["width"], answer["height"]) == (320, 180)


async def test_a_black_picture_says_so(hass, tv_entry, fake_tv):
    fake_tv.picture = picture(BLACK, fmt="JPEG")
    answer = await get_picture(hass)
    assert answer["black"] is True
    assert answer["reason"] == "black_or_protected"


@pytest.mark.parametrize(
    ("state", "key"),
    [("off", "picture_tv_off"), ("unavailable", "picture_tv_unavailable")],
)
async def test_the_tv_has_to_be_on(hass, tv_entry, fake_tv, state, key):
    hass.states.async_set(TV_ENTITY, state)
    assert await reason(hass) == key
    assert fake_tv.commands == 0


async def test_a_refused_capture_is_not_repeated(hass, tv_entry, fake_tv):
    fake_tv.command_error = RuntimeError("protected")
    assert await reason(hass) == "picture_command_failed"
    assert fake_tv.commands == 1


async def test_there_is_a_deadline(hass, tv_entry, fake_tv, monkeypatch):
    monkeypatch.setattr(tv, "CAPTURE_TIMEOUT", 0.05)
    fake_tv.gate = asyncio.Event()
    assert await reason(hass) == "picture_timeout"
    fake_tv.gate = None
    # The short deadline is only for the hanging call, not for a slow test PC.
    monkeypatch.setattr(tv, "CAPTURE_TIMEOUT", 10)
    assert (await get_picture(hass))["width"]


async def test_callers_share_one_capture(hass, tv_entry, fake_tv):
    fake_tv.gate = asyncio.Event()
    calls = [hass.async_create_task(get_picture(hass)) for _ in range(3)]
    for _ in range(10):
        await asyncio.sleep(0)
    fake_tv.gate.set()
    answers = await asyncio.gather(*calls)
    assert fake_tv.commands == 1
    assert len({answer["image"] for answer in answers}) == 1


async def test_it_waits_for_the_interval_capture(hass, tv_entry, fake_tv):
    fake_tv.gate = asyncio.Event()
    await switch(hass, True)
    await hass.async_block_till_done()
    call = hass.async_create_task(get_picture(hass))
    for _ in range(10):
        await asyncio.sleep(0)
    assert fake_tv.commands == 1

    fake_tv.gate.set()
    await call
    await settle(hass)

    assert fake_tv.commands == 2
    assert hass.states.get(SENSOR).state == "ready"


async def test_the_interval_leaves_out_a_tick(hass, tv_entry, fake_tv):
    await switch(hass, True)
    await settle(hass)
    fake_tv.gate = asyncio.Event()
    call = hass.async_create_task(get_picture(hass))
    for _ in range(10):
        await asyncio.sleep(0)
    before = hass.states.get(SENSOR)

    # Not through the clock: that would fire the picture's deadline, too.
    tv_entry.runtime_data._tick()
    fake_tv.gate.set()
    await call
    await settle(hass)

    assert fake_tv.commands == 2
    assert hass.states.get(SENSOR) == before


async def test_nothing_of_it_is_kept(hass, tv_entry, fake_tv, caplog):
    caplog.set_level(logging.DEBUG)
    answer = await get_picture(hass)
    needle = answer["image"][:80]
    states = json.dumps(
        [state.as_dict() for state in hass.states.async_all()], default=str
    )
    diagnostics = json.dumps(await async_get_config_entry_diagnostics(hass, tv_entry))
    assert needle not in states
    assert needle not in diagnostics
    assert needle not in caplog.text


@pytest.mark.usefixtures("config_dir")
async def test_a_folder_has_no_live_picture(hass):
    await setup_folder(hass, THREE)
    with pytest.raises(ServiceValidationError) as error:
        await get_picture(hass)
    assert error.value.translation_key == "not_live"
