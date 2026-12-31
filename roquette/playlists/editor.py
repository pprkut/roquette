# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""A saved playlist while it's edited: its entries, the lines of its file
that go with them, and what can be undone.

What isn't changed stays as it is in the file: comments, entries that
aren't in the library, paths as another program wrote them. When all is
undone, the file is what it was.
"""

from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple

from roquette.library.index import PlaylistItem
from roquette.playlists import files
from roquette.playlists.contents import Contents, is_there, keep_entries
from roquette.queue.playlist import Entry

# The steps that can be undone.
STEPS = 100


class New(NamedTuple):
    """A track to be added, and its lines in the file."""

    item: PlaylistItem
    row: files.Row


class _Kept(NamedTuple):
    """An entry as it is in a step."""

    entry: Entry
    item: PlaylistItem
    pinned: bool
    row: files.Row


type _State = tuple[_Kept, ...]


def _kept(entry: Entry, row: files.Row) -> _Kept:
    return _Kept(entry, entry.item, entry.pinned, row)


def _with_pin(row: files.Row, in_file: files.Row, entry: Entry) -> files.Row:
    """The row of an entry, whose pin `in_file` may not say: of a release
    that's there as a whole the entries are pinned without it, and stay so
    when some of them are removed."""
    if in_file.pinned is not None:
        return row
    return row._replace(pinned=entry.pinned if is_there(entry) else None)


class PlaylistEditor:
    """The edits change `entries`, and return whether they changed
    anything; `data` is what the file is to have then, and what it has
    once it's read again."""

    def __init__(self, contents: Contents) -> None:
        self._undo: list[_State] = []
        self._redo: list[_State] = []
        # `data`, once it's made for the entries as they are, or read.
        self._made: bytes | None = None
        self._read(contents)

    def _read(self, contents: Contents) -> None:
        assert contents.file is not None
        self._file = contents.file
        state = []
        for entry, row in zip(contents.entries, contents.file.rows, strict=True):
            state.append(_kept(entry, _with_pin(row, row, entry)))
        self._state = self._first = tuple(state)
        self._made = None

    @property
    def entries(self) -> list[Entry]:
        return [kept.entry for kept in self._state]

    @property
    def contents(self) -> Contents:
        """The playlist as it is now."""
        rows = [kept.row for kept in self._state]
        return Contents(self.entries, self._file._replace(rows=rows, data=self.data))

    @property
    def data(self) -> bytes:
        file = self._file
        if self._state is self._first:
            return file.data
        if self._made is None:
            rows = (kept.row for kept in self._state)
            self._made = files.data_of(rows, file.head, file.tail)
        return self._made

    def read_again(self, contents: Contents) -> bool:
        """The file was read again, as may be the library's items: whether
        it's what `data` is. If not, another program wrote it: nothing can
        be undone any more."""
        assert contents.file is not None
        entries = self.entries
        if contents.file.data == self.data and len(contents.entries) == len(entries):
            state = tuple(
                kept._replace(
                    item=now.item,
                    pinned=now.pinned,
                    # Which are there as a whole may have changed too.
                    row=_with_pin(kept.row, in_file, now),
                )
                for kept, now, in_file in zip(
                    self._state, contents.entries, contents.file.rows, strict=True
                )
            )
            if self._state is self._first:
                self._first = state
            self._set(state)
            # Of a pin that's new, the file has nothing before the next edit.
            self._made = contents.file.data
            return True
        self._undo.clear()
        self._redo.clear()
        # Those that are still there stay selected.
        self._read(contents._replace(entries=keep_entries(entries, contents.entries)))
        return False

    # The edits

    def remove(self, indices: Iterable[int]) -> bool:
        gone = set(indices)
        return self._change(k for n, k in enumerate(self._state) if n not in gone)

    def move(self, indices: Iterable[int], to: int) -> bool:
        """Move the entries before the one at `to` (their number: to the
        end), as the live playlist does."""
        moving = sorted(set(indices))
        moved = [self._state[n] for n in moving]
        rest = [k for n, k in enumerate(self._state) if n not in set(moving)]
        at = to - sum(n < to for n in moving)
        return self._change([*rest[:at], *moved, *rest[at:]])

    def copy(self, indices: Iterable[int], to: int) -> bool:
        copies = [
            _kept(Entry(entry.item, entry.pinned), row)
            for entry, _, _, row in (self._state[n] for n in sorted(set(indices)))
        ]
        return self._change([*self._state[:to], *copies, *self._state[to:]])

    def insert(self, tracks: Sequence[New], before: Entry | None) -> bool:
        """Add tracks before an entry; at the end for None, or if it's
        gone."""
        entries = self.entries
        at = entries.index(before) if before in entries else len(entries)
        new = [_kept(Entry(item, bool(row.pinned)), row) for item, row in tracks]
        return self._change([*self._state[:at], *new, *self._state[at:]])

    def pin(self, entry: Entry, track: New) -> bool:
        """The entry is another version of its recording, pinned to it."""
        return self._replace(
            lambda kept: (
                _Kept(entry, track.item, True, track.row)
                if kept.entry is entry
                else kept
            )
        )

    def unpin(self, items: dict[Entry, PlaylistItem]) -> bool:
        """The entries play the best version of their recordings, which is
        `items`' now."""
        return self._replace(
            lambda kept: (
                _Kept(
                    kept.entry,
                    items[kept.entry],
                    False,
                    kept.row._replace(pinned=False),
                )
                if kept.entry in items
                else kept
            )
        )

    def _replace(self, how: Callable[[_Kept], _Kept]) -> bool:
        return self._change(map(how, self._state))

    def _change(self, state: Iterable[_Kept]) -> bool:
        now = tuple(state)
        if now == self._state:
            return False
        self._undo = [*self._undo, self._state][-STEPS:]
        self._redo.clear()
        self._set(now)
        return True

    def _set(self, state: _State) -> None:
        self._state = state
        self._made = None
        for entry, item, pinned, _ in state:
            entry.item, entry.pinned = item, pinned

    # Undoing

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        return self._step(self._undo, self._redo)

    def redo(self) -> bool:
        return self._step(self._redo, self._undo)

    def _step(self, back: list[_State], forth: list[_State]) -> bool:
        if not back:
            return False
        forth.append(self._state)
        self._set(back.pop())
        return True
