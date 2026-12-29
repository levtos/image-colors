"""What live sources (TV, PC screen) have in common.

A live source has its own interval and margins, stored in the options. A caller
may override both for a while, for example per title. The override lives in
memory only: switching the source off or restarting Home Assistant drops it.
"""

from __future__ import annotations

import asyncio
import base64
from abc import abstractmethod
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import CONF_INTERVAL, DOMAIN
from .raster import Margins
from .source import Source, margins_from


@dataclass(frozen=True)
class CaptureSettings:
    """What one capture is taken with. `revision` belongs to the override."""

    interval: int
    margins: Margins
    revision: str | None = None


def picture_error(reason: str) -> HomeAssistantError:
    """Why there is no picture; the key is `picture_<reason>`."""
    return HomeAssistantError(
        translation_domain=DOMAIN, translation_key=f"picture_{reason}"
    )


@dataclass(frozen=True)
class Picture:
    """One fetched picture. It only ever lives in the answer of the action."""

    data: bytes
    content_type: str
    width: int
    height: int
    black: bool


class LiveSource(Source):
    """A source that takes pictures of something that is running right now."""

    default_interval: int

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self._override: CaptureSettings | None = None
        self._picture_task: asyncio.Task[Picture] | None = None

    @property
    def interval(self) -> int:
        """The source's own interval, without an override."""
        return self.entry.options.get(CONF_INTERVAL, self.default_interval)

    @property
    def settings(self) -> CaptureSettings:
        """The settings the next capture is taken with."""
        if self._override:
            return self._override
        return CaptureSettings(self.interval, margins_from(self.entry.options))

    @callback
    def async_set_override(self, override: CaptureSettings | None) -> None:
        """Use other settings for a while, or go back to the own ones."""
        before = self.settings
        self._override = override
        # Repeating the same values must not restart anything.
        if self.settings == before:
            return
        self._settings_changed()
        self.async_notify()

    async def async_get_picture(self) -> dict[str, Any]:
        """Fetch one picture. Callers asking at the same time share it.

        Neither the grid nor the switch changes, and nothing is kept.
        """
        task = self._picture_task
        if task is None or task.done():
            task = self._picture_task = self.entry.async_create_background_task(
                self.hass, self._async_picture(), f"{DOMAIN}_picture"
            )
        try:
            picture = await asyncio.shield(task)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if task.cancelled() and current and not current.cancelling():
                raise picture_error("not_loaded") from None
            raise
        finally:
            if task.done() and self._picture_task is task:
                self._picture_task = None
        return {
            "source_type": self.source_type,
            "content_type": picture.content_type,
            "width": picture.width,
            "height": picture.height,
            "image": base64.b64encode(picture.data).decode("ascii"),
            "black": picture.black,
            "reason": "black_or_protected" if picture.black else None,
            "captured_at": dt_util.utcnow().isoformat(),
        }

    @abstractmethod
    async def _async_picture(self) -> Picture:
        """Take one picture within a deadline, without retries."""

    @abstractmethod
    def _settings_changed(self) -> None:
        """Continue with `self.settings`."""

    def extra_attributes(self) -> dict[str, Any]:
        # The revision belongs to the grid shown, the interval to what runs now.
        return {"revision": self.result.revision, "interval": self.settings.interval}

    def diagnostics(self) -> dict[str, Any]:
        return super().diagnostics() | {
            "interval": self.interval,
            "effective_interval": self.settings.interval,
            "override": self._override is not None,
        }
