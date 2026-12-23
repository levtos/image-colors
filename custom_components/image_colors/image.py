"""The preview picture: the grid as tiles, never the original picture."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import SourceEntity
from .raster import render_preview
from .source import Source


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([PreviewImage(hass, entry.runtime_data)])


class PreviewImage(SourceEntity, ImageEntity):
    _attr_content_type = "image/png"

    def __init__(self, hass: HomeAssistant, source: Source) -> None:
        SourceEntity.__init__(self, source, "preview")
        ImageEntity.__init__(self, hass)
        self._grid: bytes | None = None

    def _source_changed(self) -> None:
        # Only a new grid makes a new picture (and a new database row).
        if self.source.result.grid != self._grid:
            self._grid = self.source.result.grid
            self._attr_image_last_updated = dt_util.utcnow()
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        return await self.hass.async_add_executor_job(render_preview, self._grid)
