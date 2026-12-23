"""Read pictures from a ZIP or a directory into a new folder version.

Nothing is unpacked to paths taken from the archive: every member is read into
memory and only its colour grid and a small preview are written. All functions
block.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from .folder_store import THUMBS, Picture, write_index
from .raster import (
    ImageError,
    Margins,
    crop_margins,
    crop_to_16_9,
    decode,
    raster_of,
    thumbnail_jpeg,
)

MAX_PICTURES = 2000
MAX_UNPACKED_BYTES = 2 * 1024**3
MAX_FILE_BYTES = 200 * 1024**2
SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
_SYSTEM_FILES = ("thumbs.db", "desktop.ini")


class ImportFailed(Exception):
    """The whole import is refused. `reason` is a short, stable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class FileSkipped(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Item:
    """One picture to import. `read` returns its bytes."""

    name: str
    read: Callable[[], bytes]


@dataclass
class Listing:
    items: list[Item]
    skipped: Counter[str] = field(default_factory=Counter)


@dataclass
class Summary:
    added: int = 0
    replaced: int = 0
    skipped: Counter[str] = field(default_factory=Counter)


def natural_key(name: str) -> tuple[list[str | int], str]:
    """Sort numbers by value: 2 comes before 10."""
    parts = re.split(r"([0-9]+)", name.casefold())
    return [int(p) if i % 2 else p for i, p in enumerate(parts)], name


def _is_noise(parts: tuple[str, ...]) -> bool:
    """Files an operating system adds on its own are passed over silently."""
    return any(part.startswith(".") or part == "__MACOSX" for part in parts) or (
        parts[-1].lower() in _SYSTEM_FILES
    )


def _finish(items: dict[str, Item], skipped: Counter[str]) -> Listing:
    ordered = [items[name] for name in sorted(items, key=natural_key)]
    if len(ordered) > MAX_PICTURES:
        skipped["limit"] += len(ordered) - MAX_PICTURES
        ordered = ordered[:MAX_PICTURES]
    return Listing(ordered, skipped)


def list_zip(archive: zipfile.ZipFile) -> Listing:
    """Check the members of an archive and return the pictures in it."""
    items: dict[str, Item] = {}
    skipped: Counter[str] = Counter()
    total = 0

    def reader(info: zipfile.ZipInfo) -> Callable[[], bytes]:
        def read() -> bytes:
            try:
                with archive.open(info) as member:
                    data = member.read(MAX_FILE_BYTES + 1)
            except Exception as err:  # Bad CRC, unknown compression, ...
                raise FileSkipped("broken") from err
            if len(data) > MAX_FILE_BYTES:
                raise FileSkipped("file_too_large")
            return data

        return read

    for info in archive.infolist():
        if info.is_dir():
            continue
        name = info.filename
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or "\\" in name
            or ".." in path.parts
            or re.match(r"[A-Za-z]:", name)
            or not path.parts
        ):
            skipped["unsafe_path"] += 1
            continue
        if stat.S_ISLNK(info.external_attr >> 16):
            skipped["link"] += 1
            continue
        if _is_noise(path.parts):
            continue
        if path.suffix.lower() not in SUFFIXES:
            skipped["not_a_picture"] += 1
            continue
        if info.flag_bits & 0x1:
            skipped["encrypted"] += 1
            continue
        total += info.file_size
        if total > MAX_UNPACKED_BYTES:
            raise ImportFailed("too_large")
        items[str(path)] = Item(str(path), reader(info))
    return _finish(items, skipped)


def list_directory(root: Path) -> Listing:
    """Return the pictures below a directory. Links are not followed."""
    items: dict[str, Item] = {}
    skipped: Counter[str] = Counter()
    total = 0

    def reader(path: Path) -> Callable[[], bytes]:
        def read() -> bytes:
            try:
                with path.open("rb") as file:
                    data = file.read(MAX_FILE_BYTES + 1)
            except OSError as err:
                raise FileSkipped("broken") from err
            if len(data) > MAX_FILE_BYTES:
                raise FileSkipped("file_too_large")
            return data

        return read

    if not root.is_dir() or root.is_symlink():
        raise ImportFailed("directory_missing")
    for base, directories, files in os.walk(root):
        for directory in list(directories):
            if os.path.islink(os.path.join(base, directory)):
                skipped["link"] += 1
                directories.remove(directory)
        for filename in files:
            path = Path(base) / filename
            relative = path.relative_to(root)
            if _is_noise(relative.parts):
                continue
            if path.is_symlink():
                skipped["link"] += 1
                continue
            if path.suffix.lower() not in SUFFIXES:
                skipped["not_a_picture"] += 1
                continue
            total += path.stat().st_size
            if total > MAX_UNPACKED_BYTES:
                raise ImportFailed("too_large")
            items[relative.as_posix()] = Item(relative.as_posix(), reader(path))
    return _finish(items, skipped)


class VersionBuilder:
    """Collects the pictures of a new version in its own directory."""

    def __init__(
        self,
        version: Path,
        margins: Margins,
        previous: Path | None,
        existing: list[Picture],
    ) -> None:
        self.version = version
        self.margins = margins
        self.summary = Summary()
        self._previous = previous
        self._existing = {picture.name: picture for picture in existing}
        self._new: dict[str, Picture] = {}
        self._counter = 0
        (version / THUMBS).mkdir(parents=True)

    def _next_thumb(self) -> str:
        self._counter += 1
        return f"{self._counter:05d}.jpg"

    def add(self, item: Item) -> None:
        """Convert one picture. A damaged one is skipped, the rest counts."""
        replaces = item.name in self._existing
        kept = len(self._existing.keys() | self._new.keys())
        if not replaces and kept >= MAX_PICTURES:
            self.summary.skipped["limit"] += 1
            return
        try:
            image = decode(item.read())
        except (FileSkipped, ImageError) as err:
            self.summary.skipped[err.reason] += 1
            return
        image = crop_to_16_9(crop_margins(image, self.margins))
        raster = raster_of(image)
        thumb = self._next_thumb()
        (self.version / THUMBS / thumb).write_bytes(thumbnail_jpeg(image))
        previous = self._existing.get(item.name)
        self._new[item.name] = Picture(
            item.name,
            raster.grid,
            raster.black,
            thumb,
            previous.enabled if previous else True,
        )
        if replaces:
            self.summary.replaced += 1
        else:
            self.summary.added += 1

    def keep_selection(self, current: list[Picture]) -> None:
        """Apply the selection of the pictures as it is now."""
        for picture in current:
            for target in (self._existing, self._new):
                if picture.name in target:
                    target[picture.name] = replace(
                        target[picture.name], enabled=picture.enabled
                    )

    def finish(self) -> None:
        """Take over the old pictures and write the index."""
        pictures = dict(self._new)
        for name, picture in self._existing.items():
            if name in pictures or self._previous is None:
                continue
            thumb = self._next_thumb()
            shutil.copyfile(
                self._previous / THUMBS / picture.thumb,
                self.version / THUMBS / thumb,
            )
            pictures[name] = replace(picture, thumb=thumb)
        write_index(
            self.version,
            [pictures[name] for name in sorted(pictures, key=natural_key)],
        )
