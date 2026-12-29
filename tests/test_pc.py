"""The PC source, with the program's own connection code against Home Assistant.

Only the screen and the state of the PC are artificial.
"""

import asyncio
import base64
import io

import pytest
from bildfarben_pc import link, session
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from PIL import Image
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.image_colors import pairing, pc_api
from custom_components.image_colors.const import DOMAIN
from custom_components.image_colors.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.image_colors.protocol import KEY_HEADER, LINK_PATH, PAIR_PATH
from custom_components.image_colors.raster import (
    Margins,
    crop_margins,
    decode,
    raster_of,
)

from .conftest import advance, settle, switch
from .helpers import BLUE, GREEN, RED, encode, solid

SENSOR = "sensor.test_colour_grid"
WHOLE_PICTURE = Margins()


def banner() -> Image.Image:
    """Blue with a red bar over the top fifth and a green one at the left."""
    image = solid(BLUE, (640, 360))
    image.paste(solid(RED, (640, 72)), (0, 0))
    image.paste(solid(GREEN, (64, 360)), (0, 0))
    return image


class FakeScreen:
    def __init__(self) -> None:
        self.image = banner()
        self.fail: str | None = None
        self.grabs = 0
        self.open = False

    def grab(self) -> Image.Image:
        if self.fail:
            raise session.CaptureFailed(self.fail)
        self.grabs += 1
        self.open = True
        return self.image

    def close(self) -> None:
        self.open = False


class Program:
    """The Windows program, running inside the test."""

    def __init__(self, url: str, key: str) -> None:
        self.url, self.key = url, key
        self.screen = FakeScreen()
        self.locked = False
        self.statuses: list[link.Status] = []
        self.pauses: list[float] = []
        self._task: asyncio.Task | None = None

    async def _sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)
        await asyncio.sleep(0.05)

    def start(self) -> None:
        self._task = asyncio.create_task(
            link.serve(
                self.url,
                self.key,
                self.screen,
                lambda: "locked" if self.locked else None,
                None,  # Home Assistant's own executor will do here.
                self.statuses.append,
                self._sleep,
            )
        )

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


@pytest.fixture
async def server(hass, hass_client_no_auth, socket_enabled, monkeypatch):
    monkeypatch.setattr(session, "CHECK_SECONDS", 0.05)
    # The test server freezes its routes when it starts, a real one does not.
    # The preview platform adds one, so it has to be set up first.
    assert await async_setup_component(hass, "image", {})
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_client_no_auth()
    return client


def url_of(client) -> str:
    return str(client.make_url("/")).rstrip("/")


async def add_pc(hass, name="Test") -> tuple[config_entries.ConfigEntry, str]:
    """Walk through the dialog; returns the entry and the shown code.

    The code is shown with the result, so it has to work without anything else.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pc"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": name}
    )
    assert result["type"] == "create_entry"
    assert result["description"] == "pc"
    code = result["description_placeholders"]["code"]
    await hass.async_block_till_done()
    return result["result"], code


@pytest.fixture
async def paired(hass, server):
    entry, code = await add_pc(hass)
    program = Program(url_of(server), await link.pair(url_of(server), code))
    program.start()
    await until(lambda: entry.runtime_data.link)
    yield entry, program
    await program.stop()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - no event to wait for
            await asyncio.sleep(0.01)


def sensor(hass):
    return hass.states.get(SENSOR)


def attribute(hass, name):
    return sensor(hass).attributes[name]


def grid(hass) -> bytes:
    return base64.b64decode(attribute(hass, "grid"))


def expected(margins: Margins = WHOLE_PICTURE) -> bytes:
    """What the TV and folder path make of the very same picture."""
    decoded = decode(encode(banner(), "PNG"))
    return raster_of(crop_margins(decoded, margins)).grid


async def turn_on(hass) -> None:
    await switch(hass, True)
    await until(lambda: sensor(hass).state == "ready")


async def test_a_new_source_has_the_same_entities(hass, server):
    entry, code = await add_pc(hass)
    assert len(code.replace("-", "")) == 16
    for entity_id in (
        "switch.test_active",
        SENSOR,
        "image.test_preview",
        "number.test_interval",
    ):
        assert hass.states.get(entity_id)
    assert hass.states.get("number.test_interval").state == "2"
    assert sensor(hass).state == "inactive"
    assert attribute(hass, "source_type") == "pc"
    # Only hashes are kept.
    assert code.replace("-", "") not in str(entry.data)
    await switch(hass, True)
    assert attribute(hass, "reason") == "not_connected"
    await switch(hass, False)


async def test_a_code_works_once(hass, server):
    _, code = await add_pc(hass)
    # Typed loosely: small letters, spaces, no dashes.
    key = await link.pair(url_of(server), f" {code.lower().replace('-', ' ')} ")
    assert key
    with pytest.raises(link.PairingFailed) as error:
        await link.pair(url_of(server), code)
    assert error.value.reason == "invalid_code"


async def test_a_code_expires(hass, server, monkeypatch):
    monkeypatch.setattr(pairing, "CODE_VALID_SECONDS", -1)
    _, code = await add_pc(hass)
    with pytest.raises(link.PairingFailed):
        await link.pair(url_of(server), code)


async def test_guessing_is_slowed_down(hass, server):
    for _ in range(pc_api.FAILURES_PER_MINUTE):
        response = await server.post(PAIR_PATH, json={"code": "nope"})
        assert response.status == 403
    response = await server.post(PAIR_PATH, json={"code": "nope"})
    assert response.status == 429


@pytest.mark.parametrize("body", [b"", b"[]", b"{", b'{"code": 5}', b"x" * 2000])
async def test_broken_pairing_requests(hass, server, body):
    response = await server.post(PAIR_PATH, data=body)
    assert response.status == 403


async def test_the_link_needs_the_key(hass, server):
    await add_pc(hass)
    assert (await server.get(LINK_PATH)).status == 401
    response = await server.get(LINK_PATH, headers={KEY_HEADER: "wrong"})
    assert response.status == 401


async def test_the_key_opens_nothing_else(hass, server, paired):
    _, program = paired
    for headers in (
        {"Authorization": f"Bearer {program.key}"},
        {KEY_HEADER: program.key},
    ):
        assert (await server.get("/api/states", headers=headers)).status in (401, 404)


async def test_nothing_is_captured_while_off(hass, paired):
    _, program = paired
    await asyncio.sleep(0.3)
    assert program.screen.grabs == 0
    assert not program.screen.open
    assert sensor(hass).state == "inactive"


async def test_the_same_computation_as_for_other_sources(hass, paired):
    await turn_on(hass)
    assert grid(hass) == expected()
    assert attribute(hass, "format_version") == 1
    assert attribute(hass, "interval") == 2
    assert attribute(hass, "revision") is None
    assert attribute(hass, "reason") is None


async def test_a_changed_screen_changes_the_grid(hass, paired):
    _, program = paired
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.test_interval", "value": 1},
        blocking=True,
    )
    await turn_on(hass)
    assert grid(hass) == expected()
    program.screen.image = solid(GREEN, (640, 360))
    await until(lambda: grid(hass) == bytes(GREEN) * (32 * 18))


async def test_switching_off_stops_the_capture(hass, paired):
    _, program = paired
    await turn_on(hass)
    await switch(hass, False)
    assert sensor(hass).state == "inactive"
    assert attribute(hass, "grid") == ""
    await until(lambda: not program.screen.open)
    grabs = program.screen.grabs
    await asyncio.sleep(0.3)
    assert program.screen.grabs == grabs


async def test_margins_and_interval_reach_the_pc(hass, paired):
    await turn_on(hass)
    await hass.services.async_call(
        DOMAIN,
        "set_capture",
        {
            "entity_id": SENSOR,
            "interval": 1,
            "revision": "title-7",
            "margin_top": 0.2,
            "margin_right": 0,
            "margin_bottom": 0,
            "margin_left": 0.1,
        },
        blocking=True,
    )
    await until(lambda: attribute(hass, "revision") == "title-7")
    # Cut off first, then made small: nothing of the bars is left.
    assert grid(hass) == expected(Margins(top=0.2, left=0.1))
    assert set(grid(hass)[:3]) == {0, 255} and grid(hass)[2] == 255
    assert attribute(hass, "interval") == 1


async def test_a_grid_with_old_settings_is_dropped(hass, paired):
    entry, _ = paired
    await turn_on(hass)
    source = entry.runtime_data
    before = attribute(hass, "sequence")
    old = source._config_id
    source.async_set_override(None)
    source._send_config()
    source.async_message(
        source.link,
        {
            "type": "grid",
            "config": old,
            "grid": base64.b64encode(bytes(1728)).decode(),
            "black": True,
        },
    )
    assert attribute(hass, "sequence") == before


@pytest.mark.parametrize(
    ("data", "black"), [("", False), ("AAAA", False), ("!", True), (None, True)]
)
async def test_a_broken_grid_is_ignored(hass, paired, data, black):
    entry, _ = paired
    await turn_on(hass)
    source = entry.runtime_data
    before = attribute(hass, "grid")
    source.async_message(
        source.link,
        {"type": "grid", "config": source._config_id, "grid": data, "black": black},
    )
    assert attribute(hass, "grid") == before
    assert source.counters["invalid_grid"] == 1


async def test_a_locked_pc_shows_no_old_colours(hass, paired):
    _, program = paired
    await turn_on(hass)
    program.locked = True
    await until(lambda: sensor(hass).state == "inactive")
    assert attribute(hass, "reason") == "locked"
    assert attribute(hass, "grid") == ""
    assert not program.screen.open
    program.locked = False
    await until(lambda: sensor(hass).state == "ready")


async def test_a_missing_screen(hass, paired):
    _, program = paired
    program.screen.fail = "display_missing"
    await switch(hass, True)
    await until(lambda: attribute(hass, "reason") == "display_missing")
    program.screen.fail = None
    await until(lambda: sensor(hass).state == "ready")


async def test_a_lost_connection_and_back(hass, paired):
    entry, program = paired
    await turn_on(hass)
    await program.stop()
    await until(lambda: entry.runtime_data.link is None)
    assert sensor(hass).state == "inactive"
    assert attribute(hass, "reason") == "not_connected"
    assert attribute(hass, "grid") == ""

    program.start()

    await until(lambda: sensor(hass).state == "ready")


async def test_home_assistant_reloads_the_source(hass, paired):
    entry, program = paired
    assert await hass.config_entries.async_reload(entry.entry_id)
    # A source is off after a reload; the program is back on its own.
    await until(lambda: entry.runtime_data.link)
    await turn_on(hass)
    assert program.pauses


async def test_the_silence_is_timed(hass, paired):
    entry, _ = paired
    await turn_on(hass)
    source = entry.runtime_data
    async_fire_time_changed(hass, fire_all=True)
    assert source.result.reason == "no_signal"


async def test_pairing_again_locks_out_the_old_program(hass, server, paired):
    entry, program = paired
    await turn_on(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "pc_pair"}
    )
    # Nothing happens before the user confirms.
    assert program.statuses[-1] != link.Status.REFUSED
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pc_code"
    code = result["description_placeholders"]["code"]

    await until(lambda: link.Status.REFUSED in program.statuses)
    assert link.REFUSED_PAUSE in program.pauses
    assert attribute(hass, "reason") == "not_connected"
    assert (
        await server.get(LINK_PATH, headers={KEY_HEADER: program.key})
    ).status == 401
    # The code works while the dialog still shows it.
    assert await link.pair(url_of(server), code) != program.key
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"


async def test_a_second_program_replaces_the_first(hass, paired):
    entry, program = paired
    second = Program(program.url, program.key)
    second.start()
    try:
        await until(lambda: link.Status.REPLACED in program.statuses)
        await turn_on(hass)
        assert second.screen.grabs and not program.screen.grabs
    finally:
        await second.stop()


async def get_picture(hass) -> dict:
    response = await hass.services.async_call(
        DOMAIN,
        "get_picture",
        {"entity_id": SENSOR},
        blocking=True,
        return_response=True,
    )
    return response[SENSOR]


async def test_get_picture_delivers_the_colours(hass, paired):
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.test_interval", "value": 60},
        blocking=True,
    )
    await turn_on(hass)
    before = sensor(hass)

    answer = await get_picture(hass)

    assert (answer["content_type"], answer["source_type"]) == ("image/png", "pc")
    assert (answer["width"], answer["height"]) == (480, 270)
    image = Image.open(io.BytesIO(base64.b64decode(answer["image"]))).convert("RGB")
    assert image.getpixel((240, 2)) == RED
    assert image.getpixel((240, 260)) == BLUE
    assert sensor(hass) == before


@pytest.mark.parametrize(
    ("state", "key"),
    [("off", "picture_source_inactive"), ("locked", "picture_locked")],
)
async def test_get_picture_says_why_not(hass, paired, state, key):
    _, program = paired
    if state == "locked":
        program.locked = True
        await switch(hass, True)
        await until(lambda: attribute(hass, "reason") == "locked")
    grabs = program.screen.grabs
    with pytest.raises(HomeAssistantError) as error:
        await get_picture(hass)
    assert error.value.translation_key == key
    assert program.screen.grabs == grabs


async def test_get_picture_without_a_program(hass, server):
    await add_pc(hass)
    await switch(hass, True)
    with pytest.raises(HomeAssistantError) as error:
        await get_picture(hass)
    assert error.value.translation_key == "picture_not_connected"
    await switch(hass, False)


async def test_diagnostics_name_no_secrets(hass, paired):
    entry, program = paired
    await turn_on(hass)
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["connected"] and data["paired"]
    assert data["source_type"] == "pc"
    text = str(data)
    assert program.key not in text
    assert entry.data["key_hash"] not in text


async def test_an_existing_tv_source_is_untouched(hass, server, tv_entry, fake_tv):
    await switch(hass, True)
    await settle(hass)
    assert hass.states.get(SENSOR).state == "ready"
    await advance(hass, 31)
    assert fake_tv.commands == 2


def test_addresses_are_completed():
    assert link.base_url("homeassistant.local") == "http://homeassistant.local:8123"
    assert link.base_url(" host:9000/ ") == "http://host:9000"
    assert link.base_url("https://example.org") == "https://example.org"
    for bad in ("", "ftp://host", "http://user:secret@host", "http://host?x=1"):
        with pytest.raises(link.PairingFailed):
            link.base_url(bad)


def test_the_pauses_grow():
    pauses = link.Pauses()
    assert [pauses.take() for _ in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    pauses.reset()
    assert pauses.take() == 1
