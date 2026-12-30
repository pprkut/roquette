# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import asyncio
import random
from collections.abc import Callable, Collection, Coroutine, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from roquette.library.index import PlaylistItem, ReleaseText, TrackText
from roquette.library.recordings import VersionText
from roquette.library.statistics import TrackStatistics
from roquette.queue.layout import Kind, Layout
from roquette.queue.pane import Change, Marker, PlaylistPane, Row, format_plays
from roquette.queue.playlist import Entry, Playlist, runs


class FakeTexts:
    """The library's text reads; `now` decides whether the reads on the
    event loop's thread work, `gone` are tracks (or releases) not in the
    library."""

    def __init__(self) -> None:
        self.now = True
        self.gone: set[int] = set()
        self.titles: dict[int, str] = {}
        self.reads: list[list[int]] = []
        self.played: dict[int, TrackStatistics] = {}
        # Rated, and not in the database yet.
        self.rated: dict[int, int] = {}

    def text(self, ids: Iterable[int]) -> dict[int, TrackText]:
        return {
            i: TrackText(self.titles.get(i, f"T{i}"), f"A{i}", "R", "A1", 1, i, 61.0)
            for i in ids
            if i not in self.gone
        }

    async def track_text(self, ids: Iterable[int]) -> dict[int, TrackText]:
        wanted = list(ids)
        self.reads.append(wanted)
        return self.text(wanted)

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None:
        return self.text(ids) if self.now else None

    def releases(self, ids: Iterable[int]) -> dict[int, ReleaseText]:
        return {
            i: ReleaseText(f"R{i}", "A1", 2001, Path(f"/c/{i}.jpg"), 1970 + i)
            for i in ids
            if i not in self.gone
        }

    async def release_text(self, ids: Iterable[int]) -> dict[int, ReleaseText]:
        return self.releases(ids)

    def release_text_now(self, ids: Iterable[int]) -> dict[int, ReleaseText] | None:
        return self.releases(ids) if self.now else None

    def versions(self, ids: Iterable[int]) -> dict[int, VersionText]:
        return {
            i: VersionText(
                i, f"R{i}", "", "", f"T{i}", "A1", "FLAC", 16, 44100, 900_000, 60.0 + i
            )
            for i in ids
            if i not in self.gone
        }

    async def version_text(self, ids: Iterable[int]) -> dict[int, VersionText]:
        return self.versions(ids)

    def version_text_now(self, ids: Iterable[int]) -> dict[int, VersionText] | None:
        return self.versions(ids) if self.now else None

    def new_ratings(self, ids: Iterable[int]) -> dict[int, int]:
        return {i: self.rated[i] for i in ids if i in self.rated}

    async def statistics(self, ids: Iterable[int]) -> dict[int, TrackStatistics]:
        return {i: self.played.get(i, TrackStatistics()) for i in ids}

    def statistics_now(self, ids: Iterable[int]) -> dict[int, TrackStatistics] | None:
        if not self.now:
            return None
        return {i: self.played.get(i, TrackStatistics()) for i in ids}


def entry(item: int, album: int) -> Entry:
    return Entry(PlaylistItem(item, album, 1, item, f"/m/{item:02} x.flac".encode()))


def entries(*ids: int) -> list[Entry]:
    """Singletons: a row each."""
    return [entry(i, 0) for i in ids]


def on_releases(*albums: int) -> list[Entry]:
    """Tracks 1, 2, … of these releases."""
    return [entry(n, album) for n, album in enumerate(albums, 1)]


def run(test: Callable[[], Coroutine[Any, Any, None]]) -> None:
    asyncio.run(test())


def make(
    *ids: int, texts: FakeTexts | None = None
) -> tuple[PlaylistPane, list[list[int]]]:
    loaded: list[list[int]] = []
    pane = PlaylistPane(texts or FakeTexts(), loaded.append)
    pane.update(entries(*ids))
    return pane, loaded


def grouped(*albums: int) -> tuple[PlaylistPane, list[list[int]]]:
    """The pane with tracks 1, 2, … of these releases."""
    pane, loaded = make()
    pane.update(on_releases(*albums))
    return pane, loaded


def titles(pane: PlaylistPane) -> list[str]:
    return [pane.row(r).title for r in range(len(pane))]


def test_a_line_for_each_entry() -> None:
    async def test() -> None:
        pane, _ = make(1, 2, 3)
        assert titles(pane) == ["T1", "T2", "T3"]
        row = pane.row(0)
        assert (row.kind, row.length, row.marker) == (Kind.SINGLE, "1:01", Marker.NONE)
        assert not row.selected and not row.missing
        assert pane.row(0).key == pane.row(0).key != pane.row(1).key

    run(test)


def test_the_text_is_read_for_the_rows_shown() -> None:
    """A block around the row shown, not every entry's; read through the
    reader while it can't be read right away, and the rows shown without
    it are told of once it has arrived."""

    async def test() -> None:
        texts = FakeTexts()
        texts.now = False
        pane, loaded = make(*range(1, 201), texts=texts)
        assert pane.row(0).title == ""
        await asyncio.sleep(0.01)
        assert texts.reads == [list(range(1, 65))]
        assert loaded == [[0], [0]]
        assert pane.row(0).title == "T1"
        assert len(pane.tracks) == 64

    run(test)


def test_a_track_not_in_the_library_shows_its_file() -> None:
    async def test() -> None:
        texts = FakeTexts()
        texts.gone = {2}
        pane, _ = make(1, 2, texts=texts)
        row = pane.row(1)
        assert row.missing and row.title == "02 x.flac"
        assert row.detail == "not in the library"

    run(test)


def test_the_library_changed() -> None:
    """The text from before is shown until it's read again."""

    async def test() -> None:
        texts = FakeTexts()
        pane, loaded = make(*range(1, 401), texts=texts)
        pane.row(300)
        texts.titles[301] = "New"
        texts.now = False
        assert pane.library_changed() == range(172, 400)
        assert pane.row(300).title == "T301"
        await asyncio.sleep(0.01)
        assert loaded[-1] == [300]
        assert pane.row(300).title == "New"

    run(test)


def test_a_track_deleted_while_the_library_is_locked() -> None:
    """Its text comes through the reader, which doesn't find it: the row
    is told of, and shows the file instead of the text from before."""

    async def test() -> None:
        texts = FakeTexts()
        pane, loaded = make(1, 2, texts=texts)
        assert pane.row(1).title == "T2"
        await asyncio.sleep(0)
        texts.gone = {2}
        texts.now = False
        pane.library_changed()
        assert pane.row(1).title == "T2"
        await asyncio.sleep(0.01)
        # Of the text and of the statistics.
        assert loaded == [[1], [1]]
        row = pane.row(1)
        assert row.missing and row.title == "02 x.flac"
        assert not pane._waiting

    run(test)


def test_a_row_first_read_while_the_library_is_locked() -> None:
    async def test() -> None:
        texts = FakeTexts()
        texts.gone = {2}
        texts.now = False
        pane, loaded = make(1, 2, texts=texts)
        assert pane.row(1).title == ""
        await asyncio.sleep(0.01)
        assert loaded == [[1], [1]]
        assert pane.row(1).missing

    run(test)


def test_update_says_what_changed() -> None:
    async def test() -> None:
        pane, _ = make()
        a, b, c, d, e = entries(1, 2, 3, 4, 5)
        assert pane.update([a, b, c]) == Change(0, 0, 3)
        assert pane.update([a, b, c]) is None
        assert pane.update([a, b, c, d]) == Change(3, 0, 1)
        assert pane.update([a, c, d]) == Change(1, 1, 0)
        # A move: the rows between.
        assert pane.update([c, d, a]) == Change(0, 3, 3)
        assert pane.update([c, e, d, a]) == Change(1, 0, 1)
        assert pane.update([]) == Change(0, 4, 0)
        # The same track twice is two entries.
        f, g = entries(1, 1)
        assert pane.update([f, g]) == Change(0, 0, 2)
        assert pane.update([g]) == Change(0, 1, 0)

    run(test)


def test_marker() -> None:
    async def test() -> None:
        pane, _ = make(1, 2, 3)
        first, second = pane.entries[0], pane.entries[1]
        assert pane.set_marker(second, Marker.PLAYING) == [1]
        assert pane.row(1).marker == Marker.PLAYING
        assert pane.set_marker(second, Marker.PLAYING) == []
        assert pane.set_marker(first, Marker.PAUSED) == [0, 1]
        assert pane.row(1).marker == Marker.NONE
        assert pane.set_marker(None, Marker.PLAYING) == [0]
        assert pane.marker is Marker.NONE
        # One that isn't in the pane (removed, playing on).
        gone = entries(9)[0]
        assert pane.set_marker(gone, Marker.PLAYING) == []

    run(test)


def selected(pane: PlaylistPane) -> list[int]:
    return pane.selected_indices()


def test_selecting_with_the_mouse() -> None:
    async def test() -> None:
        pane, _ = make(*range(10))
        assert pane.press(2) == [2]
        assert pane.release(2) == []
        assert pane.press(5, shift=True) == [3, 4, 5]
        assert selected(pane) == [2, 3, 4, 5] and pane.focus_row == 5
        # From the anchor again.
        assert pane.press(0, shift=True) == [0, 1, 3, 4, 5]
        assert selected(pane) == [0, 1, 2]
        assert pane.press(7, ctrl=True) == [7]
        # Taken out once it's released (it could be dragged meanwhile).
        assert pane.press(1, ctrl=True) == []
        assert pane.release(1, ctrl=True) == [1]
        assert selected(pane) == [0, 2, 7]
        # Ctrl+Shift adds the range from the anchor (row 1).
        pane.press(3, ctrl=True, shift=True)
        assert selected(pane) == [0, 1, 2, 3, 7]
        # Pressed on the selection, it stays (to be dragged); released,
        # the row is selected alone.
        assert pane.press(2) == []
        assert selected(pane) == [0, 1, 2, 3, 7]
        assert pane.release(2) == [0, 1, 3, 7]
        assert selected(pane) == [2]
        assert pane.press(20) == []

    run(test)


def test_the_menu_selects_the_row_unless_its_selected() -> None:
    async def test() -> None:
        pane, _ = make(*range(5))
        pane.press(1)
        pane.press(3, shift=True)
        assert pane.select_for_menu(2) == []
        assert pane.release(2) == []
        assert selected(pane) == [1, 2, 3]
        assert pane.select_for_menu(4) == [1, 2, 3, 4]

    run(test)


def test_selecting_with_the_keyboard() -> None:
    async def test() -> None:
        pane, _ = make(*range(30))
        assert pane.navigate("down") == [0]
        assert pane.navigate("down") == [0, 1]
        assert pane.navigate("page-down", 10) == [1, 11]
        assert pane.navigate("up", shift=True) == [10]
        assert selected(pane) == [10, 11] and pane.focus_row == 10
        pane.navigate("end", shift=True)
        assert selected(pane) == list(range(11, 30))
        pane.navigate("home")
        assert selected(pane) == [0]
        pane.navigate("up")
        assert pane.focus_row == 0
        pane.navigate("page-up", 10)
        assert pane.focus_row == 0
        pane.navigate("select-all")
        assert selected(pane) == list(range(30))
        empty, _ = make()
        assert empty.navigate("down") == []

    run(test)


def test_selecting_many_rows_tells_of_the_rows_around_the_ones_shown() -> None:
    """Not of every row: they're read with their selection when they're
    shown."""

    async def test() -> None:
        pane, _ = make(*range(2000))
        pane.row(1000)
        assert pane.navigate("select-all") == list(range(872, 1128))
        assert len(pane.selected) == 2000
        # Shown now: the rows around row 0.
        assert pane.row(0).selected
        assert pane.navigate("home") == list(range(1, 128))
        assert selected(pane) == [0]

    run(test)


def test_the_selection_stays_with_its_entries() -> None:
    async def test() -> None:
        pane, _ = make(1, 2, 3, 4)
        a, b, c, d = pane.entries
        pane.press(1)
        pane.press(2, ctrl=True)
        pane.update([b, c, a, d])
        assert selected(pane) == [0, 1] and pane.focus_row == 1
        # Removed by another way than the pane's: the focus goes to the
        # entry after them, and nothing else is selected.
        pane.update([a, d])
        assert selected(pane) == [] and pane.focus is a

    run(test)


def test_removing_selects_the_entry_after() -> None:
    async def test() -> None:
        playlist = Playlist()
        playlist.append(entries(*range(8)))
        pane, _ = make()
        pane.update(playlist.entries)
        pane.press(2)
        pane.press(4, ctrl=True)
        pane.press(5, ctrl=True)
        assert pane.removal() == [2, 4, 5]
        playlist.remove([2, 4, 5])
        pane.update(playlist.entries)
        # Was row 6.
        assert selected(pane) == [3] and pane.focus_row == 3
        assert pane.row(3).title == "T6"
        pane.navigate("end")
        playlist.remove(pane.removal())
        pane.update(playlist.entries)
        assert selected(pane) == [3] and pane.focus_row == 3

    run(test)


def test_removing_selects_the_entry_after_when_the_focus_stays() -> None:
    """The focus is on a row Ctrl took out of the selection."""

    async def test() -> None:
        playlist = Playlist()
        playlist.append(entries(*range(8)))
        pane, _ = make()
        pane.update(playlist.entries)
        pane.press(2)
        pane.press(4, ctrl=True)
        pane.press(2, ctrl=True)
        pane.release(2, ctrl=True)
        assert selected(pane) == [4] and pane.focus_row == 2
        playlist.remove(pane.removal())
        pane.update(playlist.entries)
        # Was row 5.
        assert selected(pane) == [4] and pane.focus_row == 4
        assert pane.row(4).title == "T5"

    run(test)


def test_moving_the_selection() -> None:
    async def test() -> None:
        playlist = Playlist()
        playlist.append(entries(*range(5)))
        pane, _ = make()
        pane.update(playlist.entries)
        assert pane.moved(1) is None
        pane.press(1)
        pane.press(2, shift=True)
        assert pane.moved(-1) == ([1, 2], 0)
        playlist.move(*pane.moved(1) or ([], 0))
        pane.update(playlist.entries)
        assert titles(pane) == ["T0", "T3", "T1", "T2", "T4"]
        assert selected(pane) == [2, 3]
        playlist.move(*pane.moved(1) or ([], 0))
        pane.update(playlist.entries)
        assert selected(pane) == [3, 4]
        assert pane.moved(1) is None
        # Apart, they're moved together.
        pane.press(0)
        pane.press(4, ctrl=True)
        assert pane.moved(1) == ([0, 4], 5)
        assert pane.moved(-1) == ([0, 4], 0)

    run(test)


def test_what_a_drag_moves() -> None:
    async def test() -> None:
        pane, _ = make(*range(5))
        pane.press(1)
        pane.press(3, ctrl=True)
        assert pane.dragged(pane.entries[3]) == [1, 3]
        assert pane.dragged(pane.entries[2]) == [2]
        assert pane.dragged(entries(9)[0]) == []

    run(test)


def test_ctrl_on_a_selected_row_takes_it_out_once_its_released() -> None:
    """Until then, a Ctrl+drag from it copies the whole selection."""

    async def test() -> None:
        pane, _ = make(*range(8))
        pane.press(2)
        pane.press(5, shift=True)
        assert pane.press(3, ctrl=True) == []
        assert pane.dragged(pane.entries[3]) == [2, 3, 4, 5]
        assert pane.release(3, ctrl=True) == [3]
        assert selected(pane) == [2, 4, 5] and pane.focus_row == 3
        # Dragged instead: nothing is released.
        pane.press(4, ctrl=True)
        assert pane.dragged(pane.entries[4]) == [2, 4, 5]
        assert selected(pane) == [2, 4, 5]

    run(test)


def test_a_row_pressed_and_removed_before_its_released() -> None:
    async def test() -> None:
        pane, _ = make(1, 2, 3)
        pane.press(0)
        pane.press(1, ctrl=True)
        # Pressed on the selection: selected alone once released ...
        assert pane.press(1) == []
        # ... unless it's gone by then.
        a, _b, c = pane.entries
        pane.update([a, c])
        assert pane.release(1) == []
        assert pane.selected_indices() == [0]

    run(test)


def test_shift_without_an_anchor_selects_the_row() -> None:
    """Nothing clicked yet: the range starts at the row itself."""

    async def test() -> None:
        pane, _ = make(1, 2, 3)
        assert pane.press(1, shift=True) == [1]
        assert pane.press(2, shift=True) == [2]
        assert pane.selected_indices() == [1, 2]
        # With the keys, at the first.
        pane, _ = make(1, 2, 3)
        assert pane.navigate("down", shift=True) == [0]
        assert pane.navigate("down", shift=True) == [1]

    run(test)


def test_text_for_an_entry_removed_meanwhile() -> None:
    """Arrives without a row to update."""

    async def test() -> None:
        texts = FakeTexts()
        texts.now = False
        pane, loaded = make(1, 2, texts=texts)
        pane.row(0)
        pane.row(1)
        pane.update(pane.entries[1:])
        # Not kept while it's read: the read may never arrive.
        assert {text_id for _, text_id in pane._waiting} == {2}
        await asyncio.sleep(0.01)
        assert loaded == [[0], [0]]

    run(test)


# Grouped by release


def kinds(pane: PlaylistPane) -> list[tuple[Kind, str]]:
    return [(Kind(row.kind), row.title) for row in map(pane.row, range(len(pane)))]


def test_entries_are_grouped_by_release() -> None:
    """A header for two or more after one another; one on its own shows
    its release itself."""

    async def test() -> None:
        pane, _ = grouped(5, 5, 6, 5, 0, 0, 7, 7)
        header, track, single = Kind.HEADER, Kind.TRACK, Kind.SINGLE
        assert kinds(pane) == [
            (header, "R5"),
            (track, "T1"),
            (track, "T2"),
            (single, "T3"),
            (single, "T4"),
            (single, "T5"),
            (single, "T6"),
            (header, "R7"),
            (track, "T7"),
            (track, "T8"),
        ]
        # The year of the original release.
        assert pane.row(0).detail == "A1 · 1975"
        # The artist only where it isn't the album artist.
        assert [pane.row(r).detail for r in (1, 2, 3)] == ["", "A2", "A3 · R"]
        assert [pane.row(r).number for r in (1, 2, 3)] == ["1", "2", ""]
        # Each row is another one to the view.
        assert len({pane.row(r).key for r in range(len(pane))}) == len(pane)
        # A cover where the release shows; a singleton has none.
        covers = [pane.cover(r) for r in range(len(pane))]
        assert [c[0] if c else 0 for c in covers] == [5, 0, 0, 6, 5, 0, 0, 7, 0, 0]
        assert covers[0] == (5, Path("/c/5.jpg"))
        assert pane.plain_text(0) == "A1 – R5"
        assert pane.plain_text(2) == "A2 – T2"

    run(test)


@pytest.mark.parametrize(
    ("statistics", "text"),
    [
        ((0, 0), ""),
        ((1, 0), "1 play"),
        ((1234, 0), "1,234 plays"),
        ((12, datetime(2026, 3, 4, 12).timestamp()), "12 plays, last 4 Mar 2026"),
        ((0, datetime(2026, 12, 31, 12).timestamp()), "played 31 Dec 2026"),
        ((2, 1e30), "2 plays"),
    ],
)
def test_format_plays(statistics: tuple[int, float], text: str) -> None:
    assert format_plays(*statistics) == text


def test_ratings_and_plays() -> None:
    """Read again for the tracks rated or played; their rows (one track
    can be in several) are told of."""

    async def test() -> None:
        texts = FakeTexts()
        texts.played = {1: TrackStatistics(7, 3)}
        pane, _ = make(texts=texts)
        pane.update([entry(1, 5), entry(2, 5), entry(1, 0)])
        assert [pane.row(r).rating for r in range(4)] == [0, 7, 0, 7]
        assert pane.row(1).detail == "3 plays"
        assert pane.row(3).detail == "A1 · R · 3 plays"
        texts.played = {1: TrackStatistics(0, 4), 2: TrackStatistics(2)}
        assert pane.statistics_changed([1, 99]) == [1, 3]
        assert pane.row(1).rating == 0 and pane.row(1).detail == "4 plays"
        # Not told of: not read again.
        assert pane.row(2).rating == 0
        texts.now = False
        assert pane.statistics_changed([2]) == [2]
        assert pane.row(2).rating == 0
        await asyncio.sleep(0.01)
        assert pane.row(2).rating == 2

    run(test)


def test_a_release_that_is_gone() -> None:
    async def test() -> None:
        texts = FakeTexts()
        texts.gone = {5}
        pane, _ = make(texts=texts)
        pane.update(on_releases(5, 5))
        row = pane.row(0)
        assert row.missing and row.title == "Not in the library"
        assert pane.cover(0) is None
        assert pane.plain_text(0) == "01 x.flac\n02 x.flac"

    run(test)


def test_headers_read_through_the_reader() -> None:
    async def test() -> None:
        texts = FakeTexts()
        texts.now = False
        pane, loaded = make(texts=texts)
        pane.update(on_releases(5, 5, 6))
        assert pane.row(0).title == "" and pane.cover(0) is None
        # An entry before it, meanwhile: told of where it is then.
        pane.update([*entries(9), *pane.entries])
        await asyncio.sleep(0.01)
        assert loaded == [[1]]
        assert pane.row(1).title == "R5"
        # The header waits; its group loses its first track, which was
        # its entry: the new header is a row of its own.
        pane.library_changed()
        pane.row(1)
        pane.update([*pane.entries[:1], *pane.entries[2:]])
        loaded.clear()
        await asyncio.sleep(0.01)
        assert loaded == []

    run(test)


def test_covers_loaded_later() -> None:
    """The rows waiting are told of where they are by then, headers only
    while they are."""

    async def test() -> None:
        pane, loaded = grouped(5, 5, 6, 5)
        for row in (0, 4):
            pane.wait_for_cover(row, 5)
        first, *rest = pane.entries
        added = entries(9)
        pane.update([*added, first, *rest])
        pane.cover_loaded(5)
        assert loaded == [[1, 5]]
        pane.cover_loaded(5)
        assert loaded == [[1, 5]]
        # No longer a group: that row is a new one, not the header.
        pane.wait_for_cover(1, 5)
        pane.update([*added, first, *rest[1:]])
        pane.cover_loaded(5)
        assert loaded == [[1, 5]]

    run(test)


def test_changes_of_groups() -> None:
    """Rows of the entries next to the ones changed, where they're in
    another group now; the rest stays."""

    async def test() -> None:
        pane, _ = make()
        a, b, c, d = on_releases(5, 5, 5, 5)
        other = entry(9, 6)
        assert pane.update([a]) == Change(0, 0, 1)
        # On its own before: a header and two tracks.
        assert pane.update([a, b]) == Change(0, 1, 3)
        # Its group goes on: only the row added.
        assert pane.update([a, b, c]) == Change(3, 0, 1)
        assert pane.update([a, b, c, d]) == Change(4, 0, 1)
        # Split in two: the first stays as it is.
        assert pane.update([a, b, other, c, d]) == Change(3, 0, 2)
        assert pane.update([a, b, c, d]) == Change(3, 2, 0)
        # The header is of another entry's group.
        assert pane.update([b, c, d]) == Change(0, 2, 1)
        assert pane.update([d]) == Change(0, 4, 1)
        assert pane.update([]) == Change(0, 1, 0)

    run(test)


def described(
    entries: list[Entry],
    expanded: Collection[Entry] = (),
    versions: Mapping[int, tuple[int, ...]] | None = None,
) -> list[tuple[Kind, int]]:
    """The rows, worked out from the live playlist's runs, with the
    versions of the entries expanded."""
    rows = []
    for block in runs(entries):
        if len(block) > 1:
            rows.append((Kind.HEADER, id(block[0])))
        for e in block:
            rows.append((Kind.TRACK if len(block) > 1 else Kind.SINGLE, id(e)))
            if versions is not None and e in expanded:
                rows += [(Kind.VERSION, id(e))] * len(versions.get(e.item.id, ()))
    return rows


def test_any_change_gives_the_rows() -> None:
    """Whatever changes, the rows the view keeps, with the ones removed
    and inserted, are the rows of the entries; and rows and entries map to
    each other."""

    async def test() -> None:
        rng = random.Random(10)
        pane, _ = make()
        now: list[Entry] = []
        rows: list[tuple[Kind, int]] = []
        # Every third track has versions, two or three.
        versions = {n: tuple(range(2 + n // 3 % 2)) for n in range(0, 3000, 3)}
        expanded: set[Entry] = set()
        for step in range(3000):
            now = list(now)
            at = rng.randint(0, len(now))
            action = rng.choice(["insert", "remove", "move", "release", "toggle"])
            some = rng.randint(1, 4)
            if action == "insert" and len(now) < 25:
                now[at:at] = [entry(step, rng.randint(0, 3)) for _ in range(some)]
            elif action == "remove":
                del now[at : at + some]
            elif action == "move":
                moved = now[at : at + some]
                del now[at : at + some]
                to = rng.randint(0, len(now))
                now[to:to] = moved
            elif action == "toggle" and now:
                toggled = rng.choice(now)
                change = pane.toggle(toggled)
                assert (change is None) == (toggled.item.id not in versions)
                if change is not None:
                    expanded ^= {toggled}
                    start, removed, inserted = change
                    new = described(now, expanded, versions)
                    rows[start : start + removed] = new[start : start + inserted]
                assert rows == described(now, expanded, versions)
            elif now:
                # The library has it on another release now, or it's
                # another version.
                changed = rng.choice(now)
                changed.item = changed.item._replace(
                    id=rng.randint(0, step), album_id=rng.randint(0, 3)
                )
            change = pane.update(now, versions)
            if change is not None:
                start, removed, inserted = change
                new = described(now, expanded, versions)[start : start + inserted]
                rows[start : start + removed] = new
            assert rows == described(now, expanded, versions)
            assert len(pane) == len(rows)
            for row, (kind, entry_id) in enumerate(rows):
                found = pane.entry(row)
                assert found is not None and id(found) == entry_id
                assert pane._layout.place(row).kind is kind
                if kind in (Kind.TRACK, Kind.SINGLE):
                    assert pane.row_of(found) == row

    run(test)


def test_layout_of_nothing() -> None:
    layout = Layout()
    assert len(layout) == layout.top(0) == 0


def test_ratings_while_the_library_is_locked() -> None:
    """A rating shows before the statistics can be read, with the plays
    from before, on a row that hasn't read its own yet too."""

    async def test() -> None:
        texts = FakeTexts()
        texts.played = {1: TrackStatistics(7, 3)}
        pane, _ = make(1, 2, 3, texts=texts)
        assert [pane.row(r).rating for r in range(3)] == [7, 0, 0]
        texts.now = False
        texts.rated = {1: 4}
        assert pane.statistics_changed([1]) == [0]
        assert (pane.row(0).rating, pane.row(0).detail) == (4, "A1 · R · 3 plays")
        # Read at last: what's in the database.
        texts.played, texts.rated = {1: TrackStatistics(4, 5)}, {}
        await asyncio.sleep(0.01)
        assert (pane.row(0).rating, pane.row(0).detail) == (4, "A1 · R · 5 plays")

        pane, _ = make(1, 2, texts=texts)
        assert pane.row(1).rating == 0
        texts.rated = {2: 9, 99: 1}
        assert pane.statistics_changed([2, 99]) == [1]
        assert pane.row(1).rating == 9
        # Nothing is kept for a track that isn't shown.
        assert pane.statistics.kept(99) is None

    run(test)


def test_what_a_row_is_as_text() -> None:
    async def test() -> None:
        texts = FakeTexts()
        pane, _ = make(1, 2, texts=texts)
        texts.gone = {2}
        texts.now = False
        assert pane.plain_text(0) == pane.plain_text(1) == ""
        await asyncio.sleep(0.01)
        assert pane.plain_text(0) == "A1 – T1"
        assert pane.plain_text(1) == "02 x.flac"
        pane.tracks.keep(1, TrackText("T1", "", "", "", 1, 1, 61.0))
        assert pane.plain_text(0) == "T1"

    run(test)


def test_shift_after_a_header_keeps_its_group() -> None:
    async def test() -> None:
        # Rows: 0 single, 1 header, 2-5 tracks, 6 single.
        pane, _ = grouped(4, 5, 5, 5, 5, 6)
        pane.press(1)
        pane.release(1)
        pane.navigate("down", shift=True)
        assert selected(pane) == [1, 2, 3, 4, 5]
        assert pane.index(pane.focus) == 5
        # Back to the group, then on from its other end.
        pane.navigate("up", shift=True)
        assert selected(pane) == [1, 2, 3, 4]
        pane.navigate("up", shift=True)
        assert selected(pane) == [0, 1, 2, 3, 4]
        pane.press(6, shift=True)
        assert selected(pane) == [1, 2, 3, 4, 5]
        pane.press(0, shift=True)
        assert selected(pane) == [0, 1, 2, 3, 4]
        pane.press(3, shift=True)
        assert selected(pane) == [1, 2, 3, 4]
        # Some of the group removed: what's left of it.
        kept = [e for n, e in enumerate(pane.entries) if n not in (1, 4)]
        pane.update(kept)
        pane.press(4, shift=True)
        assert selected(pane) == [1, 2, 3]
        # Without an anchor, the group clicked is one.
        pane, _ = grouped(4, 5, 5, 6)
        pane.press(1, shift=True)
        pane.navigate("up", shift=True)
        assert selected(pane) == [0, 1, 2]

    run(test)


def test_shift_goes_on_from_a_header() -> None:
    """From the end of its group farther from the anchor."""

    async def test() -> None:
        # Rows: 0 header, 1-3; 4 header, 5-8; 9 header, 10-11.
        pane, _ = grouped(*[4] * 3, *[5] * 4, *[6] * 2)

        def after(anchor: int, header: int, *keys: str) -> list[int]:
            pane.press(anchor)
            pane.release(anchor)
            pane.press(header, shift=True)
            pane.release(header, shift=True)
            for key in keys:
                pane.navigate(key, 2, shift=True)
            return selected(pane)

        assert after(1, 4) == list(range(7))
        assert after(1, 4, "down") == list(range(8))
        assert after(1, 4, "up") == list(range(6))
        assert after(1, 4, "page-down") == list(range(8))
        # The anchor below: the group's first entry is the end moved.
        assert after(11, 4) == [3, 4, 5, 6, 7, 8]
        assert after(11, 4, "up") == [2, 3, 4, 5, 6, 7, 8]
        assert after(11, 4, "down") == [4, 5, 6, 7, 8]
        # In the group: all of it is the anchor from then on.
        assert after(6, 4, "down") == [3, 4, 5, 6, 7]
        assert after(6, 4, "up") == [2, 3, 4, 5, 6]
        # From header to header.
        assert after(0, 4, "down") == list(range(8))
        assert after(9, 4, "up") == [2, 3, 4, 5, 6, 7, 8]
        # Without Shift, from there too.
        after(1, 4)
        pane.navigate("down")
        assert selected(pane) == [7]

    run(test)


def test_a_header_stands_for_its_group() -> None:
    async def test() -> None:
        # Rows: 0 single, 1 header, 2-4 tracks, 5 single.
        pane, _ = grouped(4, 5, 5, 5, 6)
        assert pane.press(1) == [2, 3, 4]
        assert selected(pane) == [1, 2, 3] and pane.focus_row == 2
        assert pane.focus_top == 1
        # Released: nothing else was selected.
        assert pane.release(1) == []
        # With Ctrl it's taken out once it's released, or added.
        assert pane.press(1, ctrl=True) == []
        assert pane.release(1, ctrl=True) == [2, 3, 4]
        pane.press(0)
        assert pane.press(1, ctrl=True) == [2, 3, 4]
        assert selected(pane) == [0, 1, 2, 3]
        # Pressed on the selection, it's selected alone once released.
        assert pane.press(1) == []
        assert pane.release(1) == [0]
        # Shift, to its far end, from above and below.
        pane.press(0)
        pane.press(1, shift=True)
        assert selected(pane) == [0, 1, 2, 3]
        pane.press(5)
        pane.press(1, shift=True)
        assert selected(pane) == [1, 2, 3, 4]
        # The menu acts on the group.
        pane.press(0)
        pane.select_for_menu(1)
        assert selected(pane) == [1, 2, 3]
        assert pane.press(99) == []

    run(test)


def test_dragging_a_header() -> None:
    async def test() -> None:
        pane, _ = grouped(4, 5, 5, 5, 6)
        first = pane.entries[1]
        assert pane.dragged(first, header=True) == [1, 2, 3]
        pane.press(0)
        pane.press(1, ctrl=True)
        assert pane.dragged(first, header=True) == [0, 1, 2, 3]
        # Some of it selected: the header's drag is the group's.
        pane.press(2)
        pane.release(2)
        assert pane.dragged(first, header=True) == [1, 2, 3]

    run(test)


def test_moving_the_focus_past_headers() -> None:
    async def test() -> None:
        # Rows: 0 header, 1-3; 4 header, 5-7; 8 header, 9-11.
        pane, _ = grouped(*[4] * 3, *[5] * 3, *[6] * 3)
        for row in (1, 2, 3, 5):
            pane.navigate("down")
            assert pane.focus_row == row
        assert pane.focus_top == 4
        pane.navigate("up")
        assert pane.focus_row == pane.focus_top == 3
        # A page of rows, headers among them; onto a header: its first.
        pane.navigate("page-down", 5)
        assert pane.focus_row == 9
        pane.navigate("page-up", 1)
        assert pane.focus_row == 7
        pane.navigate("page-up", 100)
        assert pane.focus_row == 1
        pane.navigate("page-down", 100)
        assert pane.focus_row == 11
        assert pane.focus_top == 11

    run(test)


def test_where_a_drop_goes() -> None:
    async def test() -> None:
        # Rows: 0 single, 1 header, 2-3 tracks, 4 single.
        pane, _ = grouped(4, 5, 5, 6)
        assert pane.drop_at(0.2) == (0, 0)
        # Between the single and the group: before its header.
        for position in (0.8, 1.1, 1.9, 2.3):
            assert pane.drop_at(position) == (1, 1)
        assert pane.drop_at(2.6) == pane.drop_at(3.4) == (2, 3)
        assert pane.drop_at(3.9) == (3, 4)
        assert pane.drop_at(4.9) == pane.drop_at(50) == (4, 5)
        assert pane.drop_at(-1) == (0, 0)
        empty, _ = make()
        assert empty.drop_at(3) == (0, 0)
        assert empty.focus_top == -1

    run(test)


def test_the_library_has_a_track_on_another_release() -> None:
    """The same entries, whose items were read again."""

    async def test() -> None:
        pane, _ = grouped(5, 5, 6)
        last = pane.entries[2]
        last.item = last.item._replace(album_id=5)
        assert pane.update(pane.entries) == Change(3, 1, 1)
        assert kinds(pane)[3] == (Kind.TRACK, "T3")
        # The whole group: another header.
        for e in pane.entries:
            e.item = e.item._replace(album_id=7)
        assert pane.update(pane.entries) == Change(0, 4, 4)
        assert kinds(pane)[0] == (Kind.HEADER, "R7")
        assert pane.update(pane.entries) is None

    run(test)


def test_rows_are_the_view_s() -> None:
    """The fields of the row's struct in playlist_pane.slint, which has
    the length in two parts (`split_length`), and the cover too."""
    source = Path(__file__).parent.parent / "roquette" / "ui" / "playlist_pane.slint"
    struct = source.read_text().split("export struct PlaylistRow {")[1].split("\n}")[0]
    fields = [
        line.split(":")[0].strip()
        for line in struct.splitlines()
        if ":" in line and not line.strip().startswith("//")
    ]
    length = Row._fields.index("length") + 1
    assert fields == [
        *Row._fields[:length],
        "seconds",
        *Row._fields[length:],
        "cover",
        "has-cover",
    ]


# Tracks 1, 2 and 3 are a recording, 2 the best.
VERSIONS = dict.fromkeys((1, 2, 3), (2, 1, 3))


def with_versions(*albums: int) -> tuple[PlaylistPane, list[Entry]]:
    pane, _ = make()
    added = on_releases(*albums)
    pane.update(added, VERSIONS)
    return pane, added


def test_the_versions_of_an_entry() -> None:
    async def test() -> None:
        pane, added = with_versions(5, 5, 6, 0)
        assert [pane.row(r).versions for r in range(5)] == [0, 3, 3, 3, 0]
        assert pane.toggle(added[0]) == Change(2, 0, 3)
        assert [int(kind) for kind, _ in kinds(pane)] == [1, 0, 3, 3, 3, 0, 2, 2]
        assert pane.row(1).expanded and not pane.row(5).expanded
        rows = [pane.row(r) for r in (2, 3, 4)]
        assert [(r.title, r.length) for r in rows] == [
            ("R2", "1:02"),
            ("R1", "1:01"),
            ("R3", "1:03"),
        ]
        # What isn't as the track's that plays.
        assert [r.detail for r in rows] == ["T2", "", "T3"]
        assert [(r.chosen, r.note) for r in rows] == [
            (False, "best"),
            (True, ""),
            (False, ""),
        ]
        assert len({pane.row(r).key for r in range(len(pane))}) == len(pane)
        assert pane.version(4) == (added[0], 3)
        assert pane.version(1) is pane.version(99) is None
        # Of the release each is on.
        assert [pane.cover(r) for r in (2, 3, 4)] == [
            (i, Path(f"/c/{i}.jpg")) for i in (2, 1, 3)
        ]
        # Pinned, to another one.
        added[0].item, added[0].pinned = added[0].item._replace(id=2), True
        assert pane.update(added) == Change(1, 4, 4)
        assert (pane.row(2).chosen, pane.row(2).note) == (True, "best, pinned")
        assert [pane.row(r).detail for r in (2, 3, 4)] == ["", "T1", "T3"]
        assert pane.toggle(added[0]) == Change(2, 3, 0)
        # A track without versions, or one that isn't there.
        assert pane.toggle(added[3]) is pane.toggle(entry(1, 0)) is None

    run(test)


def test_versions_come_and_go() -> None:
    async def test() -> None:
        pane, added = with_versions(5, 6, 7)
        pane.toggle(added[1])
        assert len(pane) == 6
        assert pane.update(added, {2: (2, 1), 1: (2, 1)}) == Change(4, 1, 0)
        assert pane.update(added, {}) == Change(2, 2, 0)
        assert pane.row(1).versions == 0 and not pane.is_expanded(added[1])
        # Expanded again, should there be others again; not if it's removed.
        assert pane.update(added, VERSIONS) == Change(2, 0, 3)
        assert pane.update([added[0], added[2]]) == Change(1, 4, 0)
        assert pane.update(added) == Change(1, 0, 1)

    run(test)


def test_the_playing_entry_s_versions_are_locked() -> None:
    async def test() -> None:
        pane, added = with_versions(5, 6)
        pane.toggle(added[0])
        assert not pane.row(1).locked
        assert pane.set_marker(added[0], Marker.PLAYING) == [0, 1, 2, 3]
        assert pane.row(1).locked
        assert pane.set_marker(added[0], Marker.STOPPED) == [0, 1, 2, 3]
        assert not pane.row(1).locked
        assert pane.set_marker(added[1], Marker.PAUSED) == [0, 1, 2, 3, 4]
        assert not pane.row(1).locked

    run(test)


def test_the_keys_and_drops_pass_over_the_versions() -> None:
    async def test() -> None:
        # Rows: 0 an entry, 1-3 its versions, 4 the next one.
        pane, added = with_versions(5, 6)
        pane.toggle(added[0])
        pane.navigate("down")
        assert (pane.focus_row, pane.focus_last) == (0, 3)
        pane.navigate("down")
        assert (pane.focus_row, pane.focus_last) == (4, 4)
        pane.navigate("up")
        assert pane.focus_row == 0
        assert pane.drop_at(0.3) == (0, 0)
        for position in (0.7, 1.1, 3.8, 4.2):
            assert pane.drop_at(position) == (1, 4)
        assert pane.drop_at(4.9) == (2, 5)
        assert pane.row_entries(2) == [added[0]]
        # Rated: the entry's row only.
        assert pane.statistics_changed([1]) == [0]
        pane.focus = None
        assert pane.focus_last == -1

    run(test)


def test_the_versions_text_through_the_reader() -> None:
    """While `beet` holds a lock; a version's row that's gone by then
    isn't told of."""

    async def test() -> None:
        texts = FakeTexts()
        texts.now = False
        pane, loaded = make(texts=texts)
        added = entries(1, 2)
        pane.update(added, VERSIONS)
        pane.toggle(added[0])
        assert pane.row(3).title == ""
        assert pane.cover(3) is None
        await asyncio.sleep(0.01)
        assert [3] in loaded
        assert (pane.row(3).title, pane.row(3).detail) == ("R3", "T3")
        # Its release is read then, and the row told of the cover.
        loaded.clear()
        assert pane.cover(3) is None
        await asyncio.sleep(0.01)
        assert loaded == [[3]]
        assert pane.cover(3) == (3, Path("/c/3.jpg"))
        pane.wait_for_cover(3, 3)
        pane.cover_loaded(3)
        assert loaded == [[3], [3]]
        loaded.clear()
        pane.library_changed()
        assert pane.row(3).title == "R3"
        pane.toggle(added[0])
        await asyncio.sleep(0.01)
        assert not loaded

    run(test)
