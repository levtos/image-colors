"""What every picture source has in common.

A source publishes results. A new kind of source (for example a PC screen) only
has to subclass `Source`.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import MARGIN_KEYS
from .raster import Margins, Raster


class SourceState(StrEnum):
    READY = "ready"
    BLACK = "black"
    INACTIVE = "inactive"
    ERROR = "error"


@dataclass(frozen=True)
class Result:
    """One published result. The grid is empty unless there are colours."""

    state: SourceState
    grid: bytes
    sequence: int
    captured_at: datetime
    reason: str | None
    # Set if the grid was taken with overridden settings (see live.py).
    revision: str | None = None


def margins_from(options: Mapping[str, Any]) -> Margins:
    """Read the margins of a source; they are stored in percent."""
    return Margins(*(options.get(key, 0) / 100 for key in MARGIN_KEYS))


class Source(ABC):
    """A picture source of one config entry."""

    source_type: str

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.active = False
        self.counters: dict[str, int] = {}
        self.result = Result(SourceState.INACTIVE, b"", 0, dt_util.utcnow(), None)
        self._listeners: list[Callable[[], None]] = []

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def publish(
        self,
        state: SourceState,
        grid: bytes = b"",
        reason: str | None = None,
        revision: str | None = None,
    ) -> None:
        # Milliseconds keep the number rising across restarts without storage.
        sequence = max(self.result.sequence + 1, int(time.time() * 1000))
        self.result = Result(state, grid, sequence, dt_util.utcnow(), reason, revision)
        self.async_notify()

    @callback
    def publish_raster(self, raster: Raster, revision: str | None = None) -> None:
        state = SourceState.BLACK if raster.black else SourceState.READY
        self.publish(state, raster.grid, revision=revision)

    @callback
    def publish_if_changed(self, state: SourceState, reason: str | None) -> None:
        """Publish a state without colours, but only once."""
        if (self.result.state, self.result.reason) != (state, reason) or (
            not self.result.sequence
        ):
            self.publish(state, reason=reason)

    @callback
    def async_notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def count(self, key: str) -> None:
        self.counters[key] = self.counters.get(key, 0) + 1

    @abstractmethod
    async def async_setup(self) -> None:
        """Prepare the source. Called before the entities are created."""

    @abstractmethod
    async def async_set_active(self, active: bool) -> None:
        """Start or stop producing results."""

    @abstractmethod
    async def async_apply_options(self) -> None:
        """Take over changed options without a reload."""

    @abstractmethod
    async def async_unload(self) -> None:
        """Stop everything."""

    def extra_attributes(self) -> dict[str, Any]:
        """Attributes of the colour grid that only some sources have."""
        return {}

    def diagnostics(self) -> dict[str, Any]:
        """Details for the diagnostics download. Must not contain private data."""
        return {
            "source_type": self.source_type,
            "active": self.active,
            "state": self.result.state,
            "last_reason": self.result.reason,
            "counters": dict(self.counters),
        }
