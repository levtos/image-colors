from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.image_colors.const import DOMAIN

from .conftest import settle


async def start_tv_flow(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "tv"}
    )


async def test_add_a_tv_and_remember_its_certificate(hass, fake_tv, tv_entity):
    form = await start_tv_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"tv_entity": tv_entity.entity_id}
    )
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"].endswith("Bildfarben")
    assert result["data"]["fingerprint"] == fake_tv.fingerprint
    assert result["data"]["tv_entity"] == tv_entity.id

    again = await start_tv_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        again["flow_id"], {"tv_entity": tv_entity.entity_id}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_a_tv_that_is_off_cannot_be_added(hass, fake_tv, tv_entity):
    await fake_tv.stop()
    form = await start_tv_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"tv_entity": tv_entity.entity_id, "name": "Test"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_other_media_players_are_refused(hass):
    form = await start_tv_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"tv_entity": "media_player.unknown"}
    )
    assert result["errors"] == {"base": "not_a_tv"}


async def test_tv_options(hass, tv_entry):
    form = await hass.config_entries.options.async_init(tv_entry.entry_id)
    assert form["step_id"] == "tv"
    values = {
        "interval": 10,
        "margin_top": 50,
        "margin_right": 0,
        "margin_bottom": 45,
        "margin_left": 0,
    }
    result = await hass.config_entries.options.async_configure(form["flow_id"], values)
    assert result["errors"] == {"base": "margins_too_large"}
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], values | {"margin_bottom": 12.5}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert tv_entry.options["interval"] == 10
    assert tv_entry.options["margin_bottom"] == 12.5
