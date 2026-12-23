"""The "active" switch: the demand for colours."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import SourceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ActiveSwitch(entry.runtime_data, "active")])


class ActiveSwitch(SourceEntity, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return self.source.active

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.source.async_set_active(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.source.async_set_active(False)
