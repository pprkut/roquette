# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The playlist pane's rows: the entries grouped by release.

Two or more entries of a release after one another are a group: a header
for the release, then a row for each entry. An entry on its own (and
every singleton) is a single row that shows its release itself. Below an
entry that's expanded is a row for each version of its recording.

Only the groups and the entries expanded are kept, as columns: the row
of an entry, and the entry of a row, are found by counting the headers
and the versions before it. For a playlist of the whole library that's a
few bytes a release, made again in about a millisecond after a change.
"""

from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from enum import IntEnum
from itertools import accumulate
from typing import NamedTuple

from roquette.queue.playlist import Entry


class Kind(IntEnum):
    # An entry in a group.
    TRACK = 0
    # A group's release.
    HEADER = 1
    # An entry on its own.
    SINGLE = 2
    # A version of the recording of the entry above.
    VERSION = 3


class Place(NamedTuple):
    """What a row is: `entry` is its entry's place in the playlist, a
    header's the group's first; `version` counts an entry's versions."""

    kind: Kind
    entry: int
    version: int = 0


class Layout:
    def __init__(
        self, entries: Sequence[Entry] = (), expanded: Mapping[int, int] | None = None
    ) -> None:
        """`expanded` has the places of the entries whose versions are
        shown, in order, and how many versions each has."""
        # Each entry's release: an entry's item may be read again.
        self.albums = array("q", [e.item.album_id for e in entries])
        # Each entry's version, and whether it's pinned to it.
        self.versions = array("q", [e.item.id * 2 + e.pinned for e in entries])
        # The groups' first entries, the ones after their last, and the
        # rows of their headers.
        self._starts = array("I")
        self._ends = array("I")
        self._headers = array("I")
        starts, ends = self._starts, self._ends
        before, grouped = 0, False
        for n, album in enumerate(self.albums):
            if album == before and album:
                if not grouped:
                    self._headers.append(n - 1 + len(starts))
                    starts.append(n - 1)
                    grouped = True
            elif grouped:
                ends.append(n)
                grouped = False
            before = album
        if grouped:
            ends.append(len(self.albums))
        # The entries expanded, how many versions there are before each
        # (and in all), and the row of each one's first version.
        self.expanded = dict(expanded or {})
        self._opened = array("I", self.expanded)
        self._before = array("I", accumulate(self.expanded.values(), initial=0))
        self._firsts = array("I", [self.row(n) + 1 for n in self._opened])

    def __len__(self) -> int:
        """The number of rows."""
        return len(self.albums) + len(self._starts) + self._before[-1]

    def place(self, row: int) -> Place:
        opened = bisect_right(self._firsts, row)
        if opened:
            entry = self._opened[opened - 1]
            version = row - self._firsts[opened - 1]
            if version < self.expanded[entry]:
                return Place(Kind.VERSION, entry, version)
            row -= self._before[opened]
        headers = self._headers
        before = bisect_right(headers, row)
        if before and headers[before - 1] == row:
            return Place(Kind.HEADER, self._starts[before - 1])
        index = row - before
        grouped = before and index < self._ends[before - 1]
        return Place(Kind.TRACK if grouped else Kind.SINGLE, index)

    def row(self, index: int) -> int:
        """The row of the entry at `index`."""
        return index + bisect_right(self._starts, index) + self._versions_before(index)

    def version_rows(self, index: int) -> range:
        """The rows of the versions of the entry at `index`: none unless
        it's expanded."""
        first = self.row(index) + 1
        return range(first, first + self.expanded.get(index, 0))

    def top(self, index: int) -> int:
        """The row where the entry at `index` begins: its group's header
        if it's the first of one. For the number of entries, the end."""
        return index + bisect_left(self._starts, index) + self._versions_before(index)

    def _versions_before(self, index: int) -> int:
        return self._before[bisect_left(self._opened, index)]

    def group(self, index: int) -> range:
        """The entries of the group the entry at `index` is in; itself
        if it's on its own."""
        n = bisect_right(self._starts, index) - 1
        if n >= 0 and index < self._ends[n]:
            return range(self._starts[n], self._ends[n])
        return range(index, index + 1)
