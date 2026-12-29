"""Bildfarben: turn pictures into a small colour grid.

One config entry is one picture source. The integration knows no lamps, rooms
or titles; it only publishes colours while a source is switched on.
"""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_FOLDER_ID,
    CONF_SOURCE_TYPE,
    DOMAIN,
    SOURCE_FOLDER,
    SOURCE_PC,
    SOURCE_TV,
)
from .folder import (
    FolderSource,
    import_notification_id,
    remove_folder_data,
    state_store,
)
from .pc import PCSource
from .pc_api import async_setup_views
from .services import async_setup_services
from .source import Source
from .tv import TVSource, certificate_issue_id

PLATFORMS = [Platform.IMAGE, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]

SOURCES: dict[str, type[Source]] = {
    SOURCE_TV: TVSource,
    SOURCE_PC: PCSource,
    SOURCE_FOLDER: FolderSource,
}

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type ImageColorsConfigEntry = ConfigEntry[Source]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    async_setup_views(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ImageColorsConfigEntry) -> bool:
    source: Source = SOURCES[entry.data[CONF_SOURCE_TYPE]](hass, entry)
    await source.async_setup()
    entry.runtime_data = source
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def _async_entry_updated(
    hass: HomeAssistant, entry: ImageColorsConfigEntry
) -> None:
    """Apply a new name or new options without interrupting the source."""
    devices = dr.async_get(hass)
    device = devices.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    if device and device.name != entry.title:
        devices.async_update_device(device.id, name=entry.title)
    await entry.runtime_data.async_apply_options()


async def async_unload_entry(
    hass: HomeAssistant, entry: ImageColorsConfigEntry
) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_unload()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, certificate_issue_id(entry.entry_id))
    if folder_id := entry.data.get(CONF_FOLDER_ID):
        await hass.async_add_executor_job(remove_folder_data, hass, folder_id)
        await state_store(hass, entry.entry_id).async_remove()
        persistent_notification.async_dismiss(
            hass, import_notification_id(entry.entry_id)
        )
