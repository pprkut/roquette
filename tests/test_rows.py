# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import asyncio
import sqlite3
from collections.abc import Callable, Coroutine, Sequence
from typing import Any

import pytest

from roquette.library.index import ReleaseText, TrackText
from roquette.modules.rows import (
    BLOCK,
    Ahead,
    Load,
    ReadNow,
    RowText,
    format_length,
    split_length,
)

TRACKS = {
    1: TrackText("Speak to Me", "Pink Floyd", "Dark Side", "Pink Floyd", 1, 1, 67),
    2: TrackText("Breathe", "Pink Floyd", "Dark Side", "Pink Floyd", 1, 2, 169),
    3: TrackText("avril 14th", "Aphex Twin", "Drukqs", "Aphex Twin", 2, 1, 121.6),
}

RELEASES = {
    1: ReleaseText("Dark Side", "Pink Floyd", 1973, None),
    2: ReleaseText("Wish You Were Here", "Pink Floyd", 1975, None),
    3: ReleaseText("Drukqs", "Aphex Twin", 2001, None),
}


class Reader:
    """The reader worker's `track_text`: what was asked for, and when."""

    def __init__(self) -> None:
        self.asked: list[list[int]] = []

    async def __call__(self, ids: list[int]) -> dict[int, TrackText]:
        self.asked.append(ids)
        await asyncio.sleep(0)
        return {i: TRACKS[i] for i in ids if i in TRACKS}


class ReleaseReader:
    """The reader worker's `release_text`: what was asked for."""

    def __init__(self) -> None:
        self.asked: list[list[int]] = []

    async def __call__(self, ids: list[int]) -> dict[int, ReleaseText]:
        self.asked.append(ids)
        await asyncio.sleep(0)
        return {i: RELEASES[i] for i in ids if i in RELEASES}


class Cells:
    """A view of releases, as Browse's grid: their text by id, read ahead."""

    def __init__(
        self,
        ids: Sequence[int],
        load: Load[ReleaseText],
        cells_loaded: Callable[[list[int]], None],
        read_now: ReadNow[ReleaseText] | None = None,
    ) -> None:
        self.ids = ids
        self.text: RowText[ReleaseText] = RowText(load, self._loaded, read_now=read_now)
        self.ahead = Ahead(self.text)
        self._cells_loaded = cells_loaded
        self._waiting: dict[int, set[int]] = {}

    def release(self, cell: int) -> ReleaseText | None:
        release_id = self.ids[cell]
        self.ahead.shown(cell, len(self.ids), self.ids.__getitem__)
        text = self.text.get(release_id)
        if text is None or self.text.is_stale(release_id):
            self._waiting.setdefault(release_id, set()).add(cell)
        return text

    def _loaded(self, ids: list[int]) -> None:
        cells = [cell for i in ids for cell in self._waiting.pop(i, ())]
        if cells:
            self._cells_loaded(sorted(cells))


def run(main: Callable[[], Coroutine[Any, Any, None]]) -> None:
    asyncio.run(main())


def test_format_length() -> None:
    assert format_length(0) == "0:00"
    assert format_length(67.4) == "1:07"
    assert format_length(3723) == "1:02:03"


def test_split_length() -> None:
    assert split_length("1:07") == ("1:", "07")
    assert split_length("1:02:03") == ("1:02:", "03")
    # None: a header, or not read yet.
    assert split_length("") == ("", "")


def test_cells_are_read_when_shown() -> None:
    async def main() -> None:
        reader = ReleaseReader()
        loaded: list[list[int]] = []
        grid = Cells([1, 2, 3], reader, loaded.append)
        # Empty until read; the cells asked for in one turn are read
        # together, with the cells around them.
        assert grid.release(0) is None
        assert grid.release(2) is None
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 2, 3]]
        assert loaded == [[0, 2]]
        assert grid.release(0) == RELEASES[1]
        assert grid.release(2) == RELEASES[3]
        assert reader.asked == [[1, 2, 3]]
        grid.text.close()

    run(main)


def test_cells_are_read_ahead_in_blocks() -> None:
    """Scrolling through 1,000 cells reads them a block at a time, before
    they're shown."""

    async def main() -> None:
        asked: list[list[int]] = []

        async def load(ids: list[int]) -> dict[int, ReleaseText]:
            asked.append(ids)
            return {i: RELEASES[1] for i in ids}

        grid = Cells(range(1000), load, lambda cells: None)
        empty = 0
        for cell in range(1000):
            if grid.release(cell) is None:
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
        for cell in range(999, 800, -1):
            assert grid.release(cell) is not None
        await asyncio.sleep(0)
        assert len(asked) == reads

    run(main)


def test_row_text_is_bounded() -> None:
    async def main() -> None:
        reader = Reader()
        text: RowText[TrackText] = RowText(reader, lambda ids: None, limit=2)
        for item_id in (1, 2, 3):
            text.get(item_id)
        await asyncio.sleep(0.01)
        assert len(text) == 2
        # The least recently asked for is gone, and read again.
        assert text.get(1) is None
        assert text.get(3) is not None
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 2, 3], [1]]

    run(main)


def test_row_text_missing_ids() -> None:
    """An id the reader doesn't find (deleted) isn't read again until
    the library changes."""

    async def main() -> None:
        reader = Reader()
        loaded: list[list[int]] = []
        text: RowText[TrackText] = RowText(reader, loaded.append)
        text.get(1)
        text.get(9)
        await asyncio.sleep(0.01)
        # Told of both: the view shows 9 as missing.
        assert loaded == [[1, 9]]
        assert text.get(9) is None and text.is_missing(9)
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 9]]
        text.clear()
        text.get(9)
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 9], [9]]

    run(main)


def test_row_text_read_failing(capsys: pytest.CaptureFixture[str]) -> None:
    """Reported once until a read works again; the ids are read again."""

    async def main() -> None:
        fail = True

        async def load(ids: list[int]) -> dict[int, TrackText]:
            if fail:
                raise sqlite3.OperationalError("database is locked")
            return {i: TRACKS[i] for i in ids}

        loaded: list[list[int]] = []
        text: RowText[TrackText] = RowText(load, loaded.append)
        for _ in range(2):
            assert text.get(1) is None
            await asyncio.sleep(0.01)
        assert loaded == []
        assert capsys.readouterr().err == (
            "roquette: the library can't be read: database is locked\n"
        )
        fail = False
        text.get(1)
        await asyncio.sleep(0.01)
        assert loaded == [[1]]
        assert text.get(1) == TRACKS[1]

    run(main)


def test_row_text_cleared_while_reading() -> None:
    """Text read before the library changed isn't kept."""

    async def main() -> None:
        loaded: list[list[int]] = []
        text: RowText[TrackText] = RowText(Reader(), loaded.append)
        text.get(1)
        await asyncio.sleep(0)
        text.clear()
        await asyncio.sleep(0.01)
        assert loaded == []
        assert len(text) == 0

    run(main)


def test_refresh_shows_the_old_text_until_the_new_arrives() -> None:
    """After the library changed, cells aren't shown empty."""

    def title(release: ReleaseText | None) -> str | None:
        return release.title if release is not None else None

    async def main() -> None:
        current = dict(RELEASES)

        async def load(ids: list[int]) -> dict[int, ReleaseText]:
            await asyncio.sleep(0)
            return {i: current[i] for i in ids if i in current}

        loaded: list[list[int]] = []
        grid = Cells([1, 2, 3], load, loaded.append)
        grid.release(0)
        await asyncio.sleep(0.01)
        assert title(grid.release(0)) == "Dark Side"
        loaded.clear()

        current[1] = current[1]._replace(title="Dark Side (remastered)")
        del current[3]
        grid.text.refresh()
        grid.ahead.reset()
        # The old text, while the new one is read.
        assert title(grid.release(0)) == "Dark Side"
        assert grid.text.is_stale(1)
        await asyncio.sleep(0.01)
        assert loaded == [[0]]
        assert title(grid.release(0)) == "Dark Side (remastered)"
        assert not grid.text.is_stale(1)
        # A release deleted meanwhile loses its old text.
        assert grid.release(2) is None

    run(main)


class ReleasesNow:
    """The library's `release_text_now`: None while `locked`."""

    def __init__(self) -> None:
        self.asked: list[list[int]] = []
        self.locked = False

    def __call__(self, ids: list[int]) -> dict[int, ReleaseText] | None:
        if self.locked:
            return None
        self.asked.append(ids)
        return {i: RELEASES[i] for i in ids if i in RELEASES}


def test_cells_are_read_right_away() -> None:
    """With `read_now`, a cell has its text when it's first shown; the
    reader isn't asked."""

    async def main() -> None:
        reader, now = ReleaseReader(), ReleasesNow()
        loaded: list[list[int]] = []
        grid = Cells([1, 2, 3, 4], reader, loaded.append, now)
        assert grid.release(0) == RELEASES[1]
        assert grid.release(2) == RELEASES[3]
        # Its block, read at once; 4 isn't in the library.
        assert now.asked == [[1, 2, 3, 4]]
        assert grid.release(3) is None
        # Read at once on its own, not in the library either.
        assert grid.text.get(5) is None
        assert now.asked[-1] == [5]
        await asyncio.sleep(0.01)
        assert reader.asked == []
        assert grid.text.reads_now == 2
        grid.text.close()

    run(main)


def test_cells_from_the_reader_while_locked() -> None:
    async def main() -> None:
        reader, now = ReleaseReader(), ReleasesNow()
        now.locked = True
        loaded: list[list[int]] = []
        grid = Cells([1, 2, 3], reader, loaded.append, now)
        assert grid.release(0) is None
        await asyncio.sleep(0.01)
        assert reader.asked == [[1, 2, 3]]
        assert loaded == [[0]]
        assert grid.release(0) == RELEASES[1]
        # After a change of the library, it's read right away again, the
        # text from before shown meanwhile.
        now.locked = False
        grid.text.refresh()
        assert grid.release(1) == RELEASES[2]
        # The block was read before: only the cell shown.
        assert now.asked == [[2]]
        grid.text.close()

    run(main)


def test_refreshing_some_ids() -> None:
    """Only their text is read again; what a read on its way brings for
    them is from before, and isn't kept."""

    async def main() -> None:
        current = dict(TRACKS)
        asked: list[list[int]] = []
        hold = asyncio.Event()

        async def load(ids: list[int]) -> dict[int, TrackText]:
            asked.append(ids)
            found = {i: current[i] for i in ids if i in current}
            if len(asked) == 1:
                await hold.wait()
            return found

        loaded: list[list[int]] = []
        text: RowText[TrackText] = RowText(load, loaded.append)
        text.get(1)
        text.get(2)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert asked == [[1, 2]]
        current[1] = current[1]._replace(title="New")
        # 3 was never asked for: it isn't read now either.
        text.refresh([1, 3])
        await asyncio.sleep(0.01)
        assert asked == [[1, 2], [1]] and loaded == [[1]]
        hold.set()
        await asyncio.sleep(0.01)
        assert loaded == [[1], [2]]
        assert text.get(1) == current[1] and text.get(2) == TRACKS[2]
        # Shown until it's read again.
        current[2] = current[2]._replace(title="Newer")
        text.refresh([2])
        assert text.get(2) == TRACKS[2] and text.is_stale(2)
        assert not text.is_stale(1)
        await asyncio.sleep(0.01)
        assert text.get(2) == current[2]

    run(main)
