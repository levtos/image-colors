"""Short capture intervals and the interval number entity."""

import asyncio
import datetime

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import advance, settle, switch
from .folders import THREE, setup_folder

NUMBER = "number.test_interval"
SENSOR = "sensor.test_colour_grid"


def shown(hass) -> float:
    return float(hass.states.get(NUMBER).state)


def attribute(hass, name):
    return hass.states.get(SENSOR).attributes[name]


async def set_number(hass, value):
    await hass.services.async_call(
        "number", "set_value", {"entity_id": NUMBER, "value": value}, blocking=True
    )
    await settle(hass)


async def tick(hass):
    """Let one second pass without waiting for a running capture."""
    async_fire_time_changed(hass, dt_util.utcnow() + datetime.timedelta(seconds=1.1))
    await hass.async_block_till_done()


async def configure(hass, entry, **changes) -> dict:
    """Open "Configure", optionally submit changes, return the offered values."""
    form = await hass.config_entries.options.async_init(entry.entry_id)
    offered = {str(key): key.default() for key in form["data_schema"].schema}
    if changes:
        await hass.config_entries.options.async_configure(
            form["flow_id"], offered | changes
        )
        await settle(hass)
    return offered


async def test_an_existing_setup_keeps_30_seconds(hass, tv_entry):
    state = hass.states.get(NUMBER)
    assert shown(hass) == 30
    assert (state.attributes["min"], state.attributes["max"]) == (1, 60)
    assert state.attributes["step"] == 1
    assert state.attributes["unit_of_measurement"] == "s"


@pytest.mark.parametrize("value", [0, 61])
async def test_the_number_has_a_range(hass, tv_entry, value):
    with pytest.raises(ServiceValidationError):
        await set_number(hass, value)
    assert shown(hass) == 30


async def test_one_second_interval(hass, tv_entry, fake_tv):
    await set_number(hass, 1)
    await switch(hass, True)
    await settle(hass)
    for _ in range(3):
        await advance(hass, 1.1)
    assert fake_tv.commands == 4
    assert attribute(hass, "skipped_ticks") == 0
    assert hass.states.get(SENSOR).state == "ready"


async def test_a_capture_longer_than_the_interval(hass, tv_entry, fake_tv):
    await set_number(hass, 1)
    fake_tv.gate = asyncio.Event()
    await switch(hass, True)
    for _ in range(3):
        await tick(hass)
    assert fake_tv.commands == 1

    fake_tv.gate.set()
    await settle(hass)
    # Left out, not stacked and not caught up.
    assert fake_tv.commands == 1
    assert attribute(hass, "skipped_ticks") == 3
    assert attribute(hass, "last_capture_seconds") >= 0

    await tick(hass)
    await settle(hass)
    assert fake_tv.commands == 2
    assert attribute(hass, "skipped_ticks") == 3

    await switch(hass, False)
    await switch(hass, True)
    await settle(hass)
    assert attribute(hass, "skipped_ticks") == 0


async def test_changing_the_interval_while_running(hass, tv_entry, fake_tv):
    await switch(hass, True)
    await settle(hass)
    source = tv_entry.runtime_data
    await advance(hass, 1.1)
    assert fake_tv.commands == 1

    await set_number(hass, 1)
    await advance(hass, 1.1)
    assert fake_tv.commands == 2

    await set_number(hass, 60)
    await advance(hass, 31)
    assert fake_tv.commands == 2
    await advance(hass, 61)
    assert fake_tv.commands == 3
    assert tv_entry.runtime_data is source


async def test_number_and_configure_always_match(hass, tv_entry):
    hass.config_entries.async_update_entry(
        tv_entry, options={"interval": 30, "margin_top": 10}
    )
    await set_number(hass, 5)
    assert dict(tv_entry.options) == {"interval": 5, "margin_top": 10}
    assert (await configure(hass, tv_entry))["interval"] == 5

    await configure(hass, tv_entry, interval=1)
    assert shown(hass) == 1

    # Longer than the number can set: kept and shown as it is.
    await configure(hass, tv_entry, interval=120)
    assert shown(hass) == 120
    await configure(hass, tv_entry, margin_left=5)
    assert tv_entry.options["interval"] == 120

    await set_number(hass, 10)
    assert tv_entry.options["interval"] == 10
    assert (await configure(hass, tv_entry))["interval"] == 10


@pytest.mark.usefixtures("config_dir")
async def test_folders_have_no_interval_number(hass):
    await setup_folder(hass, THREE)
    assert hass.states.get(NUMBER) is None
    assert "skipped_ticks" not in hass.states.get(SENSOR).attributes
    assert "last_capture_seconds" not in hass.states.get(SENSOR).attributes
