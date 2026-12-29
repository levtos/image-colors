"""Pairing and the connection to Home Assistant, with growing pauses."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Executor
from enum import StrEnum
from urllib.parse import urlsplit

import aiohttp

from .session import Screen, Session
from .shared import protocol

_LOGGER = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 15
TIMEOUT_SECONDS = 15
FIRST_PAUSE = 1.0
LONGEST_PAUSE = 60.0
# A key that is not accepted is only tried again now and then.
REFUSED_PAUSE = 300.0
# A connection that lasted this long starts the pauses from the beginning.
STABLE_SECONDS = 30.0


class Status(StrEnum):
    UNPAIRED = "unpaired"
    CONNECTING = "connecting"
    WAITING = "waiting"
    ACTIVE = "active"
    UNREACHABLE = "unreachable"
    REFUSED = "refused"
    REPLACED = "replaced"


class PairingFailed(Exception):
    """`reason`: invalid_address, invalid_code, wait, no_integration, unreachable."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def base_url(text: str) -> str:
    """Complete what was typed: "host" means http://host:8123."""
    text = text.strip().rstrip("/")
    if "://" not in text:
        text = f"http://{text}"
        try:
            if urlsplit(text).port is None:
                text = f"{text}:8123"
        except ValueError:
            raise PairingFailed("invalid_address") from None
    try:
        parts = urlsplit(text)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        valid = False
    if not valid or parts.username or parts.password or parts.query or parts.fragment:
        raise PairingFailed("invalid_address")
    return text


def _session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=None, sock_connect=TIMEOUT_SECONDS)
    )


async def pair(url: str, code: str) -> str:
    """Exchange the code shown by Home Assistant for a key."""
    address = base_url(url) + protocol.PAIR_PATH
    try:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            _session() as session,
            session.post(
                address, json={"code": code}, allow_redirects=False
            ) as response,
        ):
            if response.status == 403:
                raise PairingFailed("invalid_code")
            if response.status == 429:
                raise PairingFailed("wait")
            if response.status == 404:
                raise PairingFailed("no_integration")
            if response.status != 200:
                raise PairingFailed("unreachable")
            key = (await response.json()).get("key")
    except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError) as err:
        raise PairingFailed("unreachable") from err
    if not isinstance(key, str) or not key:
        raise PairingFailed("unreachable")
    return key


class Pauses:
    """1, 2, 4 ... seconds, at most a minute."""

    def __init__(self) -> None:
        self._next = FIRST_PAUSE

    def reset(self) -> None:
        self._next = FIRST_PAUSE

    def take(self) -> float:
        current = self._next
        self._next = min(current * 2, LONGEST_PAUSE)
        return current


async def serve(
    url: str,
    key: str,
    screen: Screen,
    problem: Callable[[], str | None],
    executor: Executor | None,
    on_status: Callable[[Status], None] = lambda status: None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Stay connected until cancelled."""
    address = base_url(url) + protocol.LINK_PATH
    pauses = Pauses()

    def active(value: bool) -> None:
        on_status(Status.ACTIVE if value else Status.WAITING)

    async with _session() as session:
        while True:
            on_status(Status.CONNECTING)
            started = time.monotonic()
            status, pause = Status.UNREACHABLE, None
            try:
                async with session.ws_connect(
                    address,
                    headers={protocol.KEY_HEADER: key},
                    heartbeat=HEARTBEAT_SECONDS,
                    max_msg_size=4096,
                ) as socket:
                    on_status(Status.WAITING)
                    await Session(socket, screen, problem, executor, active).run()
                    if socket.close_code == protocol.CLOSE_REVOKED:
                        status, pause = Status.REFUSED, REFUSED_PAUSE
                    elif socket.close_code == protocol.CLOSE_REPLACED:
                        status, pause = Status.REPLACED, REFUSED_PAUSE
            except aiohttp.WSServerHandshakeError as err:
                if err.status == 401:
                    status, pause = Status.REFUSED, REFUSED_PAUSE
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.debug("Connection lost: %s", type(err).__name__)
            on_status(status)
            if time.monotonic() - started >= STABLE_SECONDS:
                pauses.reset()
            await sleep(pause if pause is not None else pauses.take())
