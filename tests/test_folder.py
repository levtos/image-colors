"""Playback, dialogs and management of picture folders."""

import datetime
from contextlib import contextmanager

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.image_colors import config_flow, const, folder

from .conftest import settle, switch
from .folders import (
    SENSOR,
    THREE,
    colour,
    names,
    notification,
    reason,
    reload,
    setup_folder,
    zip_bytes,
)
from .helpers import BLUE, GREEN, RED, picture

pytestmark = pytest.mark.usefixtures("config_dir")

# Ids of uploaded files; Home Assistant only accepts UUIDs.
FIRST, SECOND, GONE = "a" * 32, "b" * 32, "f" * 32


async def later(hass, freezer, seconds):
    freezer.tick(datetime.timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await settle(hass)


def sequence(hass):
    return hass.states.get(SENSOR).attributes["sequence"]


async def test_playback_follows_the_interval(hass, freezer):
    await setup_folder(hass, THREE)
    assert hass.states.get(SENSOR).state == "inactive"
    await switch(hass, True)
    assert colour(hass) == RED
    assert hass.states.get(SENSOR).attributes["source_type"] == "folder"
    for expected in (GREEN, BLUE, RED):
        await later(hass, freezer, 15)
        assert colour(hass) == expected
    await switch(hass, False)
    assert hass.states.get(SENSOR).state == "inactive"
    assert hass.states.get(SENSOR).attributes["grid"] == ""
    last = sequence(hass)
    await later(hass, freezer, 60)
    assert sequence(hass) == last
    await switch(hass, True)
    assert colour(hass) == RED  # a new start begins with the first picture


async def test_once_holds_the_last_picture(hass, freezer):
    await setup_folder(hass, THREE, mode="once")
    await switch(hass, True)
    await later(hass, freezer, 15)
    await later(hass, freezer, 15)
    assert colour(hass) == BLUE
    last = sequence(hass)
    await later(hass, freezer, 600)
    assert colour(hass) == BLUE and sequence(hass) == last


async def test_one_picture_is_a_fixed_look(hass, freezer):
    await setup_folder(hass, {"1.png": picture(GREEN)})
    await switch(hass, True)
    first = sequence(hass)
    await later(hass, freezer, 600)
    assert colour(hass) == GREEN and sequence(hass) == first


async def test_black_picture(hass):
    await setup_folder(hass, {"1.png": picture((0, 0, 0))})
    await switch(hass, True)
    assert hass.states.get(SENSOR).state == "black"
    assert hass.states.get(SENSOR).attributes["grid"]


async def test_a_restart_continues_at_the_right_place(hass, freezer):
    entry = await setup_folder(hass, THREE)
    await switch(hass, True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(datetime.timedelta(seconds=15 * 4 + 2))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert hass.states.get("switch.test_active").state == "on"
    assert colour(hass) == GREEN
    await later(hass, freezer, 15)
    assert colour(hass) == BLUE


async def test_an_empty_folder_is_an_error(hass):
    await setup_folder(hass)
    await switch(hass, True)
    assert hass.states.get(SENSOR).state == "error"
    assert reason(hass) == "no_images"


async def open_menu(hass, entry, step):
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert form["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        form["flow_id"], {"next_step_id": step}
    )


async def submit(hass, form, values):
    result = await hass.config_entries.options.async_configure(form["flow_id"], values)
    await settle(hass)
    return result


async def test_deselect_pictures(hass, freezer):
    entry = await setup_folder(hass, THREE)
    await switch(hass, True)
    form = await open_menu(hass, entry, "choose_pictures")
    assert form["step_id"] == "pictures"
    assert form["description_placeholders"]["sheet"].startswith("data:image/jpeg")
    await submit(hass, form, {"disabled": ["1.png", "2.png"]})
    assert colour(hass) == BLUE
    await reload(hass, entry)
    assert [p.enabled for p in entry.runtime_data.pictures] == [False, False, True]

    form = await open_menu(hass, entry, "choose_pictures")
    await submit(hass, form, {"disabled": names(entry)})
    assert reason(hass) == "no_images"

    # Unticking everything brings all pictures back.
    form = await open_menu(hass, entry, "choose_pictures")
    await submit(hass, form, {})
    assert all(p.enabled for p in entry.runtime_data.pictures)


async def test_deselect_over_several_pages(hass, monkeypatch):
    monkeypatch.setattr(config_flow, "PAGE_SIZE", 2)
    entry = await setup_folder(hass, THREE)
    form = await open_menu(hass, entry, "choose_pictures")
    assert form["step_id"] == "choose_pictures"
    form = await submit(hass, form, {"page": 1})
    form = await submit(hass, form, {"disabled": ["1.png"], "next": True})
    assert form["description_placeholders"]["page"] == "2"
    result = await submit(hass, form, {"disabled": ["10.png"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [p.enabled for p in entry.runtime_data.pictures] == [False, True, False]


async def test_no_pictures_to_choose(hass):
    entry = await setup_folder(hass)
    result = await open_menu(hass, entry, "choose_pictures")
    assert result["reason"] == "no_pictures"


async def test_rename_and_change_playback_without_reload(hass):
    entry = await setup_folder(hass, THREE)
    source = entry.runtime_data
    form = await open_menu(hass, entry, "settings")
    result = await submit(hass, form, {"name": "  ", "interval": 5, "mode": "loop"})
    assert result["errors"] == {"name": "name_missing"}
    await submit(hass, form, {"name": "Winter", "interval": 5, "mode": "once"})
    assert entry.title == "Winter"
    assert entry.options["interval"] == 5 and entry.options["mode"] == "once"
    assert entry.runtime_data is source
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device.name == "Winter"


@pytest.fixture
def uploaded(monkeypatch, tmp_path):
    """Stand in for the file upload of Home Assistant."""
    files = {}

    @contextmanager
    def process(hass, file_id):
        if file_id not in files:
            raise ValueError("File does not exist")
        path = tmp_path / f"{file_id}.zip"
        path.write_bytes(files.pop(file_id))
        yield path

    monkeypatch.setattr(config_flow, "process_uploaded_file", process)
    return files


async def start_folder_flow(hass):
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "folder"}
    )


BASE = {
    "name": "Test",
    "interval": 20,
    "mode": "loop",
    "margin_top": 0,
    "margin_right": 0,
    "margin_bottom": 0,
    "margin_left": 0,
}


async def configure(hass, form, values):
    result = await hass.config_entries.flow.async_configure(form["flow_id"], values)
    await settle(hass)
    return result


async def test_create_a_folder_from_a_zip(hass, uploaded):
    uploaded[FIRST] = zip_bytes(THREE)
    form = await start_folder_flow(hass)
    result = await configure(hass, form, BASE | {"upload": FIRST})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.title == "Test" and entry.options["interval"] == 20
    assert names(entry) == ["1.png", "2.png", "10.png"]
    assert "Imported: 3" in notification(hass, entry)


async def test_create_a_folder_from_a_directory(hass):
    source = folder.import_dir(hass) / "summer"
    source.mkdir(parents=True)
    (source / "1.png").write_bytes(picture())
    form = await start_folder_flow(hass)
    result = await configure(hass, form, BASE | {"directory": "summer"})
    assert names(result["result"]) == ["1.png"]


@pytest.mark.parametrize(
    ("values", "errors"),
    [
        ({}, {"base": "choose_one_source"}),
        ({"upload": FIRST, "directory": "d"}, {"base": "choose_one_source"}),
        ({"upload": GONE}, {"base": "upload_failed"}),
        ({"upload": FIRST, "name": " "}, {"name": "name_missing"}),
        (
            {"upload": FIRST, "margin_left": 50, "margin_right": 50},
            {"base": "margins_too_large"},
        ),
    ],
)
async def test_folder_dialog_errors(hass, uploaded, values, errors):
    (folder.import_dir(hass) / "d").mkdir(parents=True)
    uploaded[FIRST] = zip_bytes(THREE)
    form = await start_folder_flow(hass)
    result = await configure(hass, form, BASE | values)
    assert result["errors"] == errors


async def test_add_pictures_through_the_options(hass, uploaded):
    entry = await setup_folder(hass, THREE)
    form = await open_menu(hass, entry, "add_pictures")
    result = await submit(hass, form, {})
    assert result["errors"] == {"base": "choose_one_source"}
    result = await submit(hass, form, {"upload": GONE})
    assert result["errors"] == {"base": "upload_failed"}
    uploaded[SECOND] = zip_bytes({"3.png": picture()})
    result = await submit(hass, form, {"upload": SECOND})
    assert result["reason"] == "import_started"
    assert names(entry) == ["1.png", "2.png", "3.png", "10.png"]


@pytest.mark.parametrize("step", ["add_pictures", "choose_pictures"])
async def test_no_changes_to_pictures_during_an_import(hass, step):
    entry = await setup_folder(hass, THREE)
    entry.runtime_data.importing = True
    result = await open_menu(hass, entry, step)
    assert result["reason"] == "import_running"


async def test_an_import_that_starts_while_choosing(hass):
    entry = await setup_folder(hass, THREE)
    form = await open_menu(hass, entry, "choose_pictures")
    entry.runtime_data.importing = True
    result = await submit(hass, form, {"disabled": ["1.png"]})
    assert result["reason"] == "import_running"
    assert all(picture.enabled for picture in entry.runtime_data.pictures)
