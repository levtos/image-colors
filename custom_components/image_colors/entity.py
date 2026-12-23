"""Base entity: one device per source."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .source import Source


class SourceEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, source: Source, key: str) -> None:
        self.source = source
        entry = source.entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.source.async_add_listener(self._source_changed))
        self._source_changed()

    def _source_changed(self) -> None:
        self.async_write_ha_state()
