"""Helpers for folder tests. All pictures are single artificial colours."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.image_colors import const, folder

from .conftest import settle
from .helpers import BLUE, GREEN, RED, picture

SENSOR = "sensor.test_colour_grid"
SWITCH = "switch.test_active"

# Named so that a plain text sort would put 10 before 2.
THREE = {"10.png": picture(BLUE), "1.png": picture(RED), "2.png": picture(GREEN)}


def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def zip_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def folder_entry(folder_id: str = "f1", **options) -> MockConfigEntry:
    return MockConfigEntry(
        domain=const.DOMAIN,
        title="Test",
        data={
            const.CONF_SOURCE_TYPE: const.SOURCE_FOLDER,
            const.CONF_FOLDER_ID: folder_id,
        },
        options={const.CONF_INTERVAL: 15, const.CONF_MODE: const.MODE_LOOP, **options},
    )


def queue_import(hass: HomeAssistant, members: dict[str, bytes], folder_id="f1"):
    """Do what the setup dialog does before the entry is created."""
    path = make_zip(folder.staging_dir(hass, folder_id) / "upload.zip", members)
    pending = hass.data.setdefault(folder.PENDING_IMPORTS, {})
    pending[folder_id] = folder.ImportRequest(path, is_zip=True)


async def setup_folder(hass: HomeAssistant, members=None, **options):
    entry = folder_entry(**options)
    entry.add_to_hass(hass)
    if members is not None:
        queue_import(hass, members)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    return entry


async def add_zip(hass: HomeAssistant, entry, members: dict[str, bytes]) -> None:
    path = make_zip(folder.staging_dir(hass, "f1") / "more.zip", members)
    entry.runtime_data.async_start_import(folder.ImportRequest(path, is_zip=True))
    await settle(hass)


async def reload(hass: HomeAssistant, entry) -> None:
    """What a restart of Home Assistant does to a source."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


def names(entry) -> list[str]:
    return [p.name for p in entry.runtime_data.pictures]


def colour(hass: HomeAssistant) -> tuple[int, ...]:
    grid = base64.b64decode(hass.states.get(SENSOR).attributes["grid"])
    return tuple(grid[:3])


def reason(hass: HomeAssistant) -> str | None:
    return hass.states.get(SENSOR).attributes["reason"]


def notification(hass: HomeAssistant, entry) -> str:
    notes = persistent_notification._async_get_or_create_notifications(hass)
    note = notes.get(folder.import_notification_id(entry.entry_id))
    return note["message"] if note else ""


def versions(hass: HomeAssistant, folder_id="f1") -> list[Path]:
    return sorted(
        child
        for child in folder.folder_dir(hass, folder_id).iterdir()
        if child.is_dir()
    )
