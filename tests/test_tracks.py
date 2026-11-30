# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import asyncio
from array import array
from collections.abc import Callable, Coroutine
from typing import Any

from roquette.library.index import TrackText
from roquette.modules.rows import BLOCK
from roquette.modules.tracks import (
    EMPTY_ROW,
    TrackList,
    row_text,
    sort_query,
)

TRACKS = {
    1: TrackText("Speak to Me", "Pink Floyd", "Dark Side", "Pink Floyd", 1, 1, 67),
    2: TrackText("Breathe", "Pink Floyd", "Dark Side", "Pink Floyd", 1, 2, 169),
    3: TrackText("avril 14th", "Aphex Twin", "Drukqs", "Aphex Twin", 2, 1, 121.6),
}


class Reader:
    """The reader worker's `track_text`: what was asked for, and when."""

    def __init__(self) -> None:
        self.asked: list[list[int]] = []

    async def __call__(self, ids: list[int]) -> dict[int, TrackText]:
        self.asked.append(ids)
        await asyncio.sleep(0)
        return {i: TRACKS[i] for i in ids if i in TRACKS}


def run(main: Callable[[], Coroutine[Any, Any, None]]) -> None:
    asyncio.run(main())


def test_row_text() -> None:
    assert row_text(TRACKS[1]) == (
        "1",
        "Speak to Me",
        "Pink Floyd",
        "Dark Side",
        "1:07",
    )
    # Discs after the first are shown.
    assert row_text(TRACKS[3]).number == "2.01"


def test_rows_are_read_when_shown() -> None:
    async def main() -> None:
        reader = Reader()
        loaded: list[list[int]] = []
        tracks = TrackList(array("q", [1, 2, 3]), reader, loaded.append)
        assert len(tracks) == 3
        # Empty until read; the rows asked for in one turn are read
        # together, with the rows around them.
        assert tracks.row(0) == EMPTY_ROW
        assert tracks.row(2) == EMPTY_ROW
        assert tracks.track(2) is None
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 2, 3]]
        assert loaded == [[0, 2]]
        assert tracks.row(0).title == "Speak to Me"
        assert tracks.row(2).title == "avril 14th"
        assert reader.asked == [[1, 2, 3]]
        tracks.close()

    run(main)


def test_rows_are_read_ahead_in_blocks() -> None:
    """Scrolling through 1,000 rows reads them a block at a time, before
    they're shown."""

    async def main() -> None:
        asked: list[list[int]] = []

        async def load(ids: list[int]) -> dict[int, TrackText]:
            asked.append(ids)
            return {i: TRACKS[1] for i in ids}

        tracks = TrackList(array("q", range(1000)), load, lambda rows: None)
        empty = 0
        for row in range(1000):
            if tracks.row(row) == EMPTY_ROW:
                empty += 1
            # A frame: the reads asked for come back.
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        assert empty == 1
        assert [(ids[0], ids[-1]) for ids in asked] == [
            (0, 2 * BLOCK - 1),
            *(
                (start, min(start + BLOCK - 1, 999))
                for start in range(2 * BLOCK, 1000, BLOCK)
            ),
        ]
        assert sum(len(ids) for ids in asked) == 1000
        # Back up again: no reads.
        reads = len(asked)
        for row in range(999, 800, -1):
            assert tracks.row(row) != EMPTY_ROW
        await asyncio.sleep(0)
        assert len(asked) == reads

    run(main)


def test_scale_repeats_the_library() -> None:
    async def main() -> None:
        loaded: list[list[int]] = []
        tracks = TrackList(array("q", [1, 2, 3]), Reader(), loaded.append, scale=10)
        assert len(tracks) == 30
        assert tracks.id(29) == 3
        tracks.row(2)
        tracks.row(29)
        await asyncio.sleep(0.01)
        # Every row waiting for the id is shown again.
        assert loaded == [[2, 29]]

    run(main)


def test_position_in_the_index() -> None:
    tracks = TrackList(array("q", [1, 2, 3]), Reader(), lambda rows: None, scale=2)
    assert [tracks.position(row) for row in (0, 2, 4)] == [0, 2, 1]
    tracks.sort(0)
    tracks.set_ids(array("q", [1, 2, 3]))
    assert tracks.position(0) is None
    tracks.sort(1)
    tracks.set_ids(array("q", [2, 1, 3]))
    assert tracks.position(0) is None
    # Sorted back, but the rows are still by title until they're set.
    tracks.sort(0)
    assert tracks.position(0) is None
    tracks.set_ids(array("q", [1, 2, 3]))
    assert tracks.position(0) == 0


def test_sort() -> None:
    async def main() -> None:
        tracks = TrackList(array("q", [1, 2, 3]), Reader(), lambda rows: None)
        assert tracks.sort(1) == "title+"
        assert tracks.sort(1) == "title-"
        assert not tracks.ascending
        assert tracks.sort(3) == "album+ disc+ track+"
        assert tracks.sort(0) == ""
        # The library's order, reversed.
        assert tracks.sort(0) == ""
        tracks.set_ids(array("q", [1, 2, 3]))
        assert [tracks.id(r) for r in range(3)] == [3, 2, 1]

    run(main)
    assert sort_query(4, False) == "length-"


def test_navigate() -> None:
    async def main() -> None:
        tracks = TrackList(array("q", [1, 2, 3]), Reader(), lambda rows: None)
        assert tracks.navigate("down", 10) == 0
        assert tracks.navigate("page-down", 10) == 2
        assert tracks.navigate("up", 10) == 1
        assert tracks.navigate("home", 10) == 0
        assert tracks.navigate("end", 10) == 2

    run(main)


def test_refresh_shows_the_old_text_until_the_new_arrives() -> None:
    """After the library changed, rows aren't shown empty."""

    async def main() -> None:
        current = dict(TRACKS)

        async def load(ids: list[int]) -> dict[int, TrackText]:
            await asyncio.sleep(0)
            return {i: current[i] for i in ids if i in current}

        loaded: list[list[int]] = []
        tracks = TrackList(array("q", [1, 2, 3]), load, loaded.append)
        tracks.row(0)
        await asyncio.sleep(0.01)
        assert tracks.row(0).title == "Speak to Me"
        loaded.clear()

        current[1] = current[1]._replace(title="Speak to Me (remastered)")
        del current[3]
        tracks.text.refresh()
        tracks.set_ids(array("q", [1, 2, 3]))
        # The old text, while the new one is read.
        assert tracks.row(0).title == "Speak to Me"
        assert tracks.text.is_stale(1)
        await asyncio.sleep(0.01)
        assert loaded == [[0]]
        assert tracks.row(0).title == "Speak to Me (remastered)"
        assert not tracks.text.is_stale(1)
        # A track deleted meanwhile loses its old text.
        assert tracks.row(2) == EMPTY_ROW

    run(main)


class ReadNow:
    """The library's `track_text_now`: None while `locked`."""

    def __init__(self) -> None:
        self.asked: list[list[int]] = []
        self.locked = False

    def __call__(self, ids: list[int]) -> dict[int, TrackText] | None:
        if self.locked:
            return None
        self.asked.append(ids)
        return {i: TRACKS[i] for i in ids if i in TRACKS}


def test_rows_are_read_right_away() -> None:
    """With `read_now`, a row has its text when it's first shown; the
    reader isn't asked."""

    async def main() -> None:
        reader, now = Reader(), ReadNow()
        loaded: list[list[int]] = []
        tracks = TrackList(array("q", [1, 2, 3, 4]), reader, loaded.append, 1, now)
        assert tracks.row(0).title == "Speak to Me"
        assert tracks.row(2).title == "avril 14th"
        # Its block, read at once; 4 isn't in the library.
        assert now.asked == [[1, 2, 3, 4]]
        assert tracks.row(3) == EMPTY_ROW
        # Read at once on its own, not in the library either.
        assert tracks.text.get(5) is None
        assert now.asked[-1] == [5]
        await asyncio.sleep(0.01)
        assert reader.asked == []
        assert tracks.text.reads_now == 2
        tracks.close()

    run(main)


def test_rows_from_the_reader_while_locked() -> None:
    async def main() -> None:
        reader, now = Reader(), ReadNow()
        now.locked = True
        loaded: list[list[int]] = []
        tracks = TrackList(array("q", [1, 2, 3]), reader, loaded.append, 1, now)
        assert tracks.row(0) == EMPTY_ROW
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 2, 3]]
        assert loaded == [[0]]
        assert tracks.row(0).title == "Speak to Me"
        # After a change of the library, it's read right away again, the
        # text from before shown meanwhile.
        now.locked = False
        tracks.text.refresh()
        assert tracks.row(1).title == "Breathe"
        # The block was read before: only the row shown.
        assert now.asked == [[2]]
        tracks.close()

    run(main)
