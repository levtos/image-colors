"""What Home Assistant and the Windows program say to each other.

Used by both sides, so this module has no Home Assistant import.

The program connects to Home Assistant, never the other way round. All messages
are JSON objects with a "type".

Home Assistant sends:

* ``config``: ``id``, ``active``, ``interval`` (seconds), ``margins`` (top, right,
  bottom, left as shares). Capturing is only allowed while ``active`` is true.
* ``preview``: ``id``. Send one grid of the whole screen.

The program sends:

* ``grid``: ``config`` (the id of the settings used), ``grid``, ``black``.
* ``status``: ``reason`` why there are no colours.
* ``preview``: ``id`` and either ``grid`` and ``black``, or ``reason``.

A grid is the base64 of the colour grid bytes (see raster.py).
"""

from __future__ import annotations

PAIR_PATH = "/api/image_colors/pair"
LINK_PATH = "/api/image_colors/pc"
KEY_HEADER = "X-Image-Colors-Key"

# Websocket close codes.
CLOSE_REVOKED = 4001
CLOSE_REPLACED = 4002

# Why the PC has no picture.
PC_REASONS = frozenset(
    {"locked", "suspended", "display_off", "display_missing", "capture_failed"}
)

# Pairing codes leave out letters that look like digits.
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 16
_LOOKALIKES = str.maketrans("OIL", "011")


def normalize_code(text: str) -> str:
    """Accept a code however it was typed."""
    return "".join(text.split()).replace("-", "").upper().translate(_LOOKALIKES)


def format_code(code: str) -> str:
    return "-".join(code[start : start + 4] for start in range(0, len(code), 4))
