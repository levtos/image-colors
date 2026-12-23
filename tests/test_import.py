import asyncio
import threading
import zipfile

import pytest
from homeassistant.components import persistent_notification

from custom_components.image_colors import folder, importer

from .conftest import settle, switch
from .folders import (
    SWITCH,
    THREE,
    add_zip,
    colour,
    folder_entry,
    names,
    notification,
    queue_import,
    reason,
    reload,
    setup_folder,
    versions,
)
from .helpers import BLUE, GREEN, RED, encode, picture, solid

pytestmark = pytest.mark.usefixtures("config_dir")


async def test_import_keeps_numeric_order_and_no_originals(hass):
    entry = await setup_folder(hass, THREE)
    assert names(entry) == ["1.png", "2.png", "10.png"]
    assert "Imported: 3, replaced: 0, skipped: 0" in notification(hass, entry)
    stored = sorted(p.name for p in versions(hass)[0].rglob("*") if p.is_file())
    assert stored == ["00001.jpg", "00002.jpg", "00003.jpg", "index.json"]
    assert not folder.staging_dir(hass, "f1").exists()


async def test_damaged_pictures_are_skipped_and_the_rest_counts(hass):
    members = {
        "1.png": picture(RED),
        "2.jpg": b"not a picture",
        "3.webp": picture(BLUE, fmt="WEBP"),
        "notes.txt": b"hello",
        "__MACOSX/._1.png": b"junk",
        "Thumbs.db": b"junk",
    }
    entry = await setup_folder(hass, members)
    assert names(entry) == ["1.png", "3.webp"]
    message = notification(hass, entry)
    assert "skipped: 2" in message
    assert "1 × damaged" in message and "not a JPEG, PNG or WebP" in message


async def test_archives_cannot_write_outside(hass, config_dir):
    entry = await setup_folder(hass, THREE)
    before = {p for p in config_dir.parent.rglob("*") if "versions" not in str(p)}
    path = folder.staging_dir(hass, "f1") / "evil.zip"
    path.parent.mkdir(parents=True)
    link = zipfile.ZipInfo("link.png")
    link.external_attr = 0o120777 << 16
    with zipfile.ZipFile(path, "w") as archive:
        for name in (
            "../escaped.png",
            "/absolute.png",
            "C:/drive.png",
            "a/../../x.png",
        ):
            archive.writestr(name, picture())
        archive.writestr(link, "/etc/passwd")
        archive.writestr("ok.png", picture())
    entry.runtime_data.async_start_import(folder.ImportRequest(path, is_zip=True))
    await settle(hass)
    assert names(entry) == ["1.png", "2.png", "10.png", "ok.png"]
    message = notification(hass, entry)
    assert "skipped: 5" in message and "unsafe path" in message and "link" in message
    after = {p for p in config_dir.parent.rglob("*") if p.is_file()}
    assert not any("escaped" in p.name or "absolute" in p.name for p in after - before)


@pytest.mark.parametrize(
    ("limit", "members", "text"),
    [
        ("MAX_UNPACKED_BYTES", {"a.png": picture()}, "More than 2 GB"),
        (None, {"a.txt": b"x"}, "No usable picture"),
        (None, {"a.png": b"broken"}, "No usable picture"),
    ],
)
async def test_a_refused_import_keeps_the_old_pictures(
    hass, monkeypatch, limit, members, text
):
    entry = await setup_folder(hass, THREE)
    old = versions(hass)
    if limit:
        monkeypatch.setattr(importer, limit, 10)
    await add_zip(hass, entry, members)
    assert text in notification(hass, entry)
    assert "previous pictures stay" in notification(hass, entry)
    assert versions(hass) == old
    assert names(entry) == ["1.png", "2.png", "10.png"]


async def test_not_a_zip(hass):
    entry = await setup_folder(hass, THREE)
    path = folder.staging_dir(hass, "f1") / "bad.zip"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"nonsense")
    entry.runtime_data.async_start_import(folder.ImportRequest(path, is_zip=True))
    await settle(hass)
    assert "not a ZIP file" in notification(hass, entry)
    assert len(names(entry)) == 3


async def test_an_unexpected_error_keeps_the_old_pictures(hass, monkeypatch):
    entry = await setup_folder(hass, THREE)
    old = versions(hass)

    def boom(self, item):
        raise RuntimeError("disk")

    monkeypatch.setattr(importer.VersionBuilder, "add", boom)
    await add_zip(hass, entry, {"4.png": picture()})
    assert "Unexpected error" in notification(hass, entry)
    assert versions(hass) == old


async def test_more_pictures_are_added_and_same_names_replaced(hass):
    entry = await setup_folder(hass, THREE)
    await add_zip(hass, entry, {"2.png": picture(RED), "3.png": picture(GREEN)})
    assert names(entry) == ["1.png", "2.png", "3.png", "10.png"]
    assert "Imported: 1, replaced: 1" in notification(hass, entry)
    assert len(versions(hass)) == 1
    assert entry.runtime_data.pictures[1].grid[:3] == bytes(RED)


async def test_the_number_of_pictures_is_limited(hass, monkeypatch):
    monkeypatch.setattr(importer, "MAX_PICTURES", 2)
    entry = await setup_folder(hass, THREE)
    assert names(entry) == ["1.png", "2.png"]
    assert "more than 2000 pictures" in notification(hass, entry)
    await add_zip(hass, entry, {"0.png": picture(), "1.png": picture(BLUE)})
    assert names(entry) == ["1.png", "2.png"]


async def test_margins_are_applied_while_importing(hass):
    image = solid(BLUE, (320, 180))
    image.paste(solid(RED, (320, 36)), (0, 0))
    entry = await setup_folder(hass, {"1.png": encode(image)}, margin_top=20)
    assert entry.runtime_data.pictures[0].grid == bytes(BLUE) * 576


async def test_directory_import(hass):
    source = folder.import_dir(hass) / "holiday"
    (source / "sub").mkdir(parents=True)
    (source / "2.png").write_bytes(picture(GREEN))
    (source / "sub" / "1.png").write_bytes(picture(RED))
    (source / ".hidden.png").write_bytes(picture())
    entry = await setup_folder(hass)
    entry.runtime_data.async_start_import(folder.ImportRequest(source, is_zip=False))
    await settle(hass)
    assert names(entry) == ["2.png", "sub/1.png"]
    assert (source / "2.png").exists()  # the import directory stays untouched


async def test_a_vanished_directory(hass):
    entry = await setup_folder(hass)
    gone = folder.import_dir(hass) / "gone"
    entry.runtime_data.async_start_import(folder.ImportRequest(gone, is_zip=False))
    await settle(hass)
    assert "no longer exists" in notification(hass, entry)


class Halt:
    """Stops the import inside a picture until the test lets it go on."""

    def __init__(self, monkeypatch, target, name):
        self.reached = threading.Event()
        self.go = threading.Event()
        real = getattr(target, name)

        def waiting(*args):
            self.reached.set()
            self.go.wait(5)
            return real(*args)

        monkeypatch.setattr(target, name, waiting)

    async def wait(self):
        assert await asyncio.to_thread(self.reached.wait, 5)


@pytest.mark.parametrize("first_import", [False, True])
async def test_a_restart_during_an_import_is_reported(hass, monkeypatch, first_import):
    entry = await setup_folder(hass, None if first_import else THREE)
    old = [] if first_import else versions(hass)
    halt = Halt(monkeypatch, importer.VersionBuilder, "add")
    path = folder.staging_dir(hass, "f1")
    path.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path / "more.zip", "w") as archive:
        archive.writestr("4.png", picture())
    entry.runtime_data.async_start_import(
        folder.ImportRequest(path / "more.zip", is_zip=True)
    )
    await halt.wait()

    unload = hass.async_create_task(hass.config_entries.async_unload(entry.entry_id))
    await asyncio.sleep(0.05)
    halt.go.set()
    assert await unload
    await settle(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    assert "was interrupted. Please start it again" in notification(hass, entry)
    assert not folder.staging_dir(hass, "f1").exists()
    if first_import:
        assert not entry.runtime_data.unreadable
        assert names(entry) == []
    else:
        assert versions(hass) == old
        assert names(entry) == ["1.png", "2.png", "10.png"]

    # Reported once, not on every later start.
    persistent_notification.async_dismiss(
        hass, folder.import_notification_id(entry.entry_id)
    )
    await reload(hass, entry)
    assert notification(hass, entry) == ""


async def test_a_restart_during_the_switch_loses_nothing(hass, monkeypatch):
    entry = await setup_folder(hass, THREE)
    halt = Halt(monkeypatch, folder.folder_store, "activate")
    path = folder.staging_dir(hass, "f1")
    path.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path / "more.zip", "w") as archive:
        archive.writestr("4.png", picture())
    entry.runtime_data.async_start_import(
        folder.ImportRequest(path / "more.zip", is_zip=True)
    )
    await halt.wait()
    unload = hass.async_create_task(hass.config_entries.async_unload(entry.entry_id))
    await asyncio.sleep(0.05)
    halt.go.set()
    assert await unload
    await settle(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert names(entry) == ["1.png", "2.png", "4.png", "10.png"]


async def test_first_import_shows_that_it_runs(hass, monkeypatch):
    halt = Halt(monkeypatch, importer.VersionBuilder, "add")
    entry = folder_entry_with_import(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await halt.wait()
    await switch(hass, True)
    assert reason(hass) == "importing"
    assert hass.states.get(SWITCH).state == "on"
    halt.go.set()
    await settle(hass)
    assert colour(hass) == RED


def folder_entry_with_import(hass):
    entry = folder_entry()
    entry.add_to_hass(hass)
    queue_import(hass, THREE)
    return entry
