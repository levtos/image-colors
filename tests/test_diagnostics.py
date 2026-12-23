"""The diagnostics download must not contain anything private."""

import json
from pathlib import Path

import pytest

from custom_components.image_colors.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import TV_ENTITY, settle, switch
from .folders import THREE, setup_folder

MANIFEST = Path(__file__).parents[1] / "custom_components/image_colors/manifest.json"
VERSION = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]


async def test_tv_source(hass, tv_entry, fake_tv):
    hass.config_entries.async_update_entry(tv_entry, title="Private title")
    await switch(hass, True)
    await settle(hass)

    data = await async_get_config_entry_diagnostics(hass, tv_entry)

    assert data["version"] == VERSION
    assert data["source_type"] == "tv"
    assert data["interval"] == 30
    assert data["counters"] == {"captured": 1}
    assert data["last_reason"] is None
    assert data["last_capture_seconds"] >= 0
    text = json.dumps(data)
    for private in (
        "Private title",
        "127.0.0.1",
        TV_ENTITY,
        fake_tv.fingerprint,
        "resources",
    ):
        assert private not in text


@pytest.mark.usefixtures("config_dir")
async def test_folder_source(hass):
    entry = await setup_folder(hass, THREE)

    data = await async_get_config_entry_diagnostics(hass, entry)

    assert data["source_type"] == "folder"
    assert (data["interval"], data["mode"]) == (15, "loop")
    assert (data["pictures"], data["disabled"]) == (3, 0)
    assert data["counters"] == {"imports": 1}
    text = json.dumps(data)
    for private in ("Test", "f1", ".png", "base64"):
        assert private not in text


async def test_source_that_is_not_loaded(hass, tv_entry):
    assert await hass.config_entries.async_unload(tv_entry.entry_id)
    await hass.async_block_till_done()
    data = await async_get_config_entry_diagnostics(hass, tv_entry)
    assert data["version"] == VERSION
