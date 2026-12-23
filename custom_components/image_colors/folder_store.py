"""Storage of picture folders: grids and small previews, never the originals.

Layout below `<config>/image_colors/folders/<folder id>/`:

    current.json          names the valid version
    <version>/index.json  one record per picture
    <version>/thumbs/     small previews

A new version is written completely next to the old one and becomes valid by
replacing `current.json` in one step. All functions block.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from .raster import GRID_BYTES

POINTER = "current.json"
INDEX = "index.json"
THUMBS = "thumbs"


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


def current_version(folder: Path) -> Path | None:
    """Return the directory of the valid version, if there is one."""
    try:
        name = json.loads((folder / POINTER).read_text(encoding="utf-8"))["version"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return folder / str(name)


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


def load(folder: Path) -> list[Picture]:
    """Return the pictures of the valid version; empty if there is none."""
    version = current_version(folder)
    if version is None:
        return []
    try:
        return read_index(version)
    except OSError, ValueError, KeyError, TypeError:
        return []


def thumbnail(folder: Path, picture: Picture) -> bytes | None:
    version = current_version(folder)
    if version is None:
        return None
    try:
        return (version / THUMBS / picture.thumb).read_bytes()
    except OSError:
        return None


def activate(folder: Path, version: Path) -> None:
    """Check a new version completely, then switch to it in one step."""
    pictures = read_index(version)
    if not pictures:
        raise ValueError("version without pictures")
    if any(not (version / THUMBS / picture.thumb).is_file() for picture in pictures):
        raise ValueError("version with missing previews")
    _write_json(folder / POINTER, {"version": version.name})
    for other in folder.iterdir():
        if other.is_dir() and other != version:
            shutil.rmtree(other, ignore_errors=True)


def remove(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
