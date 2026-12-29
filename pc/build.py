"""Build the Windows program: dist/BildfarbenPC.exe and its checksum.

Run with Python 3.14 on Windows after installing requirements.txt.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import PyInstaller.__main__
from PIL import Image

HERE = Path(__file__).parent
INTEGRATION = HERE.parent / "custom_components/image_colors"
BUILD = HERE / "build"
DIST = HERE / "dist"
NAME = "BildfarbenPC"


def main() -> None:
    shared = BUILD / "shared/image_colors_shared"
    shared.mkdir(parents=True, exist_ok=True)
    # The very files of the integration: the same computation on both sides.
    for name in ("raster.py", "protocol.py"):
        shutil.copyfile(INTEGRATION / name, shared / name)
    manifest = json.loads((INTEGRATION / "manifest.json").read_text("utf-8"))
    (shared / "__init__.py").write_text("", encoding="utf-8")
    (shared / "version.py").write_text(
        f'VERSION = "{manifest["version"]}"\n', encoding="utf-8"
    )
    icon = BUILD / f"{NAME}.ico"
    with Image.open(INTEGRATION / "brand/icon@2x.png") as picture:
        picture.save(icon, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (256, 256)])

    PyInstaller.__main__.run(
        [
            str(HERE / "entry.py"),
            "--onefile",
            "--noconsole",
            "--clean",
            "--noconfirm",
            f"--name={NAME}",
            f"--icon={icon}",
            f"--add-data={icon};.",
            f"--paths={HERE}",
            f"--paths={BUILD / 'shared'}",
            "--hidden-import=image_colors_shared.raster",
            "--hidden-import=image_colors_shared.protocol",
            "--hidden-import=image_colors_shared.version",
            f"--distpath={DIST}",
            f"--workpath={BUILD / 'work'}",
            f"--specpath={BUILD}",
        ]
    )
    program = DIST / f"{NAME}.exe"
    checksum = hashlib.sha256(program.read_bytes()).hexdigest()
    (DIST / f"{NAME}.exe.sha256").write_text(
        f"{checksum}  {program.name}\n", encoding="ascii", newline="\n"
    )
    print(f"{program.name}: {program.stat().st_size:,} bytes, sha256 {checksum}")


if __name__ == "__main__":
    main()
