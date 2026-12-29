"""The PC screen source: the Windows program delivers the grids.

Home Assistant never reaches out to the PC. While the program is connected it is
told whether to capture and with which settings.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import time
from datetime import datetime
from typing import Any, Protocol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .const import (
    CAPTURE_TIMEOUT,
    CONF_KEY_HASH,
    PC_INTERVAL_DEFAULT,
    SOURCE_PC,
)
from .live import LiveSource, Picture, picture_error
from .protocol import CLOSE_REPLACED, CLOSE_REVOKED, PC_REASONS
from .raster import GRID_BYTES, Raster, grid_picture
from .source import SourceState

# Grids faster than this are dropped; the shortest interval is one second.
MIN_SECONDS_BETWEEN_GRIDS = 0.5
# Nothing heard for two intervals plus this: the grid is too old to show.
SIGNAL_GRACE_SECONDS = 5
SIGNAL_MIN_SECONDS = 10


class Link(Protocol):
    """One connection of the Windows program."""

    key_hash: str

    def send(self, message: dict[str, Any]) -> None: ...

    def close(self, code: int) -> None: ...


def _grid_of(message: dict[str, Any]) -> Raster | None:
    """Read a grid out of a message; None if it is not one."""
    text, black = message.get("grid"), message.get("black")
    if not isinstance(text, str) or not isinstance(black, bool):
        return None
    try:
        grid = base64.b64decode(text, validate=True)
    except binascii.Error, ValueError:
        return None
    return Raster(grid, black) if len(grid) == GRID_BYTES else None


class PCSource(LiveSource):
    """The screen of a Windows PC."""

    source_type = SOURCE_PC
    default_interval = PC_INTERVAL_DEFAULT

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self.link: Link | None = None
        # Counts the settings sent; grids taken with older ones are dropped.
        self._config_id = 0
        self._accepted: tuple[int, float] = (0, 0.0)
        self._watchdog: CALLBACK_TYPE | None = None
        self._previews: dict[int, asyncio.Future[Raster]] = {}
        self._preview_id = 0

    async def async_setup(self) -> None:
        # Like the TV, a PC source is always off after a restart.
        self.publish(SourceState.INACTIVE)

    async def async_set_active(self, active: bool) -> None:
        if active == self.active:
            if not active:
                self.async_set_override(None)
            return
        self.active = active
        if not active:
            self._override = None
            self._stop_watching()
            self._send_config()
            self._fail_previews("source_inactive")
            self.publish(SourceState.INACTIVE)
            return
        self._send_config()
        if self.link is None:
            self.publish(SourceState.INACTIVE, reason="not_connected")
        else:
            # Shown until the first grid arrives.
            self.async_notify()
            self._watch()

    @callback
    def _settings_changed(self) -> None:
        if self.active:
            self._send_config()
            self._watch()

    async def async_apply_options(self) -> None:
        # Also called when the pairing changed: an old key loses its connection.
        if self.link and self.link.key_hash != self.entry.data.get(CONF_KEY_HASH):
            link = self.link
            self.async_detach(link)
            link.close(CLOSE_REVOKED)
        self._send_config()
        if self.active and self.link:
            self._watch()
        self.async_notify()

    async def async_unload(self) -> None:
        self.active = False
        self._stop_watching()
        self._fail_previews("not_loaded")
        if self.link:
            self.link.close(1001)  # Going away; the program comes back later.
            self.link = None

    @callback
    def async_attach(self, link: Link) -> None:
        """A program connected. A second one with the same key replaces it."""
        old, self.link = self.link, link
        if old:
            old.close(CLOSE_REPLACED)
        self.count("connected")
        self._send_config()
        if self.active:
            self._watch()

    @callback
    def async_detach(self, link: Link) -> None:
        if link is not self.link:
            return
        self.link = None
        self._stop_watching()
        self._fail_previews("not_connected")
        if self.active:
            self.publish_if_changed(SourceState.INACTIVE, "not_connected")

    @callback
    def async_message(self, link: Link, message: dict[str, Any]) -> None:
        if link is not self.link:
            return
        kind = message.get("type")
        if kind == "grid":
            self._grid_received(message)
        elif kind == "status":
            reason = message.get("reason")
            if self.active and reason in PC_REASONS:
                self.publish_if_changed(SourceState.INACTIVE, reason)
                self._watch()
        elif kind == "preview":
            self._preview_received(message)

    @callback
    def _grid_received(self, message: dict[str, Any]) -> None:
        if not self.active or message.get("config") != self._config_id:
            return
        raster = _grid_of(message)
        if raster is None:
            self.count("invalid_grid")
            return
        config_id, when = self._accepted
        now = time.monotonic()
        if config_id == self._config_id and now - when < MIN_SECONDS_BETWEEN_GRIDS:
            return
        self._accepted = (self._config_id, now)
        self.count("captured")
        self.publish_raster(raster, self.settings.revision)
        self._watch()

    @callback
    def _send_config(self) -> None:
        self._config_id += 1
        if self.link is None:
            return
        settings = self.settings
        margins = settings.margins
        self.link.send(
            {
                "type": "config",
                "id": self._config_id,
                "active": self.active,
                "interval": settings.interval,
                "margins": [
                    margins.top,
                    margins.right,
                    margins.bottom,
                    margins.left,
                ],
            }
        )

    @callback
    def _watch(self) -> None:
        """Drop the colours if the program falls silent."""
        self._stop_watching()
        if self.link is None:
            return
        seconds = max(
            2 * self.settings.interval + SIGNAL_GRACE_SECONDS, SIGNAL_MIN_SECONDS
        )
        self._watchdog = async_call_later(self.hass, seconds, self._silent)

    @callback
    def _silent(self, now: datetime) -> None:
        self._watchdog = None
        if self.active:
            self.publish_if_changed(SourceState.INACTIVE, "no_signal")

    @callback
    def _stop_watching(self) -> None:
        if self._watchdog:
            self._watchdog()
            self._watchdog = None

    async def _async_picture(self) -> Picture:
        """The colours of the whole screen: no picture leaves the PC."""
        if not self.active:
            raise picture_error("source_inactive")
        if self.link is None:
            raise picture_error("not_connected")
        self._preview_id += 1
        number = self._preview_id
        future: asyncio.Future[Raster] = self.hass.loop.create_future()
        self._previews[number] = future
        try:
            self.link.send({"type": "preview", "id": number})
            async with asyncio.timeout(CAPTURE_TIMEOUT):
                raster = await future
        except TimeoutError:
            raise picture_error("timeout") from None
        finally:
            self._previews.pop(number, None)
        data, width, height = await self.hass.async_add_executor_job(
            grid_picture, raster.grid
        )
        return Picture(data, "image/png", width, height, raster.black)

    @callback
    def _preview_received(self, message: dict[str, Any]) -> None:
        number = message.get("id")
        future = self._previews.get(number) if isinstance(number, int) else None
        if future is None or future.done():
            return
        if raster := _grid_of(message):
            future.set_result(raster)
            return
        reason = message.get("reason")
        future.set_exception(
            picture_error(reason if reason in PC_REASONS else "capture_failed")
        )

    @callback
    def _fail_previews(self, reason: str) -> None:
        for future in self._previews.values():
            if not future.done():
                future.set_exception(picture_error(reason))

    def diagnostics(self) -> dict[str, Any]:
        return super().diagnostics() | {
            "connected": self.link is not None,
            "paired": bool(self.entry.data.get(CONF_KEY_HASH)),
        }
