"""The colour grid sensor."""

from __future__ import annotations

import base64
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import SourceEntity
from .raster import COLUMNS, FORMAT_VERSION, ROWS
from .services import capture_override, live_source
from .source import SourceState


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([GridSensor(entry.runtime_data, "grid")])


class GridSensor(SourceEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [state.value for state in SourceState]
    # Changing with every result and large: kept out of the database.
    _unrecorded_attributes = frozenset(
        {
            "grid",
            "sequence",
            "captured_at",
            "last_capture_seconds",
            "skipped_ticks",
            "revision",
        }
    )

    async def async_set_capture(self, **data: Any) -> None:
        """Action `image_colors.set_capture`."""
        source = live_source(self.source)
        source.async_set_override(capture_override(data))

    async def async_get_picture(self) -> ServiceResponse:
        """Action `image_colors.get_picture`."""
        return await live_source(self.source).async_get_picture()

    @property
    def native_value(self) -> str:
        return self.source.result.state.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        result = self.source.result
        return {
            "grid": base64.b64encode(result.grid).decode("ascii"),
            "columns": COLUMNS,
            "rows": ROWS,
            "format_version": FORMAT_VERSION,
            "sequence": result.sequence,
            "captured_at": result.captured_at.isoformat(),
            "source_type": self.source.source_type,
            "reason": result.reason,
            **self.source.extra_attributes(),
        }
