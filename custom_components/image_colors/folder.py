"""The picture folder source: playback of stored grids and background import."""

from __future__ import annotations

import asyncio
import logging
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from . import folder_store
from .const import (
    CONF_FOLDER_ID,
    CONF_INTERVAL,
    CONF_MODE,
    DOMAIN,
    FOLDER_INTERVAL_DEFAULT,
    MODE_LOOP,
    MODE_ONCE,
    SOURCE_FOLDER,
)
from .folder_store import Picture
from .importer import ImportFailed, VersionBuilder, list_directory, list_zip
from .raster import Raster
from .source import Source, SourceState, margins_from

_LOGGER = logging.getLogger(__name__)

_PROGRESS_EVERY_SECONDS = 2


@dataclass
class ImportRequest:
    """What to import. An uploaded ZIP is deleted afterwards."""

    path: Path
    is_zip: bool


PENDING_IMPORTS: HassKey[dict[str, ImportRequest]] = HassKey(f"{DOMAIN}_pending")


def base_dir(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(DOMAIN))


def import_dir(hass: HomeAssistant) -> Path:
    """Where people put directories with pictures."""
    return base_dir(hass) / "import"


def folder_dir(hass: HomeAssistant, folder_id: str) -> Path:
    return base_dir(hass) / "folders" / folder_id


def staging_dir(hass: HomeAssistant, folder_id: str) -> Path:
    return base_dir(hass) / "staging" / folder_id


def list_import_directories(root: Path) -> list[str]:
    """Create the import directory if needed and list what can be chosen."""
    root.mkdir(parents=True, exist_ok=True)
    return sorted(
        child.name
        for child in root.iterdir()
        if child.is_dir() and not child.is_symlink() and not child.name.startswith(".")
    )


def remove_folder_data(hass: HomeAssistant, folder_id: str) -> None:
    folder_store.remove(folder_dir(hass, folder_id))
    folder_store.remove(staging_dir(hass, folder_id))


def import_notification_id(entry_id: str) -> str:
    return f"{DOMAIN}_import_{entry_id}"


def state_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Remembers whether a folder is playing and since when."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


def _prepare(folder: Path, staging: Path, keep_staging: bool) -> None:
    """Clear what an interrupted import left behind."""
    folder.mkdir(parents=True, exist_ok=True)
    folder_store.tidy(folder)
    if not keep_staging:
        folder_store.remove(staging)


def _snapshot(folder: Path) -> tuple[Path | None, list[Picture]]:
    return folder_store.resolve(folder) or (None, [])


def _finish_import(builder: VersionBuilder, folder: Path) -> None:
    # Pictures may have been deselected while the import was running.
    builder.keep_selection(folder_store.load(folder))
    builder.finish()
    folder_store.activate(folder, builder.version)


def _set_enabled(folder: Path, page: set[str], disabled: set[str]) -> None:
    try:
        found = folder_store.resolve(folder)
    except folder_store.Unreadable:
        return
    if found is None:
        return
    version, pictures = found
    folder_store.write_index(
        version,
        [
            replace(picture, enabled=picture.name not in disabled)
            if picture.name in page
            else picture
            for picture in pictures
        ],
    )


class FolderSource(Source):
    """Plays the stored grids of a folder; the position follows from the start."""

    source_type = SOURCE_FOLDER

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry)
        self.folder_id: str = entry.data[CONF_FOLDER_ID]
        self.folder = folder_dir(hass, self.folder_id)
        self.pictures: list[Picture] = []
        self.unreadable = False
        self.importing = False
        self._lock = asyncio.Lock()
        self._store = state_store(hass, entry.entry_id)
        self._started: datetime | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._loaded = 0
        self._shown: tuple[int, int] | None = None

    @property
    def interval(self) -> int:
        return self.entry.options.get(CONF_INTERVAL, FOLDER_INTERVAL_DEFAULT)

    async def async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        request = self.hass.data.get(PENDING_IMPORTS, {}).pop(self.folder_id, None)
        await self.hass.async_add_executor_job(
            _prepare,
            self.folder,
            staging_dir(self.hass, self.folder_id),
            request is not None,
        )
        await self._async_load()
        if stored.get("active") and (started := stored.get("started")):
            self._started = dt_util.parse_datetime(started)
            self.active = self._started is not None
        self.publish(SourceState.INACTIVE)
        if request:
            self.async_start_import(request)
        elif stored.get("importing"):
            self._notify(await self._async_texts(), "import_interrupted")
            await self._async_save()
        self._play()

    async def async_set_active(self, active: bool) -> None:
        if active == self.active:
            return
        self.active = active
        self._started = dt_util.utcnow() if active else None
        self._shown = None
        if active:
            self._play()
            self.async_notify()
        else:
            self._cancel_timer()
            self.publish(SourceState.INACTIVE)
        await self._async_save()

    async def _async_save(self) -> None:
        # "importing" stays set if Home Assistant stops during an import.
        await self._store.async_save(
            {
                "active": self.active,
                "started": self._started.isoformat() if self._started else None,
                "importing": self.importing,
            }
        )

    async def async_apply_options(self) -> None:
        self._play()

    async def async_unload(self) -> None:
        self._cancel_timer()

    async def _async_load(self) -> None:
        try:
            self.pictures = await self.hass.async_add_executor_job(
                folder_store.load, self.folder
            )
            self.unreadable = False
        except folder_store.Unreadable:
            _LOGGER.error("Stored pictures cannot be read; nothing was deleted")
            self.pictures = []
            self.unreadable = True

    async def async_reload_pictures(self) -> None:
        await self._async_load()
        self._loaded += 1
        self._shown = None
        self._play()

    async def async_set_enabled(self, page: set[str], disabled: set[str]) -> None:
        """Select or deselect the pictures of one page."""
        async with self._lock:
            await self.hass.async_add_executor_job(
                _set_enabled, self.folder, page, disabled
            )
            await self.async_reload_pictures()

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _play(self, now: datetime | None = None) -> None:
        """Publish the picture that is due and wait for the next one."""
        self._cancel_timer()
        if not self.active or self._started is None:
            return
        pictures = [picture for picture in self.pictures if picture.enabled]
        if not pictures:
            self._shown = None
            if self.importing:
                self.publish_if_changed(SourceState.INACTIVE, "importing")
            else:
                reason = "unreadable" if self.unreadable else "no_images"
                self.publish_if_changed(SourceState.ERROR, reason)
            return

        count = len(pictures)
        once = self.entry.options.get(CONF_MODE, MODE_LOOP) == MODE_ONCE
        elapsed = (dt_util.utcnow() - self._started).total_seconds()
        # Timers may fire a few milliseconds early.
        step = max(int((elapsed + 0.05) // self.interval), 0)
        if count == 1:
            step = 0
        elif once:
            step = min(step, count - 1)
        if self._shown != (self._loaded, step):
            self._shown = (self._loaded, step)
            picture = pictures[step % count]
            self.publish_raster(Raster(picture.grid, picture.black))
        if count > 1 and not (once and step == count - 1):
            due = self._started + timedelta(seconds=(step + 1) * self.interval)
            self._timer = async_track_point_in_utc_time(self.hass, self._play, due)

    @callback
    def async_start_import(self, request: ImportRequest) -> None:
        self.importing = True
        self.entry.async_create_background_task(
            self.hass, self._async_import(request), f"{DOMAIN}_import"
        )

    async def _async_texts(self) -> dict[str, str]:
        strings = await async_get_translations(
            self.hass, self.hass.config.language, "exceptions", [DOMAIN]
        )
        prefix = f"component.{DOMAIN}.exceptions."
        return {
            key.removeprefix(prefix).removesuffix(".message"): value
            for key, value in strings.items()
        }

    @property
    def notification_id(self) -> str:
        return import_notification_id(self.entry.entry_id)

    @callback
    def _notify(self, texts: dict[str, str], key: str, **values: Any) -> None:
        persistent_notification.async_create(
            self.hass,
            texts.get(key, key).format(**values),
            title=f"Bildfarben: {self.entry.title}",
            notification_id=self.notification_id,
        )

    async def _async_import(self, request: ImportRequest) -> None:
        """Build a new version next to the old one and switch when complete."""
        run = self.hass.async_add_executor_job
        texts = await self._async_texts()
        version = self.folder / f"v{time.time_ns()}"
        archive: zipfile.ZipFile | None = None
        done = False
        failure: str | None = None
        try:
            await self._async_save()
            self._notify(texts, "import_started")
            previous, existing = await run(_snapshot, self.folder)
            if request.is_zip:
                try:
                    archive = await run(zipfile.ZipFile, request.path)
                except (OSError, zipfile.BadZipFile) as err:
                    raise ImportFailed("not_a_zip") from err
                listing = await run(list_zip, archive)
            else:
                listing = await run(list_directory, request.path)
            builder = await run(
                VersionBuilder,
                version,
                margins_from(self.entry.options),
                previous,
                existing,
            )
            reported = time.monotonic()
            for number, item in enumerate(listing.items, 1):
                await run(builder.add, item)
                if time.monotonic() - reported >= _PROGRESS_EVERY_SECONDS:
                    reported = time.monotonic()
                    self._notify(
                        texts,
                        "import_progress",
                        done=number,
                        total=len(listing.items),
                    )
            summary = builder.summary
            skipped = listing.skipped + summary.skipped
            if not summary.added and not summary.replaced:
                raise ImportFailed("no_pictures")
            async with self._lock:
                # The switch is never abandoned half way: wait for it even if
                # the import is cancelled right now.
                switching = run(_finish_import, builder, self.folder)
                try:
                    await asyncio.shield(switching)
                except asyncio.CancelledError:
                    await switching
                    raise
            done = True
            self.count("imports")
            self._notify(
                texts,
                "import_done",
                added=summary.added,
                replaced=summary.replaced,
                skipped=skipped.total(),
                details=_details(texts, skipped),
            )
        except ImportFailed as err:
            failure = err.reason
        except folder_store.Unreadable:
            failure = "unreadable"
        except Exception as err:
            _LOGGER.error("Import failed: %s", type(err).__name__)
            failure = "unexpected"
        finally:
            if archive:
                archive.close()
        # A cancelled import ends above and deletes nothing: the next start
        # tidies up and reports the interruption.
        if failure:
            self.count("imports_failed")
            self._notify(texts, "import_failed", reason=texts.get(failure, ""))
        if not done:
            await run(folder_store.remove, version)
        if request.is_zip:
            await run(folder_store.remove, staging_dir(self.hass, self.folder_id))
        self.importing = False
        await self._async_save()
        await self.async_reload_pictures()

    def diagnostics(self) -> dict[str, Any]:
        return super().diagnostics() | {
            "interval": self.interval,
            "mode": self.entry.options.get(CONF_MODE, MODE_LOOP),
            "pictures": len(self.pictures),
            "disabled": sum(not picture.enabled for picture in self.pictures),
            "importing": self.importing,
            "unreadable": self.unreadable,
        }


def _details(texts: dict[str, str], skipped: Counter[str]) -> str:
    return ", ".join(
        f"{count} × {texts.get(reason, reason)}"
        for reason, count in sorted(skipped.items())
    )
