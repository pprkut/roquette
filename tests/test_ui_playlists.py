# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Playlists module's UI code on the test library, through the library
service, with a stand-in for the Slint window."""

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

import pytest

from roquette.modules.host import Context
from roquette.playlists.files import SavedPlaylist
from roquette.queue.layout import Kind
from roquette.ui import reading
from roquette.ui.modules.playlists import PlaylistsModule, create
from tests.conftest import Library
from tests.test_playlists import WRITABLE, add_config, enable
from tests.test_ui_modules import Setup, beets_library, dragged, until
from tests.test_ui_modules import run as run_setup

SMART = """smartplaylist:
  playlists:
    - {name: Floyd.m3u, query: 'title:hey , title:flesh'}
    - {name: Broken.m3u, query: 'year:abc'}
    - {name: None.m3u, query: 'title:nothing'}
"""


def write(directory: Path, name: str, *tracks: str) -> Path:
    directory.mkdir(exist_ok=True)
    path = directory / name
    lines = ["#EXTM3U"]
    for track in tracks:
        pinned = track.startswith("*")
        lines.append("#ROQUETTE:" + ("pinned" if pinned else "unpinned"))
        lines.append(f"{track.lstrip('*')}.flac")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def lists(library: Library, beets_dir: Path) -> Path:
    """The directory of two playlists, with a config for it."""
    enable(beets_dir, "playlist, smartplaylist")
    add_config(beets_dir, WRITABLE + "playlist:\n  playlist_dir: lists\n" + SMART)
    directory = beets_dir / "lists"
    write(directory, "Evening.m3u", "Xtal", "*Hey You", "Xtal", "gone")
    write(directory, "Morning.m3u", "Something")
    return directory


type Test = Callable[[Setup, PlaylistsModule], Awaitable[None]]


def run(test: Test) -> None:
    async def main(setup: Setup) -> None:
        module = create(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        module.shown()
        await settled(module)
        await test(setup, module)
        module.close()

    run_setup(main)


async def settled(module: PlaylistsModule) -> None:
    await until(lambda: not module._tasks)


def titles(module: PlaylistsModule) -> list[str]:
    return list(module.view.playlists)


def tracks(module: PlaylistsModule) -> list[str]:
    """The titles of the rows, but the headers'."""
    pane, model = module.tracks.pane, module.tracks.model
    assert pane is not None and model.row_count() == len(pane)
    rows = [pane.row(row) for row in range(len(pane))]
    return [row.title for row in rows if row.kind != Kind.HEADER]


def test_the_playlists_and_their_tracks(library: Library, lists: Path) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        assert (v.tab, titles(module), v.current) == (
            "saved",
            ["Evening", "Morning"],
            -1,
        )
        assert (v.title, v.message, v.can_save) == ("", "", True)
        v.select(0)
        assert (v.current, v.title, v.status) == (0, "Evening", "")
        await settled(module)
        assert tracks(module) == ["Xtal", "Hey You", "Xtal", "gone.flac"]
        assert v.status == "3 tracks · 5:36 · 1 file not in the library"
        v.navigate("down", 10)
        await settled(module)
        assert (v.current, tracks(module)) == (1, ["Something"])
        # The queries of a smart one run now.
        v.show_tab("smart")
        assert (v.tab, v.current, v.title) == ("smart", -1, "")
        assert titles(module) == ["Floyd", "Broken", "None"]
        assert tracks(module) == []
        v.select(0)
        await settled(module)
        assert tracks(module) == ["In the Flesh?", "Hey You"]
        v.select(1)
        await settled(module)
        assert v.failed and "abc" in v.status
        assert tracks(module) == []
        # Nothing to add.
        v.activate(1)
        v.select(2)
        await settled(module)
        assert (v.failed, v.status, tracks(module)) == (False, "0 tracks", [])
        v.add("append")
        assert setup.actions.calls == []
        # Each tab keeps its own.
        v.show_tab("saved")
        await settled(module)
        assert (v.current, v.title, tracks(module)) == (1, "Morning", ["Something"])
        # Only the latest one selected is shown.
        v.select(0)
        v.select(1)
        v.select(0)
        await settled(module)
        assert (v.title, len(tracks(module))) == ("Evening", 4)

    run(test)


def test_what_a_playlist_adds(library: Library, lists: Path) -> None:
    items = library.items

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, calls = module.view, setup.actions.calls
        ids = [items["Xtal"], items["Hey You"], items["Xtal"]]
        pinned = [False, True, False]
        # Before it's read, too.
        v.menu(0, "append")
        await settled(module)
        for action in ("append", "play-next"):
            v.add(action)
            v.menu(0, action)
        assert [name for name, *_ in calls] == [
            *["append"] * 3,
            *["play_next"] * 2,
        ]
        assert all(call[1:3] == (ids, pinned) for call in calls)
        # All of a saved one's, what a search would add of a smart one's.
        assert setup.actions.every == [True] * 5
        found, text = dragged(v.drag_data(0, "Evening"))
        assert found == (tuple(ids), tuple(pinned), True)
        assert text == "Evening"
        # One that isn't selected has nothing yet; one that isn't there.
        assert dragged(v.drag_data(1, "Morning")) == (None, "Morning")
        assert dragged(v.drag_data(9, "")) == (None, None)
        v.show_tab("smart")
        v.menu(0, "play-next")
        # Another one is selected before it's read.
        v.select(2)
        await settled(module)
        assert calls[-1][:2] == (
            "play_next",
            [items["In the Flesh?"], items["Hey You"]],
        )
        assert not setup.actions.every[-1]
        # None of these is there to save over.
        v.menu(0, "save")
        assert v.question == ""

    run(test)


def test_playing_a_playlist(library: Library, lists: Path) -> None:
    items = library.items
    ids = [items["Xtal"], items["Hey You"], items["Xtal"]]
    pinned = [False, True, False]

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, actions, tracks = module.view, setup.actions, module.tracks.view
        # Before it's read, too.
        v.activate(0)
        await settled(module)
        assert actions.calls == [("replace", ids, pinned, 0)]
        tracks.activate(2)
        assert actions.calls[-1] == ("replace", ids, pinned, 2)
        assert actions.every == [True, True]
        assert v.question == ""
        # It's what is there already: nothing to ask.
        actions.stopped = False
        actions.there = ids
        tracks.activate(1)
        assert actions.calls[-1] == ("jump", ids, pinned, 1)
        # Something else is.
        actions.there = []
        actions.calls.clear()
        v.add("play")
        assert v.question == "Replace the active playlist with “Evening”?"
        assert v.confirm == "Play"
        v.answer(False)
        assert (v.question, actions.calls) == ("", [])
        tracks.activate(2)
        assert v.question != ""
        v.answer(True)
        assert (v.question, actions.calls) == ("", [("replace", ids, pinned, 2)])
        v.answer(True)
        assert len(actions.calls) == 1
        # Nor once another playlist is shown.
        tracks.activate(2)
        v.show_tab("smart")
        assert v.question == ""
        tracks.activate(2)
        v.activate(0)
        await settled(module)
        assert v.question == "Replace the active playlist with “Floyd”?"
        v.answer(True)
        assert actions.calls[-1][0] == "replace"
        assert not actions.every[-1]

    run(test)


def test_the_tracks_rows(library: Library, lists: Path) -> None:
    items = library.items

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        view, pane = module.tracks.view, module.tracks.pane
        assert pane is not None
        module.view.select(0)
        await settled(module)
        # A track that's there twice is two rows.
        view.press(2, False, False)
        assert view.current == 2
        assert setup.selected[-1] == Context(track=items["Xtal"], artist="Aphex Twin")
        # Not in the library: nobody follows it.
        view.press(3, False, False)
        assert len(setup.selected) == 1
        view.press(2, False, False)
        assert view.can_rate
        view.rate_row(1, 9)
        module.rated([items["Hey You"]])
        assert pane.row(1).rating == 9
        # The library changed, and the file: the row selected stays.
        write(lists, "Evening.m3u", "*Hey You", "Xtal", "Something", "Xtal")
        module.collection_changed(await setup.service.collection())
        await settled(module)
        # The new one's text is read on the reader.
        titles = ["Hey You", "Xtal", "Something", "Xtal"]
        await until(lambda: tracks(module) == titles)
        assert view.current == 3
        assert pane.selected_indices() == [3]
        # Shown again after a while.
        module.hidden()
        module.drop_caches()
        module.played([items["Xtal"]])
        module.shown()
        await settled(module)
        await until(lambda: tracks(module) == titles)

    run(test)


def test_what_the_tracks_menu_does(library: Library, lists: Path) -> None:
    items = library.items
    xtal, hey = items["Xtal"], items["Hey You"]

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        view, calls = module.tracks.view, setup.actions.calls
        # Before a playlist is shown.
        view.menu_opened(0)
        view.act("play")
        view.act("append")
        module.view.select(0)
        await settled(module)
        view.press(0, False, False)
        view.press(1, False, True)
        view.menu_opened(1)
        assert view.menu_on_row and view.can_play
        for action in ("append", "play-next", "add-to-playlist"):
            view.act(action)
        assert calls == [
            ("append", [xtal, hey], [False, True], None),
            ("play_next", [xtal, hey], [False, True], None),
        ]
        assert setup.added == [([xtal, hey], [False, True])]
        # It's played from the track the menu is on.
        view.act("play")
        both = [xtal, hey, xtal]
        assert calls[-1] == ("replace", both, [False, True, False], 1)
        calls.clear()
        # A file that isn't in the library.
        view.menu_opened(3)
        assert view.menu_on_row and not view.can_play
        view.act("play")
        view.act("append")
        view.activate(3)
        assert calls == []
        view.menu_opened(-1)
        assert not view.menu_on_row
        view.act("play")
        # What's shown stays as it is.
        for action in ("remove", "move-up", "move-down"):
            view.act(action)
        view.pick(0)
        view.dropped(view.drag_data(0, 0, ""), 3.0, False)
        assert len(tracks(module)) == 4
        # Dragged to the live playlist: without the file that's gone.
        view.navigate("select-all", 10, False)
        found, _ = dragged(view.drag_data(1, 0, ""))
        assert found == (tuple(both), (False, True, False), True)
        assert calls == []

    run(test)


def test_the_files_are_watched(library: Library, lists: Path) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        v.select(1)
        await settled(module)
        write(lists, "Another.m3u")
        await until(lambda: titles(module) == ["Another", "Evening", "Morning"])
        assert v.current == 2
        write(lists, "Morning.m3u", "Something", "Come Together")
        await until(lambda: tracks(module) == ["Something", "Come Together"])
        # The one shown is gone.
        (lists / "Morning.m3u").unlink()
        await until(lambda: titles(module) == ["Another", "Evening"])
        await settled(module)
        assert (v.current, v.title, tracks(module)) == (-1, "", [])
        # Not while another module is shown, but then when it's shown again.
        module.hidden()
        assert module._watch is None
        module.drop_caches()
        write(lists, "Morning.m3u")
        module.shown()
        await settled(module)
        assert titles(module) == ["Another", "Evening", "Morning"]

    run(test)


def test_saving_the_live_playlist(library: Library, lists: Path) -> None:
    writable = beets_library(library)
    paths = [
        writable.get_item(library.items[name]).path  # type: ignore[union-attr]
        for name in ("Hey You", "Something")
    ]
    writable._close()

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, live = module.view, setup.actions.live
        v.save("Mine")
        assert (v.notice, v.notice_failed) == ("The active playlist is empty", True)
        live.extend([(paths[0], True), (paths[1], False)])
        v.show_tab("smart")
        module.save_live()
        assert (v.tab, v.naming) == ("saved", True)
        v.save("Mine")
        await settled(module)
        assert (v.notice, v.notice_failed) == ("Saved “Mine”", False)
        assert (v.title, v.current, tracks(module)) == (
            "Mine",
            1,
            ["Hey You", "Something"],
        )
        v.save("a/b")
        await settled(module)
        assert v.notice_failed and "a/b" in v.notice
        # Over one that's there only once it's confirmed.
        before = (lists / "Evening.m3u").read_bytes()
        v.save("Evening")
        await settled(module)
        question = "Save the active playlist over “Evening”?"
        assert (v.question, v.confirm, v.notice) == (question, "Replace", "")
        v.answer(False)
        assert v.question == ""
        v.answer(True)
        await settled(module)
        assert (lists / "Evening.m3u").read_bytes() == before
        v.menu(0, "save")
        assert v.question == question
        # Not if another playlist is selected meanwhile.
        v.select(1)
        assert v.question == ""
        v.menu(0, "save")
        live.append((b"/one\ntwo.flac", False))
        v.answer(True)
        await settled(module)
        assert v.notice_failed and "without 1 of its 3 files" in v.notice
        assert (v.title, tracks(module)) == ("Evening", ["Hey You", "Something"])

    run(test)


def test_a_library_that_is_only_read(library: Library, beets_dir: Path) -> None:
    add_config(beets_dir, "playlist:\n  playlist_dir: lists\n")

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        assert not v.can_save
        assert v.message == f"There are no playlists in {beets_dir / 'lists'}."
        module.save_live()
        assert not v.naming
        assert v.notice_failed and "writable" in v.notice
        setup.actions.live.append((b"/one.flac", False))
        v.save("Mine")
        assert v.notice_failed and "writable" in v.notice
        v.show_tab("smart")
        assert "smartplaylist.playlists" in v.message
        # There's nothing to scroll or select.
        module.prepare_autoscroll()
        v.navigate("down", 10)
        assert v.current == -1
        assert " of 0," in module.measurements()

    run(test)


def test_without_a_directory(library: Library, beets_dir: Path) -> None:
    add_config(beets_dir, WRITABLE)

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        assert not module.view.can_save
        assert "playlist.playlist_dir" in module.view.message
        module.save_live()
        assert not module.view.naming
        assert module.view.notice == ""

    run(test)


def test_what_cannot_be_read(
    library: Library, lists: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reading, "RETRY_SECONDS", 0.001)

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, service = module.view, cast(Any, setup.service)
        (lists / "Morning.m3u").chmod(0)
        gone = SavedPlaylist("Gone", lists / "Gone.m3u")
        module.playlists.show_saved(gone)
        module._read_selected()
        await settled(module)
        assert v.failed and "Gone.m3u" in v.status
        # Adding it does nothing.
        v.add("append")
        await settled(module)
        assert setup.actions.calls == []
        # Read again while the database is locked.
        saved_playlist, failures = service.saved_playlist, [1, 2]

        async def locked(*args: Any) -> Any:
            if failures:
                failures.pop()
                raise sqlite3.OperationalError("database is locked")
            return await saved_playlist(*args)

        service.saved_playlist = locked
        v.select(0)
        await settled(module)
        assert (failures, len(tracks(module))) == ([], 4)
        # The directory became a file.
        for path in lists.iterdir():
            path.unlink()
        lists.rmdir()
        lists.touch()
        module.collection_changed(setup.collection)
        await settled(module)
        assert titles(module) == []
        assert "can't be read" in v.message

    run(test)


def test_closed_while_reading(library: Library, lists: Path) -> None:
    async def main(setup: Setup) -> None:
        module = create(setup.services, setup.ui)
        # Nothing to read, nor to add, yet.
        module.view.select(0)
        module.view.add("append")
        module.collection_changed(setup.collection)
        module.prepare_autoscroll()
        module.close()
        await asyncio.sleep(0)
        assert " of 0," in module.measurements()

    run_setup(main)
