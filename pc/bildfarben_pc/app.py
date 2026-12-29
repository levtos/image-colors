"""The program: icon near the clock, connection in the background (Windows only)."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import logging
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from . import link, screens, system
from .shared import VERSION
from .texts import texts
from .tray import Item, Tray

_LOGGER = logging.getLogger(__name__)


def icon_file() -> str:
    """The icon is bundled next to the program."""
    folder = getattr(sys, "_MEIPASS", None) or Path(__file__).parents[1] / "build"
    return str(Path(folder) / "BildfarbenPC.ico")


class PcState:
    """Why the PC has no picture right now, told by Windows."""

    def __init__(self) -> None:
        self.suspended = False
        self.display_on = True

    def set_suspended(self, suspended: bool) -> None:
        self.suspended = suspended

    def set_display(self, on: bool) -> None:
        self.display_on = on

    def problem(self) -> str | None:
        if self.suspended:
            return "suspended"
        if system.session_locked():
            return "locked"
        if not self.display_on:
            return "display_off"
        return None


class App:
    def __init__(self, profile: system.Profile) -> None:
        self.profile = profile
        self.text = texts(system.german())
        self.state = PcState()
        self.status = link.Status.UNPAIRED
        self._settings = profile.load()
        # One thread for everything that touches the screen.
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._screen = screens.DesktopScreen(lambda: self._settings.get("screen"))
        self._loop = asyncio.new_event_loop()
        self._link: Future[None] | None = None
        self._dialog_open = False
        self.tray = Tray(
            icon_file(),
            self.tooltip,
            self.menu,
            self.state.set_suspended,
            self.state.set_display,
        )

    def tooltip(self) -> str:
        return f"{self.text['title']}: {self.text[f'status_{self.status}']}"

    def _set_status(self, status: link.Status) -> None:
        if status != self.status:
            self.status = status
            self.tray.refresh()

    def _remember(self, **changes: str | None) -> None:
        self.profile.save(**changes)
        self._settings = self.profile.load()

    def connect(self) -> bool:
        """(Re)start the connection with what is stored; False if not paired."""
        self.disconnect()
        url, key = self._settings.get("url"), self.profile.read_key()
        if not url or not key:
            self._set_status(link.Status.UNPAIRED)
            return False
        self._link = asyncio.run_coroutine_threadsafe(
            link.serve(
                url,
                key,
                self._screen,
                self.state.problem,
                self._executor,
                self._set_status,
            ),
            self._loop,
        )
        return True

    def disconnect(self) -> None:
        if self._link:
            self._link.cancel()
            self._link = None

    def _choose(self, display_id: str) -> Callable[[], None]:
        def choose() -> None:
            self._remember(screen=display_id)

        return choose

    def _screen_items(self) -> list[Item]:
        try:
            available = screens.displays()
        except OSError:
            return []
        chosen = self._settings.get("screen")
        if chosen is None and available:
            chosen = available[0].id
        items = [
            Item(
                f"{number} · {display.name} "
                f"({display.output.width} × {display.output.height})",
                self._choose(display.id),
                checked=display.id == chosen,
            )
            for number, display in enumerate(available, 1)
        ]
        if not any(item.checked for item in items):
            items.append(Item(self.text["screen_missing"], enabled=False))
        return items

    def menu(self) -> list[Item]:
        text = self.text
        items = [
            Item(self.tooltip(), enabled=False),
            Item(),
            Item(text["screen"], children=self._screen_items()),
            Item(text["pair"], self.show_pairing),
        ]
        if self.profile.read_key():
            items.append(Item(text["unpair"], self.unpair))
        autostart = self.profile.autostart
        items += [
            Item(
                text["autostart"],
                lambda: self.profile.set_autostart(not autostart),
                checked=autostart,
            ),
            Item(),
            Item(text["quit"], self.tray.stop),
        ]
        return items

    async def pair(self, url: str, code: str) -> None:
        url = link.base_url(url)
        key = await link.pair(url, code)
        self.profile.write_key(key)
        self._remember(url=url)

    def show_pairing(self) -> None:
        if self._dialog_open:
            return
        self._dialog_open = True
        try:
            from .dialog import ask_pairing

            if ask_pairing(self.text, self._settings.get("url", ""), self.pair):
                self.connect()
        finally:
            self._dialog_open = False

    def unpair(self) -> None:
        self.disconnect()
        self.profile.set_autostart(False)
        self.profile.forget()
        self._settings = {}
        self._set_status(link.Status.UNPAIRED)

    def run(self) -> None:
        thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        thread.start()
        self.tray.create()
        if not self.connect():
            self.show_pairing()
        try:
            self.tray.run()
        finally:
            self.disconnect()
            self._loop.call_soon_threadsafe(self._loop.stop)
            thread.join(timeout=5)


def self_test() -> None:
    """Check that the built program is complete. Raises if it is not."""
    import numpy as np

    from . import dialog, frames
    from .shared import protocol, raster

    memory = np.zeros((36, 64, 4), dtype=np.uint8)
    memory[:, :, 2] = 255
    image = frames.from_bgra(memory.tobytes(), 64, 36, 64 * 4)
    assert raster.raster_of(image).grid == bytes((255, 0, 0)) * (32 * 18)
    half = np.full((2, 2, 4), 2.5, dtype=np.float16)
    assert frames.from_scrgb(half.tobytes(), 2, 2, 16, 2.5).getpixel((0, 0)) == (
        255,
        255,
        255,
    )
    assert protocol.LINK_PATH
    assert Path(icon_file()).is_file()

    async def never(url: str, code: str) -> None:
        raise AssertionError("nobody presses the button")

    # Builds the real window, so Tcl and Tk have to be complete.
    assert not dialog.ask_pairing(texts(False), "", never, close_after=200)
    screens.enable_dpi_awareness()


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="BildfarbenPC")
    parser.add_argument("--profile", default="", help="separate settings and key")
    parser.add_argument("--self-test", action="store_true")
    options = parser.parse_args(arguments)
    if options.self_test:
        try:
            self_test()
        # A windowed program would show a message box and never end in CI.
        except Exception:
            _LOGGER.exception("Self-test failed")
            return 1
        return 0
    screens.enable_dpi_awareness()
    profile = system.Profile(options.profile)
    if not system.single_instance(profile.name):
        text = texts(system.german())
        ctypes.windll.user32.MessageBoxW(None, text["running"], text["title"], 0x40)
        return 0
    _LOGGER.debug("Bildfarben %s", VERSION)
    App(profile).run()
    return 0
