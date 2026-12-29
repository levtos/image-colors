"""Actions of the integration. Each one targets the colour grid of a source."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service

from .const import DOMAIN, MARGIN_KEYS, TV_INTERVAL_MAX, TV_INTERVAL_MIN
from .live import CaptureSettings, LiveSource
from .raster import Margins
from .source import Source

SERVICE_SET_CAPTURE = "set_capture"
SERVICE_GET_PICTURE = "get_picture"
ATTR_RESET = "reset"
ATTR_INTERVAL = "interval"
ATTR_REVISION = "revision"
CAPTURE_FIELDS = (ATTR_INTERVAL, *MARGIN_KEYS, ATTR_REVISION)
REVISION_MAX_LENGTH = 128


def _whole_seconds(value: Any) -> int:
    number = vol.Coerce(float)(value)
    # Also refuses "not a number" and infinity.
    if not TV_INTERVAL_MIN <= number <= TV_INTERVAL_MAX or number != int(number):
        raise vol.Invalid(
            f"whole seconds from {TV_INTERVAL_MIN} to {TV_INTERVAL_MAX} expected"
        )
    return int(number)


SET_CAPTURE_SCHEMA: dict[str | vol.Marker, Any] = {
    vol.Optional(ATTR_RESET, default=False): cv.boolean,
    vol.Optional(ATTR_INTERVAL): _whole_seconds,
    **{vol.Optional(key): vol.Coerce(float) for key in MARGIN_KEYS},
    vol.Optional(ATTR_REVISION): vol.All(
        cv.string, vol.Length(min=1, max=REVISION_MAX_LENGTH)
    ),
}


def _refuse(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def live_source(source: Source) -> LiveSource:
    if not isinstance(source, LiveSource):
        raise _refuse("not_live")
    return source


def capture_override(data: dict[str, Any]) -> CaptureSettings | None:
    """Turn the action data into an override; None restores the own settings."""
    given = [key for key in CAPTURE_FIELDS if key in data]
    if data[ATTR_RESET]:
        if given:
            raise _refuse("reset_with_values")
        return None
    if len(given) != len(CAPTURE_FIELDS):
        raise _refuse("values_missing")
    try:
        margins = Margins(*(data[key] for key in MARGIN_KEYS))
    except ValueError:
        raise _refuse("margins_too_large") from None
    return CaptureSettings(data[ATTR_INTERVAL], margins, data[ATTR_REVISION])


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_SET_CAPTURE,
        entity_domain=SENSOR_DOMAIN,
        schema=SET_CAPTURE_SCHEMA,
        func="async_set_capture",
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_GET_PICTURE,
        entity_domain=SENSOR_DOMAIN,
        schema=None,
        func="async_get_picture",
        supports_response=SupportsResponse.ONLY,
    )
