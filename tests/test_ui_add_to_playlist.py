# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Adding tracks to a saved playlist from a menu, on the test library, with
a stand-in for the Slint window."""

import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

import pytest

from roquette.playlists import files
from roquette.ui.add_to_playlist import RECENT, AddToPlaylist
from tests.conftest import Library
from tests.test_playlists import WRITABLE, add_config, enable
from tests.test_ui_modules import Setup, until
from tests.test_ui_modules import run as run_setup
from tests.test_ui_playlists import write


@pytest.fixture
def lists(library: Library, beets_dir: Path) -> Path:
    enable(beets_dir, "playlist")
    add_config(beets_dir, WRITABLE + "playlist:\n  playlist_dir: lists\n")
    directory = beets_dir / "lists"
    for when, name in enumerate(["Night", "Évening", "Morning"]):
        path = write(directory, f"{name}.m3u", "Xtal")
        os.utime(path, (when, when))
    return directory


type Test = Callable[[Setup, AddToPlaylist], Awaitable[None]]


def run(test: Test) -> None:
    async def main(setup: Setup) -> None:
        adder = AddToPlaylist(setup.window, lambda: setup.collection.versions)
        # Not before the library is there.
        adder.view.opened()
        adder.add_files([(b"/a", False)])
        adder.set_library(setup.service)
        await settled(adder)
        adder.view.opened()
        await settled(adder)
        await test(setup, adder)
        adder.close()

    run_setup(main)


async def settled(adder: AddToPlaylist) -> None:
    await until(lambda: not adder._tasks)


def entries(setup: Setup, path: Path) -> list[tuple[str, bool | None]]:
    """The names of the files, and whether they're pinned."""
    config = setup.service.settings.playlists
    return [
        (Path(os.fsdecode(row.path)).stem, row.pinned)
        for row in files.read(config, path).rows
    ]


def test_adding_to_one_changed_last(library: Library, lists: Path) -> None:
    items = library.items

    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        v = adder.view
        assert v.possible
        assert list(v.recent) == ["Morning", "Évening", "Night"]
        v.target = 2
        adder.add_tracks([items["Hey You"], items["Something"]], pinned=[True, False])
        await settled(adder)
        assert entries(setup, lists / "Night.m3u") == [
            ("Xtal", False),
            ("Hey You", True),
            ("Something", False),
        ]
        assert (v.notice, v.failed) == ("Added 2 tracks to “Night”", False)
        # It's the first one now, in the next menu.
        assert list(v.recent) == ["Morning", "Évening", "Night"]
        v.opened()
        assert list(v.recent) == ["Night", "Morning", "Évening"]
        # Of the live playlist: its files; one of them can't be in a list.
        v.target = 0
        adder.add_files([(b"/x.flac", False), (b"/a\nb.flac", True)])
        await settled(adder)
        assert entries(setup, lists / "Night.m3u")[3:] == [("x", False)]
        assert v.failed and "1 track left out" in v.notice
        # Nothing to add; none that's there.
        v.notice = ""
        adder.add_tracks([])
        v.target = 9
        adder.add_tracks([items["Xtal"]])
        await settled(adder)
        assert v.notice == ""
        # Deleted since the menu was opened.
        (lists / "Morning.m3u").unlink()
        v.target = 1
        adder.add_tracks([items["Xtal"]])
        await settled(adder)
        assert v.failed and "Morning.m3u can't be read" in v.notice
        v.opened()
        assert list(v.recent) == ["Night", "Évening"]

    run(test)


def test_the_playlists_change_while_a_menu_is_open(
    library: Library, lists: Path
) -> None:
    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        v = adder.view
        os.utime(lists / "Night.m3u", (9, 9))
        v.opened()
        await settled(adder)
        # It still shows these, and the first is still the first.
        assert list(v.recent) == ["Morning", "Évening", "Night"]
        v.target = 0
        adder.add_tracks([library.items["Hey You"]])
        await settled(adder)
        assert v.notice == "Added 1 track to “Morning”"
        # One saved in the Playlists module is in the next one.
        await setup.service.save_playlist("New", [(b"/a.flac", False)])
        await settled(adder)
        v.opened()
        assert next(iter(v.recent)) == "New"

    run(test)


def test_the_menu_stays_short(library: Library, lists: Path) -> None:
    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        for number in range(20):
            write(lists, f"{number}.m3u")
        adder.view.opened()
        # Only the read asked for last counts.
        adder.view.opened()
        await settled(adder)
        adder.view.opened()
        await settled(adder)
        assert len(list(adder.view.recent)) == RECENT
        before = adder.view.recent
        adder.view.opened()
        await settled(adder)
        assert adder.view.recent is before

    run(test)


def test_adding_to_a_new_one(library: Library, lists: Path) -> None:
    items = library.items

    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        v = adder.view
        v.target = v.new
        adder.add_tracks([items["Xtal"]])
        assert (v.dialog, v.what) == ("new", "1 track")
        v.edited("Morn")
        v.accept("  ")
        assert v.dialog == "new"
        v.accept("Morning")
        await settled(adder)
        assert (v.dialog, v.error) == ("new", "There is a playlist “Morning”")
        v.edited("Morning 2")
        assert v.error == ""
        v.accept("Morning 2")
        # Return twice.
        v.accept("Morning 2")
        await settled(adder)
        assert (v.dialog, v.notice) == ("", "Added 1 track to “Morning 2”")
        assert entries(setup, lists / "Morning 2.m3u") == [("Xtal", False)]
        v.opened()
        assert next(iter(v.recent)) == "Morning 2"
        # Closed: nothing to add any more.
        v.accept("Morning 3")
        v.target = v.new
        adder.add_tracks([items["Xtal"]])
        v.cancel()
        v.accept("Morning 3")
        await settled(adder)
        assert v.dialog == "" and not (lists / "Morning 3.m3u").exists()

    run(test)


def test_a_new_one_that_takes_a_while(
    library: Library, lists: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another dialog opened meanwhile stays, and can be used."""
    items = library.items

    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        v, service = adder.view, cast(Any, setup.service)
        save_playlist = service.save_playlist
        go_on = asyncio.Event()

        async def slow(*args: Any) -> Any:
            await go_on.wait()
            return await save_playlist(*args)

        for name, notice in (
            ("First", "Added 1 track to “First”"),
            ("Morning", "There is a playlist “Morning”"),
        ):
            go_on.clear()
            monkeypatch.setattr(service, "save_playlist", slow)
            v.target = v.new
            adder.add_tracks([items["Xtal"]])
            v.accept(name)
            v.cancel()
            await asyncio.sleep(0.01)
            v.target = v.other
            adder.add_tracks([items["Hey You"]])
            go_on.set()
            await settled(adder)
            assert (v.dialog, v.error, v.notice) == ("other", "", notice)
            v.cancel()

    run(test)


def test_adding_to_any_other(library: Library, lists: Path) -> None:
    items = library.items

    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        v = adder.view
        v.target = v.other
        adder.add_tracks([items["Hey You"]])
        assert v.dialog == "other"
        assert (list(v.found), v.current) == (["Évening", "Morning", "Night"], 0)
        v.navigate("up")
        assert v.current == 0
        v.navigate("down")
        v.navigate("down")
        v.navigate("down")
        assert v.current == 2
        # The one selected stays so while it's found.
        v.edited("ni")
        assert (list(v.found), v.current) == (["Évening", "Morning", "Night"], 2)
        v.edited("EVE")
        assert (list(v.found), v.current) == (["Évening"], 0)
        v.edited("x")
        assert (list(v.found), v.current) == ([], -1)
        v.accept("x")
        assert v.dialog == "other"
        # One saved meanwhile.
        write(lists, "Xmas.m3u")
        v.opened()
        await settled(adder)
        assert (list(v.found), v.current) == (["Xmas"], 0)
        v.accept("x")
        assert v.dialog == ""
        await settled(adder)
        assert entries(setup, lists / "Xmas.m3u") == [("Hey You", False)]
        # Opened again, without the filter.
        adder.add_tracks([items["Hey You"]])
        assert (len(list(v.found)), v.current) == (4, 0)

    run(test)


def test_without_a_way_to_save(library: Library) -> None:
    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        adder.view.opened()
        assert not adder.view.possible and not adder._tasks

    run(test)


def test_the_playlists_cannot_be_listed(library: Library, lists: Path) -> None:
    async def test(setup: Setup, adder: AddToPlaylist) -> None:
        for path in lists.iterdir():
            path.unlink()
        lists.rmdir()
        lists.touch()
        adder.view.opened()
        await settled(adder)
        adder.view.opened()
        assert list(adder.view.recent) == []

    run(test)
