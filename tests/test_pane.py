# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from typing import Any

from roquette.library.index import PlaylistItem, TrackText
from roquette.queue.pane import Change, Marker, PlaylistPane
from roquette.queue.playlist import Entry, Playlist


class FakeTexts:
    """The library's text reads; `now` decides whether the read on the
    event loop's thread works, `gone` are tracks not in the library."""

    def __init__(self) -> None:
        self.now = True
        self.gone: set[int] = set()
        self.titles: dict[int, str] = {}
        self.reads: list[list[int]] = []

    def text(self, ids: Iterable[int]) -> dict[int, TrackText]:
        return {
            i: TrackText(self.titles.get(i, f"T{i}"), f"A{i}", "R", "A", 1, i, 61.0)
            for i in ids
            if i not in self.gone
        }

    async def track_text(self, ids: Iterable[int]) -> dict[int, TrackText]:
        wanted = list(ids)
        self.reads.append(wanted)
        return self.text(wanted)

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None:
        return self.text(ids) if self.now else None


def entries(*ids: int) -> list[Entry]:
    return [Entry(PlaylistItem(i, 1, 1, i, f"/m/{i:02} x.flac".encode())) for i in ids]


def run(test: Callable[[], Coroutine[Any, Any, None]]) -> None:
    asyncio.run(test())


def make(
    *ids: int, texts: FakeTexts | None = None
) -> tuple[PlaylistPane, list[list[int]]]:
    loaded: list[list[int]] = []
    pane = PlaylistPane(texts or FakeTexts(), loaded.append)
    pane.update(entries(*ids))
    return pane, loaded


def titles(pane: PlaylistPane) -> list[str]:
    return [pane.row(r).title for r in range(len(pane))]


def test_a_line_for_each_entry() -> None:
    async def test() -> None:
        pane, _ = make(1, 2, 3)
        assert titles(pane) == ["T1", "T2", "T3"]
        row = pane.row(0)
        assert (row.artist, row.length, row.marker) == ("A1", "1:01", Marker.NONE)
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
        assert loaded == [[0]]
        assert pane.row(0).title == "T1"
        assert len(pane.text) == 64

    run(test)


def test_a_track_not_in_the_library_shows_its_file() -> None:
    async def test() -> None:
        texts = FakeTexts()
        texts.gone = {2}
        pane, _ = make(1, 2, texts=texts)
        row = pane.row(1)
        assert row.missing and row.title == "02 x.flac" and row.artist == ""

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
        assert loaded == [[1]]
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
        assert loaded == [[1]]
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
    return pane.selected_rows()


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
        assert pane.selected_rows() == [0]

    run(test)


def test_shift_without_an_anchor_selects_the_row() -> None:
    """Nothing clicked yet: the range starts at the row itself."""

    async def test() -> None:
        pane, _ = make(1, 2, 3)
        assert pane.press(1, shift=True) == [1]
        assert pane.press(2, shift=True) == [2]
        assert pane.selected_rows() == [1, 2]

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
        assert list(pane._waiting) == [2]
        await asyncio.sleep(0.01)
        assert loaded == [[0]]

    run(test)
