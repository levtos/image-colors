"""Set up and change picture sources."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.util.ssl import get_default_no_verify_context

from .const import (
    CONF_FINGERPRINT,
    CONF_INTERVAL,
    CONF_SOURCE_TYPE,
    CONF_TV_ENTITY,
    DOMAIN,
    MARGIN_KEYS,
    SOURCE_TV,
    TV_INTERVAL_DEFAULT,
    TV_INTERVAL_MAX,
    TV_INTERVAL_MIN,
    WEBOSTV_DOMAIN,
)
from .source import margins_from
from .tv_client import CaptureError, async_read_fingerprint

CONF_NAME = "name"


def seconds(minimum: int, maximum: int) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=1,
            unit_of_measurement="s",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def margin_fields(values: dict[str, Any]) -> dict[vol.Marker, Any]:
    percent = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=90,
            step=0.1,
            unit_of_measurement="%",
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    return {
        vol.Required(key, default=values.get(key, 0)): percent for key in MARGIN_KEYS
    }


def margins_are_valid(user_input: dict[str, Any]) -> bool:
    try:
        margins_from(user_input)
    except ValueError:
        return False
    return True


def tv_name(hass: HomeAssistant, entity: er.RegistryEntry) -> str:
    state = hass.states.get(entity.entity_id)
    return (state.name if state else None) or entity.original_name or "TV"


class ImageColorsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ImageColorsOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["tv"])

    async def async_step_tv(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            registry = er.async_get(self.hass)
            entity = registry.async_get(user_input[CONF_TV_ENTITY])
            webostv = (
                self.hass.config_entries.async_get_entry(entity.config_entry_id)
                if entity and entity.config_entry_id
                else None
            )
            if entity is None or webostv is None or webostv.domain != WEBOSTV_DOMAIN:
                errors["base"] = "not_a_tv"
            else:
                await self.async_set_unique_id(f"tv_{webostv.entry_id}")
                self._abort_if_unique_id_configured()
                try:
                    fingerprint = await async_read_fingerprint(
                        webostv.data["host"], get_default_no_verify_context()
                    )
                except CaptureError:
                    errors["base"] = "cannot_connect"
                else:
                    name = user_input.get(CONF_NAME, "").strip()
                    return self.async_create_entry(
                        title=name or f"{tv_name(self.hass, entity)} Bildfarben",
                        data={
                            CONF_SOURCE_TYPE: SOURCE_TV,
                            CONF_TV_ENTITY: entity.id,
                            CONF_FINGERPRINT: fingerprint.hex(),
                        },
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_TV_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        filter={"integration": WEBOSTV_DOMAIN, "domain": "media_player"}
                    )
                ),
                vol.Optional(CONF_NAME): selector.TextSelector(),
            }
        )
        return self.async_show_form(step_id="tv", data_schema=schema, errors=errors)


class ImageColorsOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_tv()

    async def async_step_tv(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        values = dict(self.config_entry.options)
        if user_input is not None:
            user_input[CONF_INTERVAL] = int(user_input[CONF_INTERVAL])
            if margins_are_valid(user_input):
                return self.async_create_entry(data=user_input)
            errors["base"] = "margins_too_large"
            values = user_input

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_INTERVAL,
                    default=values.get(CONF_INTERVAL, TV_INTERVAL_DEFAULT),
                ): seconds(TV_INTERVAL_MIN, TV_INTERVAL_MAX),
                **margin_fields(values),
            }
        )
        return self.async_show_form(step_id="tv", data_schema=schema, errors=errors)
