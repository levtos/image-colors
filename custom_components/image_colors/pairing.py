"""Pairing codes and keys of PC sources. Only hashes are stored."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import CONF_KEY_HASH, CONF_PAIRING_EXPIRES, CONF_PAIRING_HASH, DOMAIN
from .protocol import CODE_ALPHABET, CODE_LENGTH, normalize_code

CODE_VALID_SECONDS = 3600


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def pairing_data(code: str) -> dict[str, Any]:
    """Entry data that waits for this code. Any earlier key stops working."""
    return {
        CONF_KEY_HASH: None,
        CONF_PAIRING_HASH: digest(code),
        CONF_PAIRING_EXPIRES: time.time() + CODE_VALID_SECONDS,
    }


@callback
def async_entry_for_key(hass: HomeAssistant, key: str) -> ConfigEntry | None:
    wanted = digest(key)
    for entry in hass.config_entries.async_entries(DOMAIN):
        stored = entry.data.get(CONF_KEY_HASH)
        if stored and hmac.compare_digest(stored, wanted):
            return entry
    return None


@callback
def async_redeem(hass: HomeAssistant, code: str) -> str | None:
    """Exchange a pairing code for a new key. A code works once."""
    wanted = digest(normalize_code(code))
    for entry in hass.config_entries.async_entries(DOMAIN):
        stored = entry.data.get(CONF_PAIRING_HASH)
        if not stored or not hmac.compare_digest(stored, wanted):
            continue
        if time.time() > entry.data.get(CONF_PAIRING_EXPIRES, 0):
            return None
        key = secrets.token_urlsafe(32)
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_KEY_HASH: digest(key),
                CONF_PAIRING_HASH: None,
                CONF_PAIRING_EXPIRES: None,
            },
        )
        return key
    return None
