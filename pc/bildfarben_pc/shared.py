"""The two modules the program has in common with the integration.

`raster.py` computes the colour grid and `protocol.py` names the messages; both
are the very files of the integration. The build copies them into the package
`image_colors_shared`; from a checkout they are read in place, without running
the integration's own `__init__`.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

_PACKAGE = "image_colors_shared"
_INTEGRATION = Path(__file__).resolve().parents[2] / "custom_components/image_colors"

try:
    __import__(_PACKAGE)
except ImportError:
    _package = types.ModuleType(_PACKAGE)
    _package.__path__ = [str(_INTEGRATION)]
    sys.modules[_PACKAGE] = _package

from image_colors_shared import protocol, raster  # noqa: E402

try:
    from image_colors_shared.version import VERSION
except ImportError:
    VERSION = json.loads((_INTEGRATION / "manifest.json").read_text("utf-8"))["version"]

__all__ = ["VERSION", "protocol", "raster"]
