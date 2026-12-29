"""The own capture interval of a live source, changeable without a dialog."""

from __future__ import annotations

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_INTERVAL, TV_INTERVAL_ENTITY_MAX, TV_INTERVAL_MIN
from .entity import SourceEntity
from .live import LiveSource


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if isinstance(entry.runtime_data, LiveSource):
        async_add_entities([IntervalNumber(entry.runtime_data, "interval")])


class IntervalNumber(SourceEntity, NumberEntity):
    """A view on the interval option, so it always matches "Configure"."""

    source: LiveSource

    _attr_device_class = NumberDeviceClass.DURATION
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = TV_INTERVAL_MIN
    # A longer interval set under "Configure" is still shown as it is.
    _attr_native_max_value = TV_INTERVAL_ENTITY_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    @property
    def native_value(self) -> int:
        return self.source.interval

    async def async_set_native_value(self, value: float) -> None:
        entry = self.source.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_INTERVAL: round(value)}
        )
