"""The two HTTP endpoints of the Windows program.

They do not take a Home Assistant token: a pairing code or the key of one PC
source is all they accept, and all they can do is deliver colours to it.
Nothing here logs addresses, codes or keys.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from http import HTTPStatus
from typing import Any

from aiohttp import WSCloseCode, WSMsgType, web
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback

from .const import CONF_KEY_HASH, DOMAIN
from .pairing import async_entry_for_key, async_redeem
from .pc import PCSource
from .protocol import KEY_HEADER, LINK_PATH, PAIR_PATH

HEARTBEAT_SECONDS = 15
CLOSE_SECONDS = 5
# A grid is about 2,400 characters.
MAX_MESSAGE_BYTES = 8192
MAX_PAIR_BYTES = 1024
# Wrong pairing codes allowed within a minute before everybody has to wait.
FAILURES_PER_MINUTE = 10


class Connection:
    """One websocket, written to by a single task so messages stay in order."""

    def __init__(self, socket: web.WebSocketResponse, key_hash: str) -> None:
        self.socket = socket
        self.key_hash = key_hash
        self._queue: asyncio.Queue[dict[str, Any] | int] = asyncio.Queue()
        self.closing = False

    def send(self, message: dict[str, Any]) -> None:
        self._queue.put_nowait(message)

    def close(self, code: int) -> None:
        self.closing = True
        self._queue.put_nowait(code)

    async def async_write(self) -> None:
        try:
            while True:
                item = await self._queue.get()
                if isinstance(item, int):
                    await self.socket.close(code=item)
                    return
                await self.socket.send_json(item)
        except ConnectionError:
            await self.socket.close()


class PairView(HomeAssistantView):
    url = PAIR_PATH
    name = f"api:{DOMAIN}:pair"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._failures: deque[float] = deque(maxlen=FAILURES_PER_MINUTE)

    async def post(self, request: web.Request) -> web.Response:
        now = time.monotonic()
        if len(self._failures) == FAILURES_PER_MINUTE and now - self._failures[0] < 60:
            return self.json_message("wait", HTTPStatus.TOO_MANY_REQUESTS)
        body: Any = None
        if request.content_length and request.content_length <= MAX_PAIR_BYTES:
            try:
                body = await request.json()
            except ValueError:
                body = None
        code = body.get("code") if isinstance(body, dict) else None
        key = async_redeem(self.hass, code) if isinstance(code, str) else None
        if key is None:
            self._failures.append(now)
            return self.json_message("invalid_code", HTTPStatus.FORBIDDEN)
        return self.json({"key": key})


class LinkView(HomeAssistantView):
    url = LINK_PATH
    name = f"api:{DOMAIN}:pc"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.sockets: set[web.WebSocketResponse] = set()

    async def get(self, request: web.Request) -> web.StreamResponse:
        entry = async_entry_for_key(self.hass, request.headers.get(KEY_HEADER, ""))
        if entry is None:
            return web.Response(status=HTTPStatus.UNAUTHORIZED)
        if entry.state is not ConfigEntryState.LOADED:
            return web.Response(status=HTTPStatus.SERVICE_UNAVAILABLE)
        source = entry.runtime_data
        if not isinstance(source, PCSource):
            return web.Response(status=HTTPStatus.UNAUTHORIZED)

        socket = web.WebSocketResponse(
            heartbeat=HEARTBEAT_SECONDS, max_msg_size=MAX_MESSAGE_BYTES
        )
        await socket.prepare(request)
        connection = Connection(socket, entry.data[CONF_KEY_HASH])
        writer = self.hass.async_create_background_task(
            connection.async_write(), f"{DOMAIN}_pc_writer"
        )
        self.sockets.add(socket)
        source.async_attach(connection)
        try:
            async for message in socket:
                if message.type is not WSMsgType.TEXT:
                    break
                try:
                    data = json.loads(message.data)
                except ValueError:
                    break
                if isinstance(data, dict):
                    source.async_message(connection, data)
        finally:
            source.async_detach(connection)
            self.sockets.discard(socket)
            # A close that is on its way still has to reach the program.
            if connection.closing:
                await asyncio.wait({writer}, timeout=CLOSE_SECONDS)
            writer.cancel()
            if not socket.closed:
                await socket.close()
        return socket


@callback
def async_setup_views(hass: HomeAssistant) -> None:
    link = LinkView(hass)
    hass.http.register_view(PairView(hass))
    hass.http.register_view(link)

    async def close_all(event: Event) -> None:
        for socket in list(link.sockets):
            await socket.close(code=WSCloseCode.GOING_AWAY)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, close_all)
