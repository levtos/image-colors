"""Diagnostics download: no titles, addresses, IDs or pictures."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from . import ImageColorsConfigEntry
from .const import DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ImageColorsConfigEntry
) -> dict[str, Any]:
    integration = await async_get_integration(hass, DOMAIN)
    # A source that failed to load has no runtime data.
    source = getattr(entry, "runtime_data", None)
    details = source.diagnostics() if source else {"loaded": False}
    return {"version": str(integration.version), **details}
