# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Browse module's UI code on the test library, through the library
service, with a stand-in for the Slint window."""

import asyncio
import random
import sqlite3
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any, cast

import pytest
from PIL import Image

from roquette.library.index import ReleaseText
from roquette.library.releases import section
from roquette.modules.browse import Kind
from roquette.modules.host import Context
from roquette.ui import reading
from roquette.ui.modules import DraggedTracks
from roquette.ui.modules.browse import BrowseModule, GridModel, ReleaseRows
from tests.conftest import Library
from tests.test_browse import remove
from tests.test_library_releases import change
from tests.test_library_service import writable
from tests.test_ui_modules import Setup, dragged, until
from tests.test_ui_modules import run as run_with_library

# The view's: three cells a row, two rows and a bit high.
COLUMNS, HEIGHT = 3, 500.0


def run(main: Callable[[Setup, BrowseModule], Awaitable[None]]) -> None:
    """With the module as it's shown once its library is there."""

    async def with_module(setup: Setup) -> None:
        view = setup.window.BrowseModule
        view.columns, view.visible_height = COLUMNS, HEIGHT
        module = BrowseModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        module.shown()
        await until(lambda: not module._tasks)
        try:
            await main(setup, module)
        finally:
            module.close()

    run_with_library(with_module)


def rows(module: BrowseModule) -> list[str | list[str]]:
    """The model's rows: a title, or its cells' titles."""
    found: list[str | list[str]] = []
    for number in range(module.model.row_count()):
        row = module.model.row_data(number)
        assert row is not None
        cells = [cell["title"] for cell in row["cells"]]
        found.append(row["title"] or cells)
    return found


def cells(module: BrowseModule) -> list[str]:
    return [title for row in rows(module) if isinstance(row, list) for title in row]


async def open_cell(module: BrowseModule, title: str) -> None:
    """Clicked, which selects it first."""
    shown = [module.model.row_data(n) for n in range(module.model.row_count())]
    cell = next(
        row["first"] + n
        for row in shown
        if row is not None
        for n, found in enumerate(row["cells"])
        if found["title"] == title
    )
    module._select(cell)
    module._activate(cell)
    await asyncio.sleep(0)


def lines(module: BrowseModule) -> list[str]:
    return list(module.view.lines)


def test_the_pages(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        assert (v.page, v.top, v.can_go_back) == ("artists", "artists", False)
        assert rows(module) == [
            ["Various Artists", "Aphex Twin", "The Beatles"],
            ["Pink Floyd", "Unknown"],
        ]
        assert v.content_height == 2 * 222
        assert (v.status, v.failed) == ("5 artists", False)
        assert (list(v.sorts), v.sort) == (["By Name", "Recently Added"], "By Name")

        await open_cell(module, "Pink Floyd")
        assert (v.page, v.top, v.can_go_back) == ("artist", "artists", True)
        assert (v.title, v.status) == ("Pink Floyd", "4 releases · 1 singleton")
        assert next(iter(v.sorts)) == "Newest First"
        floyd = Context(artist="Pink Floyd")
        assert setup.selected[-1] == floyd

        await open_cell(module, "The Wall")
        wall = library.albums["The Wall", "album"]
        assert (v.page, v.title) == ("tracks", "The Wall")
        assert list(v.artists) == ["Pink Floyd"]
        assert lines(module)[:2] == [
            "1979 · Album",
            "4 tracks · 7:02",
        ]
        assert setup.selected[-1] == Context(release=wall, artist="Pink Floyd")
        assert (module.model.row_count(), v.content_height) == (0, 0)
        assert module.rows is not None
        shown = [module.rows.model.row_data(row) for row in range(6)]
        assert [row["title"] for row in shown if row][:3] == [
            "Disc 1",
            "In the Flesh?",
            "The Thin Ice",
        ]

        # Its artist's page: the one it was opened from.
        module._open_artist(0)
        assert (v.page, v.current) == ("artist", 1)
        assert module.rows.model.row_count() == 0
        module._back()
        assert (v.page, v.current, v.can_go_back) == ("artists", 3, False)
        module._back()
        module._open_artist(0)
        assert v.page == "artists"

        module._show_top(Kind.RELEASES)
        assert (v.page, v.top) == ("releases", "releases")
        assert rows(module) == [
            ["Hits", "Ambient Floyd", "Abbey Road"],
            ["The Wall", "Wish You Were Here", "Wish You Were Here"],
        ]
        assert list(v.types) == [
            "All Types",
            "Album",
            "Single",
            "Compilation",
        ]

    run(main)


def test_the_orders_and_the_types(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        module._show_top(Kind.RELEASES)
        before = v.sorts
        module._type_selected(2)
        assert rows(module) == [["Wish You Were Here"]]
        assert v.status == "1 release"
        module._type_selected(0)
        module._scroll_to(100.0)
        module._sort_selected(list(v.sorts).index("By Title"))
        assert cells(module)[0] == "Abbey Road"
        # From the top.
        assert v.content_y == 0
        for nothing in (-1, 99):
            module._sort_selected(nothing)
            module._type_selected(nothing)
        # Shown again as they were; a menu isn't told of the same choices.
        module._show_top(Kind.ARTISTS)
        module._show_top(Kind.RELEASES)
        assert (v.sort, v.type_shown) == ("By Title", "All Types")
        assert list(before) == list(v.sorts)

    run(main)


def test_a_release_of_two_artists_and_singletons(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        module._show_top(Kind.RELEASES)
        await open_cell(module, "Ambient Floyd")
        assert list(v.artists) == ["Pink Floyd", "Aphex Twin"]
        module._open_artist(1)
        assert v.title == "Aphex Twin"
        await open_cell(module, "Singletons")
        assert (v.page, v.title) == ("tracks", "Singletons")
        assert list(v.artists) == ["Aphex Twin"]
        assert lines(module)[0].startswith("1 track · ")
        assert not v.has_cover
        module._add(module.browse.page, "append")
        avril = library.items["Avril 14th"]
        assert setup.actions.calls == [("append", [avril], False, None)]
        module._open_artist(0)
        assert v.title == "Aphex Twin"

    run(main)


def test_the_artists_below_a_cover(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        module._show_top(Kind.RELEASES)
        row = module.model.row_data(0)
        assert row is not None
        links = list(list(row["cells"])[1]["links"])
        assert [link["name"] for link in links] == ["Pink Floyd", "Aphex Twin"]
        module._select(1)
        module._activate_link(1, 1)
        await asyncio.sleep(0)
        assert (v.page, v.title) == ("artist", "Aphex Twin")
        # Back to the release it was opened from.
        module._back()
        assert (v.page, v.current) == ("releases", 1)
        module._activate_link(1, 2)
        await asyncio.sleep(0)
        assert v.page == "releases"

    run(main)


def test_what_cells_and_pages_add(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        calls = setup.actions.calls
        await open_cell(module, "Pink Floyd")
        wall = setup.collection.album_tracks(library.albums["The Wall", "album"])
        cell = cells(module).index("The Wall")
        module._select(cell)
        assert module.view.current == cell
        assert setup.selected[-1] == Context(
            release=library.albums["The Wall", "album"], artist="Pink Floyd"
        )
        for action, call in [
            ("append", ("append", wall, True, None)),
            ("play-next", ("play_next", wall, True, None)),
            ("replace", ("replace", wall, True, 0)),
        ]:
            module._menu(cell, action)
            assert calls.pop() == call
        module._menu(cell, "add-to-playlist")
        assert setup.added == [(wall, True)]
        module._menu(-1, "append")
        assert calls == []
        tracks, text = dragged(module._drag_data(cell, "The Wall", "1979"))
        assert tracks == DraggedTracks(tuple(wall), True)
        assert text == "Pink Floyd – The Wall"
        assert dragged(module._drag_data(99, "", "")) == (None, None)
        module._menu(cell, "open")
        module.view.add("replace")
        assert calls.pop() == ("replace", wall, True, 0)
        # A track on it.
        assert module.rows is not None
        module.rows._activate(1)
        assert calls.pop() == ("append-if-stopped", wall[:1], False, 0)
        module.rows._select(1)
        assert setup.selected[-1] is not None
        assert setup.selected[-1].release == library.albums["The Wall", "album"]

    run(main)


def test_rating_a_track(library: Library, beets_dir: Path) -> None:
    writable(beets_dir)

    async def main(setup: Setup, module: BrowseModule) -> None:
        setup.service.on_rated = module.rated
        # No page of tracks yet.
        module.rated([1])
        await open_cell(module, "Pink Floyd")
        await open_cell(module, "The Wall")
        assert module.rows is not None
        view, model = module.rows.view, module.rows.model
        assert view.can_rate
        flesh = library.items["In the Flesh?"]
        # Shown already: what's read while the rating is written may wait.
        before = model.row_data(1)
        assert before is not None and before["rating"] == 0
        view.rate(1, 8)
        row = model.row_data(1)
        assert row is not None
        assert (row["title"], row["rating"]) == ("In the Flesh?", 8)
        assert row["quality"] == "FLAC 16 bit / 44.1 kHz"
        # The length in two, at the colon.
        assert (row["length"][-1], len(row["seconds"])) == (":", 2)
        # A medium has none.
        view.rate(0, 2)
        assert setup.service.ratings_now([flesh]) == {flesh: 8}
        await until(lambda: not setup.service._rating)
        module._back()
        module.rated([flesh])

    run(main)


def test_an_artists_recordings(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        await open_cell(module, "Pink Floyd")
        assert v.has_recordings
        module._select(1)
        v.show_recordings(True)
        assert (v.page, v.title, v.current) == ("recordings", "Pink Floyd", -1)
        await until(lambda: not module._tasks)
        assert v.status == "8 recordings"
        assert module.rows is not None
        rows = module.rows
        row = rows.model.row_data(0)
        assert row is not None and row["title"] == "Echoes (live)"
        assert setup.selected[-1] == Context(artist="Pink Floyd")
        rows._select(2)
        # The library changed: it's read again, what's selected stays.
        module.collection_changed(await setup.service.collection())
        await until(lambda: not module._tasks)
        assert rows.tree is not None and rows.tree.current == 2
        # The releases again, as they were left; one step back from both.
        v.show_recordings(False)
        assert (v.page, v.current) == ("artist", 1)
        assert rows.model.row_count() == 0
        v.show_recordings(False)
        v.show_recordings(True)
        # Left before it's read.
        module._back()
        assert (v.page, v.can_go_back) == ("artists", False)
        await until(lambda: not module._tasks)
        assert (v.status, rows.model.row_count()) == ("5 artists", 0)
        # Not of all artists.
        v.show_recordings(True)
        assert v.page == "artists"
        await open_cell(module, "Various Artists")
        assert not v.has_recordings

    run(main)


def locked(service: Any, name: str, times: int = 2) -> None:
    """The service's `name` fails that often, then does what it did."""
    read, left = getattr(service, name), [times]

    async def fail(*args: Any) -> Any:
        if left[0]:
            left[0] -= 1
            raise sqlite3.OperationalError("database is locked")
        return await read(*args)

    setattr(service, name, fail)


LOCKED = "roquette: the library can't be read: database is locked\n"


def test_a_locked_library_is_read_again(
    library: Library,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reading, "RETRY_SECONDS", 0.01)

    async def main(setup: Setup, module: BrowseModule) -> None:
        service = cast(Any, setup.service)
        v = module.view
        # The first time: the module has no library until it's read.
        module.close()
        module = BrowseModule(setup.services, setup.ui)
        locked(service, "catalogue")
        module.collection_changed(setup.collection)
        module.shown()
        await until(lambda: not module._tasks)
        assert v.status == "5 artists"
        # Said once each time.
        assert capsys.readouterr().err == LOCKED
        await open_cell(module, "Pink Floyd")
        locked(service, "artist_tracks")
        v.show_recordings(True)
        await until(lambda: not module._tasks)
        assert v.status == "8 recordings"
        module._back()
        service.release_details_now = lambda ids: None
        await open_cell(module, "The Beatles")
        locked(service, "release_details")
        await open_cell(module, "Abbey Road")
        await until(lambda: not module._tasks)
        assert v.title == "Abbey Road"
        assert capsys.readouterr().err == 2 * LOCKED
        # Not once the page is left, or the library changed.
        module._back()
        locked(service, "release_details", 1_000_000)
        await open_cell(module, "Abbey Road")
        module._back()
        await until(lambda: not module._tasks)
        locked(service, "catalogue", 1)
        module.collection_changed(setup.collection)
        module.collection_changed(await setup.service.collection())
        await until(lambda: not module._tasks)
        module.close()

    run(main)


def test_an_artist_without_recordings(library: Library) -> None:
    async def nothing(*args: Any) -> dict[int, str]:
        return {}

    async def main(setup: Setup, module: BrowseModule) -> None:
        cast(Any, setup.service).artist_tracks = nothing
        await open_cell(module, "Pink Floyd")
        module.view.show_recordings(True)
        await until(lambda: not module._tasks)
        assert module.view.status == "0 recordings"

    run(main)


def test_a_filter_that_fails_behind_a_page(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        await open_cell(module, "Pink Floyd")
        v.show_recordings(True)
        await until(lambda: not module._tasks)
        module._failed("x", "no such query")
        assert (v.status, v.failed) == ("8 recordings", False)
        # Its page says so.
        module._back()
        assert (v.status, v.failed) == ("no such query", True)

    run(main)


def test_a_type_without_releases_left(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        module._show_top(Kind.RELEASES)
        # Its last release was deleted.
        module.browse.show_only(section(["ep"]))
        module._show_page()
        assert list(v.types) == ["All Types", "Album", "Single", "EP", "Compilation"]
        module._type_selected(1)
        assert list(v.types) == ["All Types", "Album", "Single", "Compilation"]
        module._type_selected(3)
        assert (v.type_shown, cells(module)) == ("Compilation", ["Hits"])

    run(main)


def test_recordings_are_as_they_were_left(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        await open_cell(module, "Pink Floyd")
        v.show_recordings(True)
        # Left before they're read: nothing to keep.
        v.show_recordings(False)
        v.show_recordings(True)
        await until(lambda: not module._tasks)
        rows = module.rows
        assert rows is not None and rows.tree is not None
        assert (rows.tree.current, rows.view.content_y) == (-1, 0.0)
        # "Wish You Were Here" with its versions, and the last of them.
        rows._toggle(7)
        rows._select(10)
        assert not rows.view.held
        rows.view.content_y = -50.0
        count = len(rows.tree)
        v.show_recordings(False)
        v.show_recordings(True)
        # The library changes before they're read.
        module.collection_changed(await setup.service.collection())
        await until(lambda: not module._tasks)
        assert (len(rows.tree), rows.tree.current) == (count, 10)
        assert (rows.view.content_y, rows.view.held) == (-50.0, True)
        assert setup.selected[-1] is not None and setup.selected[-1].track
        # A key shows the row it selects.
        rows._navigate("up", 10)
        assert not rows.view.held

    run(main)


async def scrolled_off(module: BrowseModule) -> ReleaseRows:
    """An artist's recordings, scrolled away from the row selected."""
    await open_cell(module, "Pink Floyd")
    module.view.show_recordings(True)
    await until(lambda: not module._tasks)
    rows = module.rows
    assert rows is not None
    rows._select(1)
    rows.view.content_y = -150.0
    return rows


def test_recordings_read_twice_are_shown_once(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        rows = await scrolled_off(module)
        for shown in (False, True, False, True):
            v.show_recordings(shown)
        await until(lambda: not module._tasks)
        assert (rows.view.content_y, rows.view.held) == (-150.0, True)

    run(main)


def test_the_view_stays_when_the_library_changes(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        rows = await scrolled_off(module)
        # Slint's list goes to the top if all its rows are removed.
        removed: list[tuple[int, int]] = []
        cast(Any, rows.model).notify_row_removed = lambda s, c: removed.append((s, c))
        module.collection_changed(await setup.service.collection())
        await until(lambda: not module._tasks)
        assert (rows.view.content_y, rows.view.held) == (-150.0, True)
        assert removed == []
        # Without one of the recordings, and with it again.
        read = setup.service.artist_tracks
        for name, count in [("The Thin Ice", 7), ("", 8)]:

            async def without(artist: str, name: str = name) -> dict[int, str]:
                found = await read(artist)
                return {i: title for i, title in found.items() if title != name}

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(setup.service, "artist_tracks", without)
                module.collection_changed(await setup.service.collection())
                await until(lambda: not module._tasks)
            assert rows.model.row_count() == count
        assert removed == [(7, 1)]
        module._back()
        await open_cell(module, "Pink Floyd")
        await open_cell(module, "The Wall")
        rows._select(1)
        rows.view.content_y = -100.0
        module.collection_changed(await setup.service.collection())
        await until(lambda: not module._tasks)
        assert (rows.view.content_y, rows.view.held) == (-100.0, True)

    run(main)


def test_nothing_is_selected_while_hidden(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        rows = await scrolled_off(module)
        v.show_recordings(False)
        v.show_recordings(True)
        module.hidden()
        told = len(setup.selected)
        await until(lambda: not module._tasks)
        assert rows.tree is not None and rows.tree.current == 1
        assert len(setup.selected) == told
        module.shown()
        rows._select(2)
        assert len(setup.selected) == told + 1
        # The first list, made while it's hidden.
        module._back()
        module.rows = None
        await open_cell(module, "Pink Floyd")
        v.show_recordings(True)
        module.hidden()
        told = len(setup.selected)
        await until(lambda: not module._tasks)
        assert len(setup.selected) == told

    run(main)


def test_the_selected_track_is_told_again(library: Library) -> None:
    """When its page is shown again, and when rows before it are expanded."""

    async def main(setup: Setup, module: BrowseModule) -> None:
        await open_cell(module, "Pink Floyd")
        await open_cell(module, "The Wall")
        rows = module.rows
        assert rows is not None and rows.tree is not None
        tree = rows.tree
        rows._select(len(tree) - 1)
        track = setup.selected[-1]
        assert track is not None and track.track is not None
        module._show_top(Kind.RELEASES)
        await open_cell(module, "Abbey Road")
        assert setup.selected[-1] != track
        module._show_top(Kind.ARTISTS)
        assert module.view.title == "The Wall"
        assert setup.selected[-1] == track
        assert rows.tree is not None
        tree = rows.tree

        # The first disc, closed and opened: the track is further down.
        rows._toggle(0)
        closed = tree.current
        told = len(setup.selected)
        rows._expand_within(0)
        assert tree.current > closed
        assert rows.view.current == rows.model.view_row(tree.current)
        assert setup.selected[told:] == [track]

    run(main)


def test_closed_while_reading(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        await open_cell(module, "Pink Floyd")
        module.view.show_recordings(True)
        [reading] = module._tasks
        module.close()
        await asyncio.wait([reading])
        assert reading.cancelled()
        assert module.rows is None

    run(main)


def test_tracks_are_shown_from_the_first(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        await open_cell(module, "The Beatles")
        await open_cell(module, "Abbey Road")
        module._show_top(Kind.RELEASES)
        await open_cell(module, "The Wall")
        assert module.rows is not None
        module.rows.view.content_y = -300.0
        # The library changed: it stays there.
        module.collection_changed(setup.collection)
        await until(lambda: not module._tasks)
        assert module.rows.view.content_y == -300.0
        # Another page: from the first. The first page again: as it was.
        module._show_top(Kind.ARTISTS)
        assert module.view.title == "Abbey Road"
        assert module.rows.view.content_y == 0.0
        module._show_top(Kind.RELEASES)
        assert module.view.title == "The Wall"
        assert module.rows.view.content_y == -300.0
        # Opened again, it's from the first.
        module._back()
        await open_cell(module, "The Wall")
        assert module.rows.view.content_y == 0.0

    run(main)


def test_scrolling_and_navigating(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v, browse = module.view, module.browse
        v.visible_height = 230.0
        v.columns = 2
        module._resized()
        await open_cell(module, "Pink Floyd")
        assert v.content_height == 3 * 42 + 4 * 222
        # The rows on screen and those within a row's height.
        assert rows(module) == [
            "Album",
            ["Ambient Floyd", "The Wall"],
            ["Wish You Were Here"],
        ]
        v.content_y = -600.0
        module._scrolled()
        assert browse.y == 600.0
        assert rows(module)[0] == ["Wish You Were Here"]
        assert rows(module)[-1] == ["Singletons"]
        # The keys show the cell they select.
        module._navigate("home")
        assert (v.current, v.content_y) == (0, 0.0)
        module._navigate("down")
        assert (v.current, v.content_y) == (2, -(42 + 2 * 222 - 230.0))
        module._navigate("end")
        assert (v.current, v.content_y) == (4, -(v.content_height - 230.0))
        assert setup.selected[-1] == Context(artist="Pink Floyd")
        told = len(setup.selected)
        module._navigate("end")
        assert len(setup.selected) == told
        # Back to where it was.
        y = v.content_y
        await open_cell(module, "Singletons")
        assert v.content_y == 0
        # The empty grid's.
        module._scrolled()
        module._navigate("down")
        module._back()
        assert (v.content_y, v.current) == (y, 4)
        # Wider: the first cell on screen stays there.
        v.columns = 6
        module._resized()
        assert v.content_height == 3 * 42 + 3 * 222
        assert browse.y == v.content_height - 230.0
        assert cells(module)[-1] == "Singletons"
        # Higher: more rows.
        v.visible_height = 900.0
        module._resized()
        assert module.model.row_count() == 6

    run(main)


def test_the_filter(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        v = module.view
        module._search("year:1969")
        await module.search.wait()
        assert (cells(module), v.status) == (["The Beatles"], "1 artist")
        # A singleton's artist; releases don't have titles.
        module._search("title:Xtal")
        await module.search.wait()
        assert cells(module) == ["Unknown"]
        module._show_top(Kind.RELEASES)
        assert (rows(module), v.status) == ([], "Nothing found")
        # The last results stay.
        module._search("year:x")
        await module.search.wait()
        assert v.failed
        assert "x" in v.status
        module._show_top(Kind.ARTISTS)
        assert v.failed
        assert cells(module) == ["Unknown"]
        # Not on an artist's page, where it isn't.
        await open_cell(module, "Unknown")
        assert v.status == "1 singleton"
        module._search("")
        await module.search.wait()
        assert cells(module) == ["Singletons"]
        module._back()
        assert (v.status, v.failed) == ("5 artists", False)

    run(main)


def test_a_library_that_cant_be_searched(library: Library) -> None:
    async def fail(*args: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    async def main(setup: Setup, module: BrowseModule) -> None:
        service = cast(Any, setup.service)
        service.query_releases = fail
        module._search("wall")
        await module.search.wait()
        assert module.view.status == (
            "the library can't be searched: database is locked"
        )

    run(main)


def test_details_from_the_reader(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        cast(Any, setup.service).release_details_now = lambda ids: None
        v = module.view
        await open_cell(module, "The Beatles")
        await open_cell(module, "Abbey Road")
        assert (v.title, lines(module)) == ("", [])
        await until(lambda: v.title == "Abbey Road")
        module._back()
        # Too late for a page that's left.
        await open_cell(module, "Abbey Road")
        module._back()
        await until(lambda: not module._tasks)
        assert v.title == "The Beatles"

    run(main)


def wall_cover(library: Library) -> None:
    """The only cover file there is."""
    wall = library.music / "The Wall" / "cover.jpg"
    wall.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), "red").save(wall)


def covers(module: BrowseModule) -> dict[str, tuple[bool, int]]:
    """Whether each cell has a cover, and its width once it's loaded."""
    found = {}
    for number in range(module.model.row_count()):
        row = module.model.row_data(number)
        assert row is not None
        for cell in row["cells"]:
            found[cell["title"]] = cell["has-cover"], cell["cover"].width
    return found


def test_the_covers(library: Library) -> None:
    wall_cover(library)
    change(library, ("Abbey Road", "album"), artpath=None)

    async def main(setup: Setup, module: BrowseModule) -> None:
        module._show_top(Kind.RELEASES)
        module._type_selected(1)
        first = covers(module)
        assert first["Abbey Road"] == (False, 0)
        # Loading.
        assert first["The Wall"][0] and first["Ambient Floyd"][0]
        await until(
            lambda: (
                covers(module)["The Wall"][1] > 0
                and not covers(module)["Ambient Floyd"][0]
            )
        )
        assert covers(module)["The Wall"] == (True, 40)
        assert module.measurements().endswith("covers loaded: 1, cached: 1 (0.0 MiB)")
        await open_cell(module, "The Wall")
        await until(lambda: module.view.cover.width == 40)
        assert module.view.has_cover
        module._back()
        await open_cell(module, "Abbey Road")
        assert (module.view.has_cover, module.view.cover.width) == (False, 0)
        # Loaded for a page that's left.
        module._page_cover_loaded(library.albums["The Wall", "album"])
        assert module.view.cover.width == 0

    run(main)


def test_hidden_and_shown_again(library: Library) -> None:
    wall_cover(library)

    async def main(setup: Setup, module: BrowseModule) -> None:
        module._show_top(Kind.RELEASES)
        # Hidden before its covers were loaded.
        module.hidden()
        module.model.covers.drop()
        module.shown()
        await until(lambda: covers(module)["The Wall"][1] == 40)
        await open_cell(module, "The Wall")
        await until(lambda: module.view.cover.width == 40)
        module.hidden()
        module.drop_caches()
        assert module.model.covers.cached == (0, 0)
        assert module.page_covers.cached == (0, 0)
        assert module.view.cover.width == 0
        assert len(module.browse.releases) == 0
        module.shown()
        await until(lambda: module.view.cover.width == 40)
        module._back()
        module.hidden()
        module.drop_caches()
        assert rows(module) == []
        # What the view says before it's shown makes no rows.
        module._scrolled()
        module._resized()
        assert rows(module) == []
        module.shown()
        assert "The Wall" in cells(module)

    run(main)


def test_the_library_changes(library: Library) -> None:
    async def main(setup: Setup, module: BrowseModule) -> None:
        async def changed() -> None:
            module.collection_changed(await setup.service.collection())
            await until(lambda: not module._tasks)

        v = module.view
        v.query = "artpath::."  # As typed, before the module was made.
        await open_cell(module, "Pink Floyd")
        await open_cell(module, "The Wall")
        assert module.rows is not None and module.rows.tree is not None
        module.rows._toggle(0)
        change(library, ("The Wall", "album"), album="Is There", year=1980)
        await changed()
        # Its details are the new ones, its rows as they were.
        assert (v.page, v.title) == ("tracks", "Is There")
        assert lines(module)[0] == "1980 · Album"
        assert len(module.rows.tree) == 4
        await module.search.wait()
        assert module.browse.found is not None
        remove(library, ("The Wall", "album"))
        await changed()
        assert (v.page, v.title) == ("artist", "Pink Floyd")
        assert "Is There" not in cells(module)
        # Two changes at once: only the last one's read.
        collection = await setup.service.collection()
        module.collection_changed(setup.collection)
        module.collection_changed(collection)
        await until(lambda: not module._tasks)
        assert module.browse.collection is collection

    run(main)


def test_a_module_without_its_library_yet(library: Library) -> None:
    async def main(setup: Setup) -> None:
        module = BrowseModule(setup.services, setup.ui)
        module._select(0)
        module._activate(0)
        module._navigate("down")
        module._menu(0, "append")
        module._scrolled()
        module._resized()
        module._back()
        module.prepare_autoscroll()
        await asyncio.sleep(0)
        assert setup.actions.calls == []
        assert module.view.page == "releases"
        # A page of tracks can't be opened, but the collection may be gone.
        module._open_artist(0)
        module.collection_changed(setup.collection)
        await until(lambda: not module._tasks)
        assert cells(module) != []
        module.close()

    run_with_library(main)


class Mirror(GridModel):
    """Keeps the rows as Slint does: by what it's told."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.kept: list[float] = []

    def _y(self, row: int) -> float:
        data = self.row_data(row)
        assert data is not None
        return float(data["y"])

    def notify_row_added(self, start: int, count: int) -> None:
        self.kept[start:start] = [self._y(start + n) for n in range(count)]
        assert len(self.kept) == self.row_count()

    def notify_row_removed(self, start: int, count: int) -> None:
        del self.kept[start : start + count]
        assert len(self.kept) == self.row_count()


def test_the_window_of_rows(library: Library) -> None:
    """Wherever it's scrolled to, the model has told of the rows there."""

    async def main(setup: Setup, module: BrowseModule) -> None:
        browse = module.browse
        module._show_top(Kind.RELEASES)
        browse.set_columns(1)
        model = Mirror(browse, module.model.covers)
        model.show(0.0, 300.0)
        grid = browse.grid
        chance = random.Random(1)
        y = 0.0
        for _ in range(300):
            y += chance.uniform(-250, 250) if chance.random() < 0.8 else 0
            y = y if chance.random() < 0.9 else chance.uniform(0, grid.height)
            y = max(0.0, min(y, grid.height))
            height = chance.choice([50.0, 300.0, 700.0])
            model.scroll(y, height)
            rows = grid.rows_between(y - 222, y + height + 222)
            assert model.window == rows
            assert model.kept == [grid.tops[row] for row in rows]
            assert set(model._cells) == set(rows)

    run(main)


def test_the_rows_of_an_empty_library() -> None:
    from roquette.modules.browse import Browse

    async def load(ids: Iterable[int]) -> dict[int, ReleaseText]:
        return {}

    browse = Browse(load, lambda cells: None)
    model = GridModel(browse, cast(Any, None))
    model.show(0.0, 100.0)
    assert model.row_count() == 0
    assert model.row_data(0) is None
    model.cells_loaded([0])
