"""Damaged storage must never lead to deleted pictures."""

import shutil

import pytest

from custom_components.image_colors import folder, folder_store

from .conftest import switch
from .folders import (
    THREE,
    add_zip,
    colour,
    names,
    notification,
    reason,
    reload,
    setup_folder,
    versions,
)
from .helpers import RED, picture

pytestmark = pytest.mark.usefixtures("config_dir")


def pointer(hass):
    return folder.folder_dir(hass, "f1") / folder_store.POINTER


def tree(hass):
    root = folder.folder_dir(hass, "f1")
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.parent != root)


@pytest.mark.parametrize(
    "damage",
    [None, "", "not json", "{}", '{"version": 5}', '{"version": "v-missing"}'],
)
async def test_damaged_or_missing_pointer_uses_the_only_version(hass, damage):
    entry = await setup_folder(hass, THREE)
    old = tree(hass)
    if damage is None:
        pointer(hass).unlink()
    else:
        pointer(hass).write_text(damage, encoding="utf-8")
    await reload(hass, entry)
    assert names(entry) == ["1.png", "2.png", "10.png"]
    assert tree(hass) == old
    await switch(hass, True)
    assert colour(hass) == RED
    # The next import repairs the pointer and keeps the old pictures.
    await add_zip(hass, entry, {"3.png": picture()})
    assert names(entry) == ["1.png", "2.png", "3.png", "10.png"]
    assert folder_store.resolve(folder.folder_dir(hass, "f1"))[0].is_dir()


@pytest.mark.parametrize("pointer_damaged", [False, True])
async def test_unreadable_index_deletes_nothing(hass, pointer_damaged):
    entry = await setup_folder(hass, THREE)
    (versions(hass)[0] / folder_store.INDEX).write_text("{", encoding="utf-8")
    if pointer_damaged:
        pointer(hass).write_text("{", encoding="utf-8")
    old = tree(hass)

    await reload(hass, entry)
    await switch(hass, True)
    assert hass.states.get("sensor.test_colour_grid").state == "error"
    assert reason(hass) == "unreadable"
    assert tree(hass) == old

    # An import is refused instead of starting over.
    await add_zip(hass, entry, {"3.png": picture()})
    assert "cannot be read. Nothing was deleted" in notification(hass, entry)
    assert tree(hass) == old

    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {"next_step_id": "choose_pictures"}
    )
    assert result["reason"] == "unreadable"


async def test_two_versions_and_no_pointer_keeps_both(hass):
    entry = await setup_folder(hass, THREE)
    version = versions(hass)[0]
    shutil.copytree(version, version.with_name("v-copy"))
    pointer(hass).unlink()
    old = tree(hass)
    await reload(hass, entry)
    await switch(hass, True)
    assert reason(hass) == "unreadable"
    assert tree(hass) == old


async def test_leftovers_are_tidied_only_next_to_a_valid_version(hass):
    entry = await setup_folder(hass, THREE)
    leftover = folder.folder_dir(hass, "f1") / "v-leftover"
    leftover.mkdir()
    await reload(hass, entry)
    assert not leftover.exists()
    assert len(versions(hass)) == 1


async def test_a_failing_clean_up_does_not_undo_the_switch(hass, monkeypatch):
    entry = await setup_folder(hass, THREE)
    # Deleting fails silently, as with ignore_errors on a busy file.
    with monkeypatch.context() as patch:
        patch.setattr(folder_store.shutil, "rmtree", lambda *args, **kwargs: None)
        await add_zip(hass, entry, {"3.png": picture()})
    assert names(entry) == ["1.png", "2.png", "3.png", "10.png"]
    assert len(versions(hass)) == 2
    await reload(hass, entry)
    assert len(versions(hass)) == 1
    assert names(entry) == ["1.png", "2.png", "3.png", "10.png"]


async def test_removing_the_source_removes_its_data(hass, hass_storage):
    entry = await setup_folder(hass, THREE)
    await switch(hass, True)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not folder.folder_dir(hass, "f1").exists()
    assert f"image_colors.{entry.entry_id}" not in hass_storage
    assert notification(hass, entry) == ""
