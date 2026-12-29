import asyncio
import base64
import logging

import pytest
from homeassistant.components.image import async_get_image
from homeassistant.helpers import issue_registry as ir

from custom_components.image_colors import tv
from custom_components.image_colors.const import DOMAIN
from custom_components.image_colors.repairs import async_create_fix_flow

from .conftest import TV_ENTITY, advance, settle, switch
from .helpers import BLUE, RED, encode, picture, solid

SENSOR = "sensor.test_colour_grid"
ISSUE = "certificate_changed_{}"


def sensor(hass):
    return hass.states.get(SENSOR)


def grid(hass) -> bytes:
    return base64.b64decode(sensor(hass).attributes["grid"])


async def turn_on(hass):
    await switch(hass, True)
    await settle(hass)


async def test_nothing_happens_until_switched_on(hass, tv_entry, fake_tv):
    state = sensor(hass)
    assert state.state == "inactive"
    assert state.attributes["grid"] == ""
    assert hass.states.get("switch.test_active").state == "off"
    await advance(hass, 600)
    assert fake_tv.commands == 0


async def test_capture_delivers_the_grid(hass, tv_entry, fake_tv):
    await turn_on(hass)
    state = sensor(hass)
    assert state.state == "ready"
    assert state.attributes["columns"] == 32
    assert state.attributes["rows"] == 18
    assert state.attributes["format_version"] == 1
    assert state.attributes["source_type"] == "tv"
    assert state.attributes["reason"] is None
    assert state.attributes["captured_at"].endswith("+00:00")
    assert len(grid(hass)) == 1728
    red, green, blue = grid(hass)[:3]
    assert red > 250 and green < 5 and blue < 5


async def test_same_address_with_a_new_picture(hass, tv_entry, fake_tv):
    await turn_on(hass)
    first = sensor(hass).attributes["sequence"]
    fake_tv.picture = picture(BLUE, fmt="JPEG")
    await advance(hass, 31)
    assert fake_tv.requests == 2
    assert grid(hass)[2] > 250
    assert sensor(hass).attributes["sequence"] > first


async def test_black_is_not_an_error(hass, tv_entry, fake_tv):
    fake_tv.picture = picture((0, 0, 0), fmt="JPEG")
    await turn_on(hass)
    assert sensor(hass).state == "black"
    assert grid(hass) == bytes(1728)


async def test_margins_apply_to_captures(hass, tv_entry, fake_tv):
    image = solid(BLUE, (320, 180))
    image.paste(solid(RED, (320, 36)), (0, 0))
    fake_tv.picture = encode(image, "JPEG", quality=100, subsampling=0)
    hass.config_entries.async_update_entry(
        tv_entry, options={"margin_top": 20, "interval": 30}
    )
    await turn_on(hass)
    red, _, blue = grid(hass)[:3]
    assert red < 10 and blue > 245


async def test_switching_off_empties_the_grid(hass, tv_entry, fake_tv):
    await turn_on(hass)
    await switch(hass, False)
    assert sensor(hass).state == "inactive"
    assert sensor(hass).attributes["grid"] == ""
    await advance(hass, 600)
    assert fake_tv.commands == 1


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("off", "tv_off"),
        ("unavailable", "tv_unavailable"),
        ("unknown", "tv_unavailable"),
    ],
)
async def test_the_tv_is_not_asked_when_it_is_not_on(
    hass, tv_entry, fake_tv, state, reason
):
    hass.states.async_set(TV_ENTITY, state)
    await turn_on(hass)
    await advance(hass, 31)
    assert fake_tv.commands == 0
    assert sensor(hass).state == "inactive"
    assert sensor(hass).attributes["reason"] == reason
    hass.states.async_set(TV_ENTITY, "playing")
    await advance(hass, 62)
    assert sensor(hass).state == "ready"


async def test_tv_turning_off_publishes_inactive(hass, tv_entry, fake_tv):
    await turn_on(hass)
    hass.states.async_set(TV_ENTITY, "off")
    await settle(hass)
    assert sensor(hass).state == "inactive"
    assert sensor(hass).attributes["grid"] == ""


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ({"response": {"returnValue": False}}, "invalid_response"),
        ({"response": {"returnValue": True}}, "invalid_response"),
        ({"response": {"imageUri": "x"}}, "invalid_response"),
        (
            {"address": "https://other.invalid:3001/resources/ab/capture.jpg"},
            "bad_address",
        ),
        ({"command_error": RuntimeError("boom")}, "command_failed"),
        ({"status": 302}, "redirect"),
        ({"status": 500}, "fetch_failed"),
        ({"picture": picture(fmt="PNG")}, "not_jpeg"),
        ({"picture": b"\xff\xd8\xff" + bytes(20)}, "decode_failed"),
        ({"picture": b"\xff\xd8\xff" + bytes(5 * 1024 * 1024)}, "too_large"),
    ],
)
async def test_failed_captures(hass, tv_entry, fake_tv, setup, reason):
    for key, value in setup.items():
        setattr(fake_tv, key, value)
    await turn_on(hass)
    assert sensor(hass).state == "error"
    assert sensor(hass).attributes["reason"] == reason
    assert sensor(hass).attributes["grid"] == ""
    # The next interval simply tries again.
    fake_tv.response = fake_tv.address = fake_tv.command_error = None
    fake_tv.status = 200
    fake_tv.picture = picture(fmt="JPEG")
    await advance(hass, 31)
    assert sensor(hass).state == "ready"


@pytest.mark.parametrize(
    "address",
    [
        "http://127.0.0.1:{port}/resources/ab/capture.jpg",
        "https://127.0.0.1:1/resources/ab/capture.jpg",
        "https://127.0.0.1:{port}/resources/xyz/capture.jpg",
        "https://127.0.0.1:{port}/resources/ab/other.jpg",
        "https://user@127.0.0.1:{port}/resources/ab/capture.jpg",
        "https://127.0.0.1:{port}/resources/ab/../capture.jpg",
        "https://127.0.0.2:{port}/resources/ab/capture.jpg",
        "https://127.0.0.1:{port}/resources/ab/capture.jpg#x",
    ],
)
async def test_only_the_expected_address_is_fetched(hass, tv_entry, fake_tv, address):
    fake_tv.address = address.format(port=fake_tv.port)
    await turn_on(hass)
    assert sensor(hass).attributes["reason"] == "bad_address"
    assert fake_tv.requests == 0


async def test_no_addresses_in_the_log(hass, tv_entry, fake_tv, caplog):
    caplog.set_level(logging.DEBUG, logger="custom_components.image_colors")
    fake_tv.command_error = RuntimeError("https://127.0.0.1/secret-address")
    await turn_on(hass)
    ours = [r.getMessage() for r in caplog.records if DOMAIN in r.name]
    assert ours and not any("127.0.0.1" in message for message in ours)


async def test_deadline(hass, tv_entry, fake_tv, monkeypatch):
    monkeypatch.setattr(tv, "CAPTURE_TIMEOUT", 0.2)
    fake_tv.command_delay = 5
    await turn_on(hass)
    assert sensor(hass).attributes["reason"] == "timeout"
    assert fake_tv.commands == 1


async def test_only_one_capture_at_a_time(hass, tv_entry, fake_tv):
    fake_tv.command_delay = 0.5
    await switch(hass, True)
    for _ in range(3):
        await asyncio.sleep(0)
    tv_entry.runtime_data._tick()
    tv_entry.runtime_data._tick()
    await settle(hass)
    assert fake_tv.commands == 1


async def test_switching_off_discards_a_running_capture(hass, tv_entry, fake_tv):
    fake_tv.delay = 0.3
    await switch(hass, True)
    await asyncio.sleep(0.1)
    await switch(hass, False)
    await asyncio.sleep(0.4)
    await settle(hass)
    assert sensor(hass).state == "inactive"
    assert sensor(hass).attributes["grid"] == ""


async def test_tv_going_off_discards_a_running_capture(hass, tv_entry, fake_tv):
    fake_tv.delay = 0.3
    await switch(hass, True)
    await asyncio.sleep(0.1)
    hass.states.async_set(TV_ENTITY, "off")
    await asyncio.sleep(0.4)
    await settle(hass)
    assert sensor(hass).state == "inactive"
    assert sensor(hass).attributes["reason"] == "tv_off"
    assert sensor(hass).attributes["grid"] == ""


async def test_changed_certificate_needs_confirmation(hass, tv_entry, fake_tv):
    await turn_on(hass)
    old = fake_tv.fingerprint
    await fake_tv.new_certificate()
    fake_tv.requests = 0
    await advance(hass, 31)
    assert sensor(hass).state == "error"
    assert sensor(hass).attributes["reason"] == "certificate_changed"
    assert fake_tv.requests == 0  # rejected before the request was sent

    registry = ir.async_get(hass)
    issue = registry.async_get_issue(DOMAIN, ISSUE.format(tv_entry.entry_id))
    assert issue and issue.is_fixable
    assert tv_entry.data["fingerprint"] == old

    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    form = await flow.async_step_init()
    assert form["step_id"] == "confirm"
    done = await flow.async_step_confirm({})
    assert done["type"] == "create_entry"
    assert tv_entry.data["fingerprint"] == fake_tv.fingerprint

    await advance(hass, 62)
    assert sensor(hass).state == "ready"
    assert not registry.async_get_issue(DOMAIN, ISSUE.format(tv_entry.entry_id))


async def test_preview_picture(hass, tv_entry, fake_tv):
    empty = await async_get_image(hass, "image.test_preview")
    await turn_on(hass)
    filled = await async_get_image(hass, "image.test_preview")
    assert filled.content_type == "image/png"
    assert filled.content.startswith(b"\x89PNG")
    assert filled.content != empty.content


async def test_bulky_attributes_are_not_recorded(hass, tv_entry):
    from custom_components.image_colors.sensor import GridSensor

    assert GridSensor._unrecorded_attributes == {
        "grid",
        "sequence",
        "captured_at",
        "last_capture_seconds",
        "skipped_ticks",
        "revision",
    }


async def test_interval_option_applies_without_reload(hass, tv_entry, fake_tv):
    await turn_on(hass)
    source = tv_entry.runtime_data
    hass.config_entries.async_update_entry(tv_entry, options={"interval": 120})
    await settle(hass)
    assert tv_entry.runtime_data is source
    await advance(hass, 60)
    assert fake_tv.commands == 1
    await advance(hass, 125)
    assert fake_tv.commands == 2


async def test_unload_stops_captures(hass, tv_entry, fake_tv):
    await turn_on(hass)
    assert await hass.config_entries.async_unload(tv_entry.entry_id)
    await advance(hass, 600)
    assert fake_tv.commands == 1
    assert await hass.config_entries.async_setup(tv_entry.entry_id)
    await settle(hass)
    # A TV source always starts switched off.
    assert hass.states.get("switch.test_active").state == "off"
    await hass.config_entries.async_remove(tv_entry.entry_id)
    assert sensor(hass) is None
