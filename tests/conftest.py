"""Shared fixtures. TV, certificate and pictures are all artificial."""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import ssl
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.image_colors import const
from custom_components.image_colors.const import DOMAIN

from .helpers import RED, picture

TV_ENTITY = "media_player.test_tv"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Keep everything a test stores inside its own temporary directory."""
    hass.config.config_dir = str(tmp_path / "config")
    return tmp_path / "config"


def make_certificate(directory: Path, name: str) -> tuple[ssl.SSLContext, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_file = directory / f"{name}.crt"
    key_file = directory / f"{name}.key"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    der = certificate.public_bytes(serialization.Encoding.DER)
    return context, hashlib.sha256(der).hexdigest()


@dataclass
class FakeTV:
    """A webOS TV: a picture server with a self-signed certificate."""

    directory: Path
    picture: bytes = field(default_factory=lambda: picture(RED, fmt="JPEG"))
    status: int = 200
    delay: float = 0
    requests: int = 0
    commands: int = 0
    response: dict | None = None
    address: str | None = None
    command_delay: float = 0
    gate: asyncio.Event | None = None
    command_error: Exception | None = None
    port: int = 0
    fingerprint: str = ""
    _runner: web.AppRunner | None = None
    _certificates: int = 0

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/resources/{key}/capture.jpg", self._serve)
        self._runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self._runner.setup()
        self._certificates += 1
        context, self.fingerprint = make_certificate(
            self.directory, f"tv{self._certificates}"
        )
        site = web.TCPSite(self._runner, "127.0.0.1", self.port, ssl_context=context)
        await site.start()
        self.port = self._runner.addresses[0][1]

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    async def new_certificate(self) -> None:
        await self.stop()
        await self.start()

    async def _serve(self, request: web.Request) -> web.Response:
        self.requests += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if 300 <= self.status < 400:
            return web.Response(status=self.status, headers={"Location": "/elsewhere"})
        return web.Response(
            status=self.status, body=self.picture, content_type="image/jpeg"
        )

    async def command(self, call: ServiceCall) -> dict:
        assert call.data["command"] == "tv/executeOneShot"
        self.commands += 1
        if self.command_delay:
            await asyncio.sleep(self.command_delay)
        if self.gate:
            await self.gate.wait()
        if self.command_error:
            raise self.command_error
        if self.response is not None:
            return {TV_ENTITY: self.response}
        address = self.address or (
            f"https://127.0.0.1:{self.port}/resources/0a1b2c/capture.jpg"
        )
        return {TV_ENTITY: {"returnValue": True, "imageUri": address}}


@pytest.fixture
async def fake_tv(socket_enabled, tmp_path, monkeypatch):
    tv = FakeTV(tmp_path)
    await tv.start()
    monkeypatch.setattr(const, "CAPTURE_PORT", tv.port)
    yield tv
    await tv.stop()


@pytest.fixture
async def tv_entity(hass: HomeAssistant, fake_tv: FakeTV) -> er.RegistryEntry:
    """A webostv entry with its media player and command action."""
    webostv = MockConfigEntry(domain="webostv", data={"host": "127.0.0.1"})
    webostv.add_to_hass(hass)
    entity = er.async_get(hass).async_get_or_create(
        "media_player",
        "webostv",
        "test-tv",
        config_entry=webostv,
        suggested_object_id="test_tv",
    )
    assert entity.entity_id == TV_ENTITY
    hass.states.async_set(TV_ENTITY, "on", {"assumed_state": True})
    hass.services.async_register(
        "webostv",
        "command",
        fake_tv.command,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return entity


@pytest.fixture
async def tv_entry(
    hass: HomeAssistant, fake_tv: FakeTV, tv_entity: er.RegistryEntry
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            const.CONF_SOURCE_TYPE: const.SOURCE_TV,
            const.CONF_TV_ENTITY: tv_entity.id,
            const.CONF_FINGERPRINT: fake_tv.fingerprint,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def advance(hass: HomeAssistant, seconds: float) -> None:
    """Fire the timers that are due in `seconds`."""
    async_fire_time_changed(
        hass, dt_util.utcnow() + datetime.timedelta(seconds=seconds)
    )
    await settle(hass)


async def switch(hass: HomeAssistant, on: bool, entity_id="switch.test_active") -> None:
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": entity_id},
        blocking=True,
    )
