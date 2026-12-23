"""Secure retrieval of a single capture from a webOS TV.

The TV uses a self-signed certificate. Its fingerprint is remembered when the
source is set up and checked on every request. Nothing here logs addresses.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import ssl
from urllib.parse import urlsplit

import aiohttp
from yarl import URL

from . import const

_CAPTURE_PATH = re.compile(r"/resources/[0-9a-fA-F]+/capture\.jpg")
_JPEG_MAGIC = b"\xff\xd8\xff"


class CaptureError(Exception):
    """A capture failed. `reason` is a short, stable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class CertificateChanged(CaptureError):
    """The TV presented another certificate than the remembered one."""

    def __init__(self, fingerprint: bytes) -> None:
        super().__init__("certificate_changed")
        self.fingerprint = fingerprint


async def _same_host(named: str, host: str) -> bool:
    if named == host.lower():
        return True
    # The TV answers with its IP address even if it was set up by name.
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, None)
    except OSError:
        return False
    return named in {info[4][0] for info in found}


async def async_capture_url(address: str, host: str) -> URL:
    """Check the address the TV named and build the request URL.

    The request always goes to the configured host, never to whatever a parser
    might read out of the named address.
    """
    try:
        parts = urlsplit(address)
        named = parts.hostname
        port = parts.port
    except ValueError as err:
        raise CaptureError("bad_address") from err
    if (
        parts.scheme != "https"
        or not named
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
        or port != const.CAPTURE_PORT
        or not _CAPTURE_PATH.fullmatch(parts.path)
        or not await _same_host(named, host)
    ):
        raise CaptureError("bad_address")
    return URL.build(
        scheme="https",
        host=host,
        port=const.CAPTURE_PORT,
        path=parts.path,
        query_string=parts.query,
    )


async def async_fetch(
    session: aiohttp.ClientSession, url: URL, fingerprint: bytes
) -> bytes:
    """Download a capture: pinned certificate, no redirects, limited size."""
    try:
        async with session.get(
            url, ssl=aiohttp.Fingerprint(fingerprint), allow_redirects=False
        ) as response:
            if 300 <= response.status < 400:
                raise CaptureError("redirect")
            if response.status != 200:
                raise CaptureError("fetch_failed")
            if (response.content_length or 0) > const.CAPTURE_MAX_BYTES:
                raise CaptureError("too_large")
            data = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                data.extend(chunk)
                if len(data) > const.CAPTURE_MAX_BYTES:
                    raise CaptureError("too_large")
    except aiohttp.ServerFingerprintMismatch as err:
        raise CertificateChanged(err.got) from err
    except aiohttp.ClientError as err:
        raise CaptureError("fetch_failed") from err
    if not data.startswith(_JPEG_MAGIC):
        raise CaptureError("not_jpeg")
    return bytes(data)


async def async_read_fingerprint(host: str, context: ssl.SSLContext) -> bytes:
    """Return the SHA-256 fingerprint of the certificate the TV presents now.

    Only used when the person sets up the source or confirms a new certificate.
    """
    try:
        async with asyncio.timeout(const.CAPTURE_TIMEOUT):
            _, writer = await asyncio.open_connection(
                host, const.CAPTURE_PORT, ssl=context
            )
            try:
                certificate = writer.get_extra_info("ssl_object").getpeercert(True)
            finally:
                writer.close()
    except (OSError, TimeoutError) as err:
        raise CaptureError("fetch_failed") from err
    if not certificate:
        raise CaptureError("fetch_failed")
    return hashlib.sha256(certificate).digest()
