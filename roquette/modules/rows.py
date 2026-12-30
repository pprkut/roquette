# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The text of the rows on screen, read by id when a view asks for it.

The index holds numbers only (docs/decisions/0003-library.md); a view
asks for the text of each row it shows. The reader worker is never
waited for on the event loop: a row without its text yet is shown
empty, the ids asked for in one turn of the event loop are read
together, and the view is told which ids were read, found or not, so
it updates those rows. Text is kept for the most recently asked-for ids
only, a few screens' worth. An id the reader doesn't find (a track deleted by
another program, until the library reloads) isn't asked for again
before `clear()`. When the library changed, `refresh()` reads the text
again, and shows what it had until the new text arrives, so that the
views don't flash empty.

Reading only the rows shown took a read per frame while scrolling, a
round trip to the reader whose GIL hand-overs cost the frame rate (44
instead of 60 fps on the desktop) and showed the rows coming into view
empty. `Ahead` reads the text in blocks of rows instead: the block of a
row shown and the blocks on either side, so that the rows have their
text before they come into view.

With `read_now` (M5), the text is read right away, on the event loop's
thread, without waiting (`roquette.library.screen`): a row has its text
when it's first shown, and no round trip costs frames. When that read
can't be made (another program holds a lock), the text comes from the
reader as above.
"""

import asyncio
import sqlite3
import sys
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable

type Load[T] = Callable[[list[int]], Awaitable[dict[int, T]]]
# Reads the text without waiting; None when it can't now.
type ReadNow[T] = Callable[[list[int]], dict[int, T] | None]


def format_length(seconds: float) -> str:
    """A length as the views show it: m:ss, or h:mm:ss."""
    total = round(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02}:{secs:02}"
    return f"{minutes}:{secs:02}"


def counted(count: int, what: str) -> str:
    return f"{count:,} {what}{'' if count == 1 else 's'}"


def split_length(length: str) -> tuple[str, str]:
    """A length up to its last colon, and the seconds after it: the views
    line them up there ("length.slint")."""
    before, colon, seconds = length.rpartition(":")
    return before + colon, seconds


class RowText[T]:
    def __init__(
        self,
        load: Load[T],
        loaded: Callable[[list[int]], None],
        limit: int = 2048,
        read_now: ReadNow[T] | None = None,
    ) -> None:
        self._load = load
        self._loaded = loaded
        self._read_now = read_now
        self._limit = limit
        self._text: OrderedDict[int, T] = OrderedDict()
        self._wanted: set[int] = set()
        # The ids being read, by the reader's read that brings them: what
        # another one brings is from before a `clear()` or `refresh()`.
        self._loading: dict[int, object] = {}
        self._missing: set[int] = set()
        # Text from before the library changed, shown until it's read again.
        self._stale: set[int] = set()
        self._flush: asyncio.Handle | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        # A read failed, and was reported: the next failures aren't,
        # until a read works again.
        self._failing = False
        # How many reads through the reader and right away, for the
        # measurements.
        self.reads = 0
        self.reads_now = 0

    def __len__(self) -> int:
        return len(self._text)

    def get(self, item_id: int) -> T | None:
        """The text, or None while it's read. Text from before a
        `refresh()` is returned while it's read again (see `is_stale`)."""
        text = self._text.get(item_id)
        if text is not None:
            self._text.move_to_end(item_id)
            if item_id not in self._stale or item_id in self._loading:
                return text
        elif item_id in self._loading or item_id in self._missing:
            return None
        self._wanted.add(item_id)
        if self._now():
            fresh = self._text.get(item_id)
            if fresh is not None:
                return fresh
            if item_id in self._missing:
                return None
        if self._flush is None:
            self._flush = asyncio.get_running_loop().call_soon(self._read)
        return text

    def is_stale(self, item_id: int) -> bool:
        """Whether the text is from before the library changed, and so
        will arrive again."""
        return item_id in self._stale

    def is_missing(self, item_id: int) -> bool:
        """Whether the id wasn't found when it was read: not in the
        library (any more), until `clear()` or `refresh()`."""
        return item_id in self._missing

    def want(self, ids: Iterable[int]) -> None:
        """Read the text of `ids` ahead, unless it's there or being read."""
        text = self._text
        wanted = self._wanted
        stale = self._stale
        for item_id in ids:
            if item_id in text:
                # Kept as if shown, so it isn't dropped before it is.
                text.move_to_end(item_id)
                if item_id not in stale:
                    continue
            if item_id not in self._loading and item_id not in self._missing:
                wanted.add(item_id)
        if wanted and not self._now() and self._flush is None:
            self._flush = asyncio.get_running_loop().call_soon(self._read)

    def clear(self) -> None:
        """Forget all text."""
        self._text.clear()
        self._stale.clear()
        self._wanted.clear()
        self._loading.clear()
        self._missing.clear()

    def kept(self, item_id: int) -> T | None:
        """The text there is, without reading it."""
        return self._text.get(item_id)

    def keep(self, item_id: int, text: T) -> None:
        """Return `text` until it's read (again): what's known of it
        before the library can be read."""
        self._store([(item_id, text)])
        self._stale.add(item_id)

    def refresh(self, ids: Iterable[int] | None = None) -> None:
        """The library changed (or only the tracks `ids`): read the text
        again when it's asked for, and return the text from before until
        then."""
        if ids is None:
            self._stale = set(self._text)
            self._wanted.clear()
            self._loading.clear()
            self._missing.clear()
            return
        for item_id in ids:
            if item_id in self._text:
                self._stale.add(item_id)
            if self._loading.pop(item_id, None) is not None:
                # A view waits for it: what's on its way may be from before.
                self.want([item_id])

    def close(self) -> None:
        self.clear()
        if self._flush is not None:
            self._flush.cancel()
            self._flush = None
        for task in self._tasks:
            task.cancel()

    def _now(self) -> bool:
        """Read what's wanted right away; whether that worked."""
        if self._read_now is None or not self._wanted:
            return False
        ids = sorted(self._wanted)
        found = self._read_now(ids)
        if found is None:
            return False
        self.reads_now += 1
        self._wanted.clear()
        self._found(ids, found)
        return True

    def _read(self) -> None:
        self._flush = None
        if not self._wanted:
            return
        ids = sorted(self._wanted)
        self._wanted.clear()
        read = object()
        self._loading.update(dict.fromkeys(ids, read))
        task = asyncio.get_running_loop().create_task(self._read_ids(ids, read))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read_ids(self, ids: list[int], read: object) -> None:
        self.reads += 1
        try:
            found = await self._load(ids)
        except sqlite3.Error as error:
            # The rows stay empty, and are read again when they're shown.
            if not self._failing:
                print(f"roquette: the library can't be read: {error}", file=sys.stderr)
                self._failing = True
            return
        finally:
            ids = [i for i in ids if self._loading.get(i) is read]
            for item_id in ids:
                del self._loading[item_id]
        self._failing = False
        if ids:
            self._found(ids, found)

    def _found(self, ids: list[int], found: dict[int, T]) -> None:
        self._store((i, found[i]) for i in ids if i in found)
        for item_id in ids:
            if item_id not in found:
                self._missing.add(item_id)
                # Deleted meanwhile: its text from before is no use.
                self._text.pop(item_id, None)
                self._stale.discard(item_id)
        # The ids not found too: their rows lose the text from before,
        # or show that they're missing, and aren't waited for any more.
        if self._read_now is None:
            self._loaded(ids)
        else:
            # Read while a view asks for its rows: it hears of them after.
            asyncio.get_running_loop().call_soon(self._loaded, ids)

    def _store(self, found: Iterable[tuple[int, T]]) -> None:
        for item_id, text in found:
            self._text[item_id] = text
            self._stale.discard(item_id)
        while len(self._text) > self._limit:
            dropped, _ = self._text.popitem(last=False)
            self._stale.discard(dropped)


# Rows read together: half a screen of the tree. Larger blocks
# mean fewer reads, but each takes the GIL from the main thread for
# longer (Python's sqlite3 hands it over for every row): with 128 rows,
# scrolling ten times the library fell from 55 to 44 fps.
BLOCK = 32


class Ahead[T]:
    """Reads the text of the rows around the ones a view shows, a block
    at a time; the view's rows are given by `id_of`."""

    def __init__(self, text: RowText[T], block: int = BLOCK) -> None:
        self._text = text
        self._block_size = block
        self._block = -1

    def shown(self, row: int, count: int, id_of: Callable[[int], int]) -> None:
        """Row `row` of `count` is shown."""
        block = row // self._block_size
        if block == self._block:
            return
        self._block = block
        start = max(0, (block - 1) * self._block_size)
        stop = min(count, (block + 2) * self._block_size)
        self._text.want(id_of(r) for r in range(start, stop))

    def reset(self) -> None:
        """The rows changed."""
        self._block = -1
