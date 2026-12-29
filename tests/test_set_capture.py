"""The action that overrides interval and margins for a while."""

import asyncio
import base64

import probatio as vol
import pytest
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError

from custom_components.image_colors.const import DOMAIN

from .conftest import advance, settle, switch
from .folders import THREE, setup_folder
from .helpers import BLUE, RED, encode, solid

SENSOR = "sensor.test_colour_grid"
NO_MARGINS = {
    "margin_top": 0,
    "margin_right": 0,
    "margin_bottom": 0,
    "margin_left": 0,
}
TOP = NO_MARGINS | {"margin_top": 0.2}


def attribute(hass, name):
    return hass.states.get(SENSOR).attributes[name]


def corner(hass) -> tuple[int, ...]:
    return tuple(base64.b64decode(attribute(hass, "grid"))[:3])


def banner() -> bytes:
    """Blue with a red bar over the top fifth."""
    image = solid(BLUE, (320, 180))
    image.paste(solid(RED, (320, 36)), (0, 0))
    return encode(image, "JPEG", quality=100, subsampling=0)


async def set_capture(hass, **data):
    await hass.services.async_call(
        DOMAIN, "set_capture", {"entity_id": SENSOR, **data}, blocking=True
    )


async def override(hass, revision="r1", interval=10, margins=TOP):
    await set_capture(hass, interval=interval, revision=revision, **margins)
    await settle(hass)


async def turn_on(hass):
    await switch(hass, True)
    await settle(hass)


async def test_own_settings_are_named(hass, tv_entry, fake_tv):
    await turn_on(hass)
    assert attribute(hass, "interval") == 30
    assert attribute(hass, "revision") is None


async def test_margins_and_interval_apply_at_once(hass, tv_entry, fake_tv):
    fake_tv.picture = banner()
    await turn_on(hass)
    assert corner(hass)[0] > 245

    await override(hass)

    assert corner(hass)[2] > 245
    assert attribute(hass, "revision") == "r1"
    assert attribute(hass, "interval") == 10
    assert fake_tv.commands == 2
    await advance(hass, 11)
    assert fake_tv.commands == 3
    # The own settings stay what they were.
    assert hass.states.get("number.test_interval").state == "30"
    assert not tv_entry.options


async def test_set_before_switching_on(hass, tv_entry, fake_tv):
    fake_tv.picture = banner()
    await override(hass)
    assert fake_tv.commands == 0

    await turn_on(hass)

    assert corner(hass)[2] > 245
    assert attribute(hass, "revision") == "r1"


async def test_reset_restores_the_own_settings(hass, tv_entry, fake_tv):
    fake_tv.picture = banner()
    await turn_on(hass)
    await override(hass)

    await set_capture(hass, reset=True)
    await settle(hass)

    assert corner(hass)[0] > 245
    assert attribute(hass, "revision") is None
    assert attribute(hass, "interval") == 30


@pytest.mark.parametrize("switch_on_first", [True, False])
async def test_switching_off_drops_the_override(
    hass, tv_entry, fake_tv, switch_on_first
):
    if switch_on_first:
        await turn_on(hass)
    await override(hass)

    await switch(hass, False)

    assert attribute(hass, "interval") == 30
    assert attribute(hass, "revision") is None


async def test_a_reload_drops_the_override(hass, tv_entry, fake_tv):
    await override(hass)
    assert await hass.config_entries.async_reload(tv_entry.entry_id)
    await hass.async_block_till_done()
    assert attribute(hass, "interval") == 30


async def test_an_old_capture_never_carries_the_new_revision(hass, tv_entry, fake_tv):
    fake_tv.picture = banner()
    fake_tv.gate = asyncio.Event()
    seen = []

    @callback
    def remember(event):
        state = event.data["new_state"]
        if event.data["entity_id"] == SENSOR and state and state.attributes.get("grid"):
            seen.append((state.attributes["revision"], state.attributes["grid"]))

    hass.bus.async_listen("state_changed", remember)
    await switch(hass, True)
    await hass.async_block_till_done()

    await set_capture(hass, interval=30, revision="r2", **TOP)
    await hass.async_block_till_done()
    fake_tv.gate.set()
    await settle(hass)

    # The running capture keeps the old margins and no revision, then the next
    # one follows without waiting for the interval.
    assert [revision for revision, _ in seen] == [None, "r2"]
    assert base64.b64decode(seen[0][1])[0] > 245
    assert base64.b64decode(seen[1][1])[2] > 245
    assert fake_tv.commands == 2


async def test_repeating_the_same_values_changes_nothing(hass, tv_entry, fake_tv):
    await turn_on(hass)
    await override(hass)
    for _ in range(5):
        await override(hass)
    assert fake_tv.commands == 2
    await advance(hass, 11)
    assert fake_tv.commands == 3


async def test_the_own_number_waits_behind_the_override(hass, tv_entry, fake_tv):
    await turn_on(hass)
    await override(hass)
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.test_interval", "value": 45},
        blocking=True,
    )
    await settle(hass)
    assert attribute(hass, "interval") == 10
    await set_capture(hass, reset=True)
    await settle(hass)
    assert attribute(hass, "interval") == 45


@pytest.mark.parametrize(
    "data",
    [
        {"interval": 0},
        {"interval": 1.5},
        {"interval": 3601},
        {"interval": "nan"},
        {"margin_top": -0.1},
        {"margin_top": "nan"},
        {"margin_top": 0.5, "margin_bottom": 0.5},
        {"revision": ""},
        {"revision": "x" * 129},
        {"reset": True},
    ],
)
async def test_invalid_values_keep_the_old_state(hass, tv_entry, fake_tv, data):
    await turn_on(hass)
    await override(hass)
    values = {"interval": 5, "revision": "bad", **NO_MARGINS} | data

    with pytest.raises((vol.Invalid, ServiceValidationError)):
        await set_capture(hass, **values)
    await settle(hass)

    assert attribute(hass, "interval") == 10
    assert attribute(hass, "revision") == "r1"
    assert fake_tv.commands == 2


async def test_all_values_are_needed(hass, tv_entry, fake_tv):
    with pytest.raises(ServiceValidationError) as error:
        await set_capture(hass, interval=5, revision="r1")
    assert error.value.translation_key == "values_missing"


@pytest.mark.usefixtures("config_dir")
async def test_a_folder_is_not_a_live_source(hass):
    await setup_folder(hass, THREE)
    assert "revision" not in hass.states.get(SENSOR).attributes
    with pytest.raises(ServiceValidationError) as error:
        await set_capture(hass, reset=True)
    assert error.value.translation_key == "not_live"
