"""Storage of picture folders: grids and small previews, never the originals.

Layout below `<config>/image_colors/folders/<folder id>/`:

    current.json          names the valid version
    <version>/index.json  one record per picture
    <version>/thumbs/     small previews

A new version is written completely next to the old one and becomes valid by
replacing `current.json` in one step. The originals are not stored, so nothing
is ever deleted unless the valid version has just been read successfully.
All functions block.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .raster import GRID_BYTES

POINTER = "current.json"
INDEX = "index.json"
THUMBS = "thumbs"


class Unreadable(Exception):
    """There are stored pictures, but they cannot be read."""


@dataclass(frozen=True)
class Picture:
    """What is kept of one picture."""

    name: str
    grid: bytes
    black: bool
    thumb: str
    enabled: bool = True


def _write_json(path: Path, content: object) -> None:
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(content, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def _pointed_version(folder: Path) -> Path | None:
    """Return what `current.json` names; None if that cannot be told."""
    try:
        name = json.loads((folder / POINTER).read_text(encoding="utf-8"))["version"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    if not isinstance(name, str) or Path(name).name != name:
        return None
    return folder / name


def read_index(version: Path) -> list[Picture]:
    content = json.loads((version / INDEX).read_text(encoding="utf-8"))
    pictures = [
        Picture(
            name=item["name"],
            grid=base64.b64decode(item["grid"]),
            black=item["black"],
            thumb=item["thumb"],
            enabled=item["enabled"],
        )
        for item in content["pictures"]
    ]
    if any(len(picture.grid) != GRID_BYTES for picture in pictures):
        raise ValueError("damaged index")
    return pictures


def write_index(version: Path, pictures: list[Picture]) -> None:
    version.mkdir(parents=True, exist_ok=True)
    _write_json(
        version / INDEX,
        {
            "pictures": [
                {
                    "name": picture.name,
                    "grid": base64.b64encode(picture.grid).decode("ascii"),
                    "black": picture.black,
                    "thumb": picture.thumb,
                    "enabled": picture.enabled,
                }
                for picture in pictures
            ]
        },
    )


def _pictures_of(version: Path) -> list[Picture] | None:
    """Return the pictures of a version; None if it is not a valid one."""
    try:
        return read_index(version) or None
    except OSError, ValueError, KeyError, TypeError:
        return None


def resolve(folder: Path) -> tuple[Path, list[Picture]] | None:
    """Find the valid version and its pictures.

    None means there are no pictures yet. `Unreadable` means there are some,
    but it cannot be told which are valid. If `current.json` is damaged or
    names nothing, a single valid version is used.
    """
    pointed = _pointed_version(folder)
    if pointed and (pictures := _pictures_of(pointed)):
        return pointed, pictures
    try:
        versions = [child for child in folder.iterdir() if child.is_dir()]
    except FileNotFoundError:
        return None
    except OSError as err:
        raise Unreadable from err
    if pointed is None or not pointed.exists():
        valid = [(v, found) for v in versions if (found := _pictures_of(v))]
        if len(valid) == 1:
            return valid[0]
    # A first import that was interrupted leaves a directory without index.
    if not (folder / POINTER).exists() and not any(
        (version / INDEX).exists() for version in versions
    ):
        return None
    raise Unreadable


def load(folder: Path) -> list[Picture]:
    """Return the pictures of the valid version; empty if there are none yet."""
    found = resolve(folder)
    return found[1] if found else []


def thumbnails(folder: Path, pictures: list[Picture]) -> list[bytes | None]:
    """Return the small previews of some pictures."""
    try:
        found = resolve(folder)
    except Unreadable:
        found = None
    result: list[bytes | None] = []
    for picture in pictures:
        data = None
        if found:
            with suppress(OSError):
                data = (found[0] / THUMBS / picture.thumb).read_bytes()
        result.append(data)
    return result


def _remove_others(folder: Path, keep: Path) -> None:
    # Failing to tidy up must never fail the switch that already happened.
    with suppress(OSError):
        for child in folder.iterdir():
            if child.is_dir() and child != keep:
                shutil.rmtree(child, ignore_errors=True)


def tidy(folder: Path) -> None:
    """Remove leftovers, but only next to a valid current version."""
    pointed = _pointed_version(folder)
    if pointed and _pictures_of(pointed):
        _remove_others(folder, pointed)


def activate(folder: Path, version: Path) -> None:
    """Check a new version completely, then switch to it in one step."""
    pictures = read_index(version)
    if not pictures:
        raise ValueError("version without pictures")
    if any(not (version / THUMBS / picture.thumb).is_file() for picture in pictures):
        raise ValueError("version with missing previews")
    _write_json(folder / POINTER, {"version": version.name})
    _remove_others(folder, version)


def remove(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
