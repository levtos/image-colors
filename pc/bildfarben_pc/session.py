"""One connection to Home Assistant: capture only while asked to.

No Windows calls here: the screen and the state of the PC are handed in.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from typing import Any, Protocol

from PIL import Image

from .shared import protocol, raster

_LOGGER = logging.getLogger(__name__)

# How often the state of the PC is looked at, whatever the interval is.
CHECK_SECONDS = 1.0


class CaptureFailed(Exception):
    """There is no picture. `reason` is one of `protocol.PC_REASONS`."""

    def __init__(self, reason: str = "capture_failed") -> None:
        super().__init__(reason)
        self.reason = reason


class Screen(Protocol):
    """The chosen screen. All calls come from one thread."""

    def grab(self) -> Image.Image:
        """Return what the screen shows now."""

    def close(self) -> None:
        """Stop capturing and free everything."""


@dataclass(frozen=True)
class Config:
    """What Home Assistant wants."""

    number: int
    active: bool
    interval: float
    margins: raster.Margins


def read_config(message: dict[str, Any]) -> Config:
    """Read a "config" message; anything odd means: do not capture."""
    try:
        number = int(message["id"])
        interval = max(float(message["interval"]), 1.0)
        margins = raster.Margins(*(float(value) for value in message["margins"]))
        active = message["active"] is True
    except KeyError, TypeError, ValueError:
        return Config(0, False, 1.0, raster.Margins())
    return Config(number, active, interval, margins)


def _grid_fields(result: raster.Raster) -> dict[str, Any]:
    return {
        "grid": base64.b64encode(result.grid).decode("ascii"),
        "black": result.black,
    }


class Session:
    """Serves one open websocket until it closes."""

    def __init__(
        self,
        socket: Any,
        screen: Screen,
        problem: Callable[[], str | None],
        executor: Executor | None,
        on_active: Callable[[bool], None] = lambda active: None,
    ) -> None:
        self._socket = socket
        self._screen = screen
        self._problem = problem
        self._executor = executor
        self._on_active = on_active
        self._config = Config(0, False, 1.0, raster.Margins())
        self._previews: list[int] = []
        self._wake = asyncio.Event()
        self._capturing = False
        self._reported: str | None = None
        self._due = 0.0
        # The last picture computed: a screen that did not change hands out
        # the very same object again, and its grid is still the right one.
        self._computed: tuple[Image.Image, raster.Margins, raster.Raster] | None = None

    async def run(self) -> None:
        worker = asyncio.create_task(self._work())
        reader = asyncio.create_task(self._read())
        try:
            done, _ = await asyncio.wait(
                {worker, reader}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                task.result()
        finally:
            for task in (worker, reader):
                task.cancel()
            await asyncio.gather(worker, reader, return_exceptions=True)
            await self._release()
            self._on_active(False)

    async def _read(self) -> None:
        async for message in self._socket:
            try:
                data = message.json()
            except TypeError, ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("type") == "config":
                self._config = read_config(data)
                # New settings count at once.
                self._due = 0.0
                self._on_active(self._config.active)
            elif data.get("type") == "preview" and isinstance(data.get("id"), int):
                self._previews.append(data["id"])
            self._wake.set()

    async def _call(self, function: Callable[..., Any], *arguments: Any) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, function, *arguments)

    async def _release(self) -> None:
        self._computed = None
        if self._capturing:
            self._capturing = False
            await self._call(self._screen.close)

    def _take(self, margins: raster.Margins) -> raster.Raster:
        image = self._screen.grab()
        if self._computed:
            last, used, result = self._computed
            if last is image and used == margins:
                return result
        result = raster.raster_of(raster.crop_margins(image, margins))
        self._computed = (image, margins, result)
        return result

    async def _capture(self, margins: raster.Margins) -> raster.Raster:
        self._capturing = True
        try:
            return await self._call(self._take, margins)
        except CaptureFailed:
            await self._release()
            raise
        except Exception as err:  # A driver can fail in many ways.
            _LOGGER.debug("Capture failed: %s", type(err).__name__)
            await self._release()
            raise CaptureFailed from None

    async def _work(self) -> None:
        while True:
            self._wake.clear()
            config = self._config
            while self._previews:
                await self._answer_preview(self._previews.pop(0))
            if not config.active:
                await self._release()
                self._reported = None
                await self._wake.wait()
                continue
            now = time.monotonic()
            if reason := self._problem():
                await self._release()
                # At once when it changes, then once per interval as a sign of life.
                if reason != self._reported or now >= self._due:
                    self._due = now + config.interval
                    await self._status(reason)
            else:
                if self._reported is not None:
                    self._reported = None
                    self._due = 0.0
                if now >= self._due:
                    self._due = now + config.interval
                    await self._tick(config)
            wait = min(max(self._due - time.monotonic(), 0.0), CHECK_SECONDS)
            try:
                async with asyncio.timeout(wait):
                    await self._wake.wait()
            except TimeoutError:
                pass

    async def _tick(self, config: Config) -> None:
        try:
            result = await self._capture(config.margins)
        except CaptureFailed as err:
            await self._status(err.reason)
            # Keep saying so; the next try is one interval away.
            self._reported = None
            return
        # Settings that changed meanwhile: Home Assistant drops this grid.
        await self._socket.send_json(
            {"type": "grid", "config": config.number, **_grid_fields(result)}
        )

    async def _status(self, reason: str) -> None:
        self._reported = reason
        await self._socket.send_json({"type": "status", "reason": reason})

    async def _answer_preview(self, number: int) -> None:
        """One grid of the whole screen, only while the source is active."""
        answer: dict[str, Any] = {"type": "preview", "id": number}
        reason = self._problem() if self._config.active else "capture_failed"
        if reason is None:
            try:
                answer |= _grid_fields(await self._capture(raster.Margins()))
            except CaptureFailed as err:
                reason = err.reason
        if reason is not None:
            answer["reason"] = reason
        if reason is None or reason in protocol.PC_REASONS:
            await self._socket.send_json(answer)
