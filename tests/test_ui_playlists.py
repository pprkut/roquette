# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Playlists module's UI code on the test library, through the library
service, with a stand-in for the Slint window."""

import asyncio
import dataclasses
import os
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

import pytest
import slint

from roquette.library import LibraryError
from roquette.library.service import ReadOnlyError
from roquette.modules.host import Context
from roquette.playlists.files import SavedPlaylist
from roquette.queue.layout import Kind
from roquette.ui import reading
from roquette.ui.add_to_playlist import AddToPlaylist
from roquette.ui.entry_view import DraggedEntries
from roquette.ui.modules import DraggedLater, DraggedTracks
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
        # Nor if it's saved under another name instead.
        v.save("Other")
        assert v.question == ""
        await settled(module)
        assert v.notice == "Saved “Other”"
        v.answer(True)
        await settled(module)
        assert (lists / "Evening.m3u").read_bytes() == before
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


def test_files_that_may_be_beets_own(library: Library, lists: Path) -> None:
    """Which ones it makes of the smart playlists isn't known: all are
    shown, and none is written."""
    beets_dir = lists.parent
    path = beets_dir / "config.yaml"
    text = path.read_text().replace(
        "smartplaylist:\n", "smartplaylist:\n  playlist_dir: lists\n"
    )
    path.write_text(text + "replace: {a: '\\1'}\n")
    before = (lists / "Evening.m3u").read_bytes()

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        assert titles(module) == ["Evening", "Morning"]
        assert "can't be saved" in v.message and not v.can_save
        v.menu(0, "edit")
        await settled(module)
        assert len(tracks(module)) == 4 and not (v.can_edit or v.editing)
        module.save_live()
        assert not v.naming
        setup.actions.live.append((b"/one.flac", False))
        v.save("Mine")
        assert v.notice_failed and "can't be saved" in v.notice
        with pytest.raises(LibraryError, match="can't be saved"):
            setup.service.add_to_playlist(lists / "Evening.m3u", [(b"/a", True)])
        with pytest.raises(LibraryError, match="can't be saved"):
            setup.service.overwrite_playlist(lists / "Evening.m3u", b"", before)
        # The smart ones are there, with what's wrong.
        v.show_tab("smart")
        assert len(titles(module)) == 3 and "replace" in v.message
        adder = AddToPlaylist(setup.window, dict)
        adder.set_library(setup.service)
        assert not adder.view.possible
        adder.close()

    run(test)
    assert (lists / "Evening.m3u").read_bytes() == before
    assert len(list(lists.iterdir())) == 2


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


def lines(path: Path) -> list[str]:
    """The tracks in the file, with a star if they're pinned."""
    text = path.read_text().replace("#ROQUETTE:pinned\n", "*")
    names = [n for n in text.splitlines() if not n.startswith("#")]
    return [name.removesuffix(".flac") for name in names]


async def saved(module: PlaylistsModule) -> None:
    """What's being edited is saved, and read again if need be."""
    await until(lambda: not any(e.busy for e in module._edited))
    await settled(module)


def test_editing_a_playlist(library: Library, lists: Path) -> None:
    items = library.items
    evening = lists / "Evening.m3u"

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view = module.view, module.tracks.view
        text = evening.read_bytes()
        v.edit()
        v.undo()
        assert setup.beside is None
        v.select(0)
        assert not v.can_edit
        await settled(module)
        assert v.can_edit
        v.edit()
        tree = setup.beside
        assert tree is not None and v.editing
        assert (v.can_undo, v.can_redo) == (False, False)
        # From the menu and with the keys.
        view.menu_opened(0)
        assert not view.can_unpin
        view.act("remove")
        assert tracks(module) == ["Hey You", "Xtal", "gone.flac"]
        assert v.status == "2 tracks · 3:41 · 1 file not in the library"
        assert (v.can_undo, view.current) == (True, 0)
        view.act("move-down")
        assert tracks(module) == ["Xtal", "Hey You", "gone.flac"]
        await saved(module)
        assert lines(evening) == ["Xtal", "*Hey You", "gone"]
        # Dragged within, and as a copy.
        view.dropped(view.drag_data(2, 0, ""), 0.0, False)
        view.dropped(view.drag_data(1, 0, ""), 0.0, True)
        assert tracks(module) == ["Xtal", "gone.flac", "Xtal", "Hey You"]
        # From the tree: dragged where it's dropped, or at the end.
        data = slint.DataTransfer()
        data.user_data = DraggedTracks((items["Something"], items["Xtal"]), False)
        view.dropped(data, 1.0, False)
        await saved(module)
        assert tracks(module)[:3] == ["Xtal", "Something", "Xtal"]
        assert tree.on_activate is not None
        tree.on_activate(DraggedTracks((items["Hey You"],), True))
        await saved(module)
        assert tracks(module)[-1] == "Hey You"
        assert lines(evening) == [
            *("Xtal", "Something", "Xtal", "gone", "Xtal"),
            *("*Hey You", "*Hey You"),
        ]
        # The live playlist isn't touched; it's still played from there.
        assert setup.actions.calls == []
        view.activate(1)
        assert setup.actions.calls[-1][3] == 1
        # All undone, and again the last one.
        for _ in range(6):
            v.undo()
        assert (v.can_undo, v.can_redo) == (False, True)
        await saved(module)
        assert evening.read_bytes() == text
        v.redo()
        assert v.can_undo
        await saved(module)
        # Hidden, the tree is the live playlist's again.
        module.hidden()
        assert tree.on_activate is None and v.editing
        module.shown()
        assert tree.on_activate is not None
        await saved(module)
        assert v.can_undo
        v.done()
        assert (v.editing, setup.beside, tree.on_activate) == (False, None, None)
        view.act("remove")
        view.dropped(data, 1.0, False)
        await saved(module)
        assert tracks(module) == ["Hey You", "Xtal", "gone.flac"]
        # A smart one can't be.
        v.show_tab("smart")
        v.select(0)
        await settled(module)
        v.edit()
        assert not v.can_edit and not v.editing

    run(test)


def test_editing_from_the_playlist_s_menu(library: Library, lists: Path) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        # It isn't read yet; another one is selected before it is.
        v.menu(0, "edit")
        v.select(1)
        await settled(module)
        assert (v.title, v.editing) == ("Morning", False)
        # Another module is shown before it is: the tree stays the live
        # playlist's.
        v.menu(0, "edit")
        module.hidden()
        await settled(module)
        assert v.title == "Evening" and not v.editing and setup.beside is None
        module.shown()
        await settled(module)
        assert not v.editing
        v.select(1)
        v.menu(0, "edit")
        await settled(module)
        assert (v.title, v.editing) == ("Evening", True)
        v.done()
        v.menu(0, "edit")
        assert v.editing
        # The live one is to be saved: to the lists.
        module.save_live()
        assert not v.editing and v.naming
        v.menu(0, "edit")
        # What's done last is saved even if it's left right away.
        module.tracks.view.press(0, False, False)
        module.tracks.view.act("remove")
        module.tracks._insert(DraggedTracks((library.items["Something"],), True), None)
        v.done()
        await saved(module)
        await saved(module)
        assert lines(lists / "Evening.m3u")[-1] == "*Something"
        v.edit()
        (lists / "Evening.m3u").unlink()
        await until(lambda: not v.editing)
        assert setup.beside is None

    run(test)


def test_a_playlist_whose_title_changes(library: Library, lists: Path) -> None:
    """Another one has its name now, so they're shown with their suffixes."""

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        v.select(0)
        await settled(module)
        write(lists, "Evening.m3u8", "Something")
        await until(lambda: "Evening.m3u" in titles(module))
        await settled(module)
        place = v.current
        assert titles(module)[place] == "Evening.m3u"
        drag = v.drag_data(place, "").user_data
        assert isinstance(drag, DraggedLater)
        tracks_dragged = drag.tracks()
        assert tracks_dragged is not None and len(tracks_dragged.ids) == 3
        v.menu(place, "edit")
        assert v.editing

    run(test)


def test_dragging_tracks_of_a_smart_playlist(library: Library, lists: Path) -> None:
    """Each recording is added once, as from the menu; a saved one's all."""

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view = module.view, module.tracks.view
        for tab, every in (("smart", False), ("saved", True)):
            v.show_tab(tab)
            v.select(0)
            await settled(module)
            drag = view.drag_data(1, 0, "").user_data
            assert isinstance(drag, DraggedEntries)
            assert drag.tracks().every is every

    run(test)


def test_an_edit_that_is_no_longer_wanted(library: Library, lists: Path) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        # The other tab is shown before the playlist is read.
        v.menu(0, "edit")
        v.show_tab("smart")
        await settled(module)
        v.show_tab("saved")
        await settled(module)
        assert v.title == "Evening" and v.can_edit and not v.editing
        # It can't be read, and then it can.
        v.select(1)
        (lists / "Evening.m3u").unlink()
        (lists / "Evening.m3u").symlink_to("Morning.m3u")
        (lists / "Morning.m3u").rename(lists / "Moved.txt")
        v.menu(0, "edit")
        await settled(module)
        assert not v.editing
        write(lists, "Morning.m3u", "Xtal")
        module.collection_changed(setup.collection)
        await settled(module)
        assert v.title == "Evening" and not v.editing
        # The live playlist is to be saved instead.
        v.select(1)
        v.menu(0, "edit")
        module.save_live()
        await settled(module)
        assert v.naming and not v.editing

    run(test)


def test_adding_from_a_menu_to_the_playlist_edited(
    library: Library, lists: Path
) -> None:
    items, evening = library.items, lists / "Evening.m3u"

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view = module.view, module.tracks.view
        adder = AddToPlaylist(setup.window, lambda: setup.collection.versions)
        adder.set_library(setup.service)
        await until(lambda: not adder._tasks)
        adder.view.opened()
        target = list(adder.view.recent).index("Evening")
        v.select(0)
        await settled(module)
        v.edit()
        view.press(0, False, False)
        view.act("remove")
        adder.view.target = target
        adder.add_tracks([items["Something"]], pinned=True)
        await until(lambda: not adder._tasks)
        assert adder.view.notice == "Added 1 track to “Evening”"
        # From the live playlist: not in the library, or not for a file.
        adder.add_files([(b"/new.flac", False), (b"/a\nb.flac", False)])
        await until(lambda: not adder._tasks)
        assert "1 track left out" in adder.view.notice
        # Right after it.
        view.act("remove")
        await saved(module)
        assert (v.notice, v.can_undo) == ("", True)
        assert lines(evening) == ["Xtal", "gone", "*Something", "/new"]
        assert tracks(module)[-2:] == ["Something", "new.flac"]
        for _ in range(4):
            v.undo()
        await saved(module)
        assert not v.can_undo
        assert lines(evening) == ["Xtal", "*Hey You", "Xtal", "gone"]
        # Another one's file is only written; as this one's once it's done.
        adder.view.target = 1 - target
        adder.add_tracks([items["Xtal"]])
        await until(lambda: not adder._tasks)
        assert lines(lists / "Morning.m3u") == ["Something", "Xtal"]
        assert not v.can_undo
        v.done()
        assert setup.service.playlist_edited is None
        adder.close()

    run(test)


def test_adding_to_the_playlist_edited_that_another_program_wrote(
    library: Library, lists: Path
) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view, evening = module.view, module.tracks.view, lists / "Evening.m3u"
        v.select(0)
        await settled(module)
        v.edit()
        view.press(0, False, False)
        view.act("remove")
        await saved(module)
        # It isn't watched.
        module.hidden()
        write(lists, "Evening.m3u", "Something")
        editing = setup.service.playlist_edited
        assert editing is not None
        track = library.music / "Xtal.flac"
        written = await editing.add([(os.fsencode(track), True)])
        assert written == (evening, 0)
        await saved(module)
        assert lines(evening) == ["Something", "*Xtal"]
        assert (v.notice, v.can_undo) == ("", True)
        module.shown()
        await saved(module)
        assert tracks(module) == ["Something", "Xtal"]
        v.undo()
        await saved(module)
        assert lines(evening) == ["Something"] and not v.can_undo
        # An edit that's lost is still told of; the track is added.
        write(lists, "Evening.m3u", "Hey You")
        view.press(0, False, False)
        view.act("remove")
        await editing.add([(os.fsencode(track), True)])
        await saved(module)
        assert "your change wasn't saved" in v.notice
        assert lines(evening) == ["Hey You", "*Xtal"]
        # It can't be read any more.
        evening.unlink()
        with pytest.raises(LibraryError, match="can't be read"):
            await editing.add([(os.fsencode(track), True)])

    run(test)


def test_saving_over_one_with_a_similar_name(library: Library, lists: Path) -> None:
    """The playlist chosen is replaced, not another its name could be."""
    spaced = write(lists, " Evening.m3u", "Xtal")
    raw = lists / os.fsdecode(b"\xe9t\xe9.m3u")
    write(lists, raw.name, "Xtal")

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v = module.view
        before = (lists / "Evening.m3u").read_bytes()
        setup.actions.live.append((b"/new.flac", False))
        for path, title in ((spaced, " Evening"), (raw, "\ufffdt\ufffd")):
            v.menu(titles(module).index(title), "save")
            assert v.question == f"Save the active playlist over “{title}”?"
            v.answer(True)
            await settled(module)
            assert v.notice == f"Saved “{title}”"
            assert lines(path) == ["/new"]
            assert v.title == title
        assert (lists / "Evening.m3u").read_bytes() == before

    run(test)


def test_the_directory_is_made_later(library: Library, beets_dir: Path) -> None:
    enable(beets_dir, "playlist")
    add_config(beets_dir, WRITABLE + "playlist:\n  playlist_dir: later\n")

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        assert titles(module) == []
        # From a menu, not from the module.
        await setup.service.save_playlist("New", [(b"/a.flac", False)])
        await settled(module)
        assert titles(module) == ["New"]
        # It's watched now.
        write(beets_dir / "later", "Other.m3u", "Xtal")
        await until(lambda: titles(module) == ["New", "Other"])

    run(test)


def test_versions_while_editing(library: Library, lists: Path) -> None:
    items = library.items
    best, other = items["Hey You"], items["Something"]

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view, pane = module.view, module.tracks.view, module.tracks.pane
        assert pane is not None
        versions: dict[int, tuple[int, ...]] = dict.fromkeys(
            (best, other), (best, other)
        )
        setup.collection = dataclasses.replace(setup.collection, versions=versions)
        module.collection_changed(setup.collection)
        v.select(1)
        await settled(module)
        # The best one plays.
        assert tracks(module) == ["Hey You"]
        view.toggle(0)
        view.pick(2)
        assert pane.row(2).locked
        v.edit()
        assert not pane.row(2).locked
        view.pick(2)
        await saved(module)
        assert lines(lists / "Morning.m3u") == ["*Something"]
        assert pane.row(2).chosen and tracks(module)[0] == "Something"
        view.menu_opened(0)
        assert view.can_unpin
        view.act("use-best")
        await saved(module)
        assert lines(lists / "Morning.m3u") == ["Something"]
        assert pane.row(1).chosen and tracks(module)[0] == "Hey You"
        view.act("use-best")
        assert not module._editing or not module._editing.busy

    run(test)


def test_another_program_writes_the_playlist_edited(
    library: Library, lists: Path
) -> None:
    evening = lists / "Evening.m3u"

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view = module.view, module.tracks.view
        v.select(0)
        await settled(module)
        v.edit()
        view.press(0, False, False)
        # Before roquette hears of it.
        write(lists, "Evening.m3u", "Something", "Xtal")
        text = evening.read_bytes()
        view.act("remove")
        view.act("remove")
        await saved(module)
        assert "changed by another program" in v.notice and v.notice_failed
        assert evening.read_bytes() == text
        assert tracks(module) == ["Something", "Xtal"]
        assert v.editing and not v.can_undo
        # From there on it's saved again.
        view.press(1, False, False)
        view.act("remove")
        await saved(module)
        assert lines(evening) == ["Something"]
        # It does.
        write(lists, "Evening.m3u", "Xtal", "Something")
        await until(lambda: tracks(module) == ["Xtal", "Something"])
        assert not v.can_undo and v.editing

    run(test)


def test_a_read_from_before_an_edit(
    library: Library, lists: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view, service = module.view, module.tracks.view, cast(Any, setup.service)
        v.select(0)
        await settled(module)
        v.edit()
        saved_playlist = service.saved_playlist
        first, go_on = asyncio.Event(), asyncio.Event()

        async def slow(*args: Any) -> Any:
            contents = await saved_playlist(*args)
            first.set()
            await go_on.wait()
            return contents

        monkeypatch.setattr(service, "saved_playlist", slow)
        for before in (True, False):
            # The edit is saved before the read is through, or isn't yet.
            first.clear()
            go_on.clear()
            module.collection_changed(setup.collection)
            await first.wait()
            view.press(0, False, False)
            view.act("remove")
            there = tracks(module)
            if before:
                await until(lambda: not any(e.busy for e in module._edited))
            go_on.set()
            await saved(module)
            assert tracks(module) == there and v.can_undo
        assert tracks(module) == ["Xtal", "gone.flac"]

    run(test)


def test_an_edit_that_can_t_be_made(library: Library, lists: Path) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view = module.view, module.tracks.view
        v.select(0)
        await settled(module)
        v.edit()
        editing = module._editing
        assert editing is not None
        found = await setup.service.playlist_items([library.items["Something"]])

        async def broken(ids: Any) -> Any:
            return [item._replace(path=b"/a\nb.flac") for item in found]

        service = cast(Any, setup.service)
        playlist_items, service.playlist_items = service.playlist_items, broken
        editing.insert(DraggedTracks((library.items["Something"],), True), None)
        editing.pick(editing.editor.entries[0], library.items["Something"])
        await saved(module)
        assert v.notice.startswith("1 track can't be in an M3U file")
        assert len(tracks(module)) == 4 and not v.can_undo
        service.playlist_items = playlist_items

        def refused(*args: Any) -> Any:
            raise ReadOnlyError("not writable")

        service.overwrite_playlist = refused
        view.press(0, False, False)
        view.act("remove")
        await saved(module)
        assert v.notice == "not writable"
        assert len(tracks(module)) == 4 and not v.can_undo

    run(test)


def test_editing_what_could_not_be_read(library: Library, lists: Path) -> None:
    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, service = module.view, cast(Any, setup.service)
        saved_playlist = service.saved_playlist

        async def fails(*args: Any) -> Any:
            raise LibraryError("no")

        service.saved_playlist = fails
        v.select(0)
        await settled(module)
        assert v.failed
        # It still can't: it isn't edited once it can.
        v.menu(0, "edit")
        await settled(module)
        assert (v.failed, v.status) == (True, "no")
        service.saved_playlist = saved_playlist
        module.collection_changed(setup.collection)
        await settled(module)
        assert v.can_edit and not v.editing
        # It can meanwhile.
        service.saved_playlist = fails
        module.collection_changed(setup.collection)
        await settled(module)
        assert v.failed
        service.saved_playlist = saved_playlist
        v.menu(0, "edit")
        await settled(module)
        assert not v.failed and v.editing

    run(test)


def test_an_edit_after_a_missing_track_was_imported(
    library: Library, lists: Path
) -> None:
    """Its pin is new, which isn't another program's change."""
    evening = lists / "Evening.m3u"
    # Its pin isn't said.
    text = evening.read_text().replace("#ROQUETTE:unpinned\ngone", "gone")
    evening.write_text(text)

    async def test(setup: Setup, module: PlaylistsModule) -> None:
        v, view, service = module.view, module.tracks.view, cast(Any, setup.service)
        v.select(0)
        await settled(module)
        v.edit()
        view.press(0, False, False)
        view.act("remove")
        await saved(module)
        saved_playlist = service.saved_playlist

        async def imported(*args: Any) -> Any:
            contents = await saved_playlist(*args)
            gone = contents.entries[-1]
            gone.item = gone.item._replace(id=library.items["Something"])
            return contents

        service.saved_playlist = imported
        module.collection_changed(setup.collection)
        await saved(module)
        there = lines(evening)
        view.press(0, False, False)
        view.act("remove")
        await saved(module)
        assert len(lines(evening)) == len(there) - 1
        assert not v.notice_failed and v.can_undo

    run(test)
