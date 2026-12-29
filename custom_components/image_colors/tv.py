"""The TV source: one capture per interval while it is switched on."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)

from .const import (
    CAPTURE_COMMAND,
    CAPTURE_TIMEOUT,
    CONF_FINGERPRINT,
    CONF_TV_ENTITY,
    DOMAIN,
    SOURCE_TV,
    TV_INTERVAL_DEFAULT,
    WEBOSTV_DOMAIN,
)
from .live import CaptureSettings, LiveSource, Picture, picture_error
from .raster import (
    ImageError,
    Margins,
    Raster,
    crop_margins,
    decode,
    is_black,
    picture_jpeg,
    raster_of,
)
from .source import SourceState
from .tv_client import (
    CaptureError,
    CertificateChanged,
    async_capture_url,
    async_fetch,
)

_LOGGER = logging.getLogger(__name__)


def certificate_issue_id(entry_id: str) -> str:
    return f"certificate_changed_{entry_id}"


def _convert(data: bytes, margins: Margins) -> Raster:
    image = decode(data, formats=("JPEG",))
    return raster_of(crop_margins(image, margins))


def _shrink(data: bytes) -> Picture:
    # The whole picture, without margins: it is used to set them.
    image = decode(data, formats=("JPEG",))
    small, width, height = picture_jpeg(image)
    return Picture(small, "image/jpeg", width, height, is_black(image))


class TVSource(LiveSource):
    """Captures of an LG webOS TV, taken through the official integration."""

    source_type = SOURCE_TV
    default_interval = TV_INTERVAL_DEFAULT

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self.last_duration: float | None = None
        # Ticks left out since switching on because a capture was running.
        self.skipped_ticks = 0
        self._generation = 0
        # The interval and "get picture" never ask the TV at the same time.
        self._capturing = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._tracker: CALLBACK_TYPE | None = None

    def _tv_entity_id(self) -> str | None:
        return er.async_resolve_entity_id(
            er.async_get(self.hass), self.entry.data[CONF_TV_ENTITY]
        )

    def _tv_problem(self) -> str | None:
        """Return why the TV must not be asked right now."""
        entity_id = self._tv_entity_id()
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return "tv_unavailable"
        if state.state == STATE_OFF:
            return "tv_off"
        return None

    def _tv_host(self) -> str | None:
        """The host of the webostv entry; it follows address changes there."""
        entity_id = self._tv_entity_id()
        entity = er.async_get(self.hass).async_get(entity_id) if entity_id else None
        if entity is None or entity.config_entry_id is None:
            return None
        webostv = self.hass.config_entries.async_get_entry(entity.config_entry_id)
        return webostv.data.get("host") if webostv else None

    async def async_setup(self) -> None:
        # A TV source is always off after a restart.
        self.publish(SourceState.INACTIVE)

    async def async_set_active(self, active: bool) -> None:
        if active == self.active:
            if not active:
                # Switching off means: back to the own settings.
                self.async_set_override(None)
            return
        self.active = active
        if not active:
            self._override = None
            self._stop()
            self.publish(SourceState.INACTIVE)
            return
        self.skipped_ticks = 0
        if entity_id := self._tv_entity_id():
            self._tracker = async_track_state_change_event(
                self.hass, entity_id, self._tv_changed
            )
        self._start_timer()
        if problem := self._tv_problem():
            self.publish(SourceState.INACTIVE, reason=problem)
        else:
            # Shown until the first capture arrives.
            self.async_notify()
            self._tick()

    async def async_apply_options(self) -> None:
        if self.active:
            self._start_timer()
        # The interval entity shows the new value.
        self.async_notify()

    async def async_unload(self) -> None:
        self.active = False
        self._stop()

    @callback
    def _settings_changed(self) -> None:
        if not self.active:
            return
        self._start_timer()
        # A running capture is left alone; the next one follows right after it.
        if not self._task or self._task.done():
            self._tick()

    @callback
    def _start_timer(self) -> None:
        if self._timer:
            self._timer()
        self._timer = async_track_time_interval(
            self.hass, self._tick, timedelta(seconds=self.settings.interval)
        )

    @callback
    def _stop(self) -> None:
        self._discard()
        for remove in (self._timer, self._tracker):
            if remove:
                remove()
        self._timer = self._tracker = None

    @callback
    def _discard(self) -> None:
        """Drop a capture that is still on its way."""
        self._generation += 1
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    @callback
    def _tv_changed(self, event: Event[EventStateChangedData]) -> None:
        if problem := self._tv_problem():
            self._discard()
            self.publish_if_changed(SourceState.INACTIVE, problem)

    @callback
    def _tick(self, now: datetime | None = None) -> None:
        if not self.active:
            return
        if self._task and not self._task.done():
            # Never stacked and never caught up: this tick is simply left out.
            self.skipped_ticks += 1
            return
        if self._capturing.locked():
            # A single picture is being fetched; this tick is left out.
            return
        if problem := self._tv_problem():
            self.publish_if_changed(SourceState.INACTIVE, problem)
            return
        self._task = self.entry.async_create_background_task(
            self.hass,
            self._async_capture(self._generation, self.settings),
            f"{DOMAIN}_capture",
        )

    async def _async_capture(self, generation: int, used: CaptureSettings) -> None:
        """Take one capture within one deadline. There are no retries."""
        started = time.monotonic()
        raster: Raster | None = None
        error: CaptureError | None = None
        try:
            async with asyncio.timeout(CAPTURE_TIMEOUT):
                async with self._capturing:
                    data = await self._async_fetch_tv()
                raster = await self.hass.async_add_executor_job(
                    _convert, data, used.margins
                )
        except TimeoutError:
            error = CaptureError("timeout")
        except CaptureError as err:
            error = err
        except ImageError:
            error = CaptureError("decode_failed")
        except Exception as err:  # The next interval simply tries again.
            _LOGGER.debug("Capture failed: %s", type(err).__name__)
            error = CaptureError("fetch_failed")

        # Switched off, unloaded or TV gone while we were busy: drop the result.
        if generation != self._generation or self._tv_problem():
            return
        self.last_duration = round(time.monotonic() - started, 2)
        issue_id = certificate_issue_id(self.entry.entry_id)
        if error:
            self.count(f"failed_{error.reason}")
            if isinstance(error, CertificateChanged):
                self._create_certificate_issue(issue_id, error.fingerprint)
            self.publish(SourceState.ERROR, reason=error.reason, revision=used.revision)
        elif raster:
            self.count("captured")
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            self.publish_raster(raster, used.revision)
        if used != self.settings:
            # Changed meanwhile: do not wait a whole interval for the new ones.
            self._task = None
            self._tick()

    async def _async_picture(self) -> Picture:
        if problem := self._tv_problem():
            raise picture_error(problem)
        try:
            async with asyncio.timeout(CAPTURE_TIMEOUT):
                async with self._capturing:
                    data = await self._async_fetch_tv()
                return await self.hass.async_add_executor_job(_shrink, data)
        except TimeoutError:
            reason = "timeout"
        except CertificateChanged as err:
            self._create_certificate_issue(
                certificate_issue_id(self.entry.entry_id), err.fingerprint
            )
            reason = err.reason
        except CaptureError as err:
            reason = err.reason
        except ImageError:
            reason = "decode_failed"
        except Exception as err:  # The message could contain the TV address.
            _LOGGER.debug("Picture failed: %s", type(err).__name__)
            reason = "fetch_failed"
        self.count(f"picture_failed_{reason}")
        raise picture_error(reason)

    async def _async_fetch_tv(self) -> bytes:
        entity_id = self._tv_entity_id()
        host = self._tv_host()
        if not entity_id or not host:
            raise CaptureError("tv_missing")
        try:
            response = await self.hass.services.async_call(
                WEBOSTV_DOMAIN,
                "command",
                {"entity_id": entity_id, "command": CAPTURE_COMMAND},
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # The message could contain the TV address.
            _LOGGER.debug("Capture command failed: %s", type(err).__name__)
            raise CaptureError("command_failed") from None
        answer: Any = (response or {}).get(entity_id)
        if (
            not isinstance(answer, dict)
            or answer.get("returnValue") is not True
            or not isinstance(answer.get("imageUri"), str)
        ):
            raise CaptureError("invalid_response")
        url = await async_capture_url(answer["imageUri"], host)
        return await async_fetch(
            async_get_clientsession(self.hass),
            url,
            bytes.fromhex(self.entry.data[CONF_FINGERPRINT]),
        )

    @callback
    def _create_certificate_issue(self, issue_id: str, fingerprint: bytes) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="certificate_changed",
            translation_placeholders={"name": self.entry.title},
            data={"entry_id": self.entry.entry_id, "fingerprint": fingerprint.hex()},
        )

    def extra_attributes(self) -> dict[str, Any]:
        return super().extra_attributes() | {
            "last_capture_seconds": self.last_duration,
            "skipped_ticks": self.skipped_ticks,
        }

    def diagnostics(self) -> dict[str, Any]:
        return super().diagnostics() | {
            "last_capture_seconds": self.last_duration,
            "skipped_ticks": self.skipped_ticks,
        }
