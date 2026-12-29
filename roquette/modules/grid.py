# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The geometry of a grid of cells in shelves, each below its title: which
row is where, which rows are on screen, where the keys go.

Slint's ListView places the rows it hasn't made by the average height of
those it has, so what's shown jumps in a list whose rows differ in
height (docs/decisions/0010-tree-covers.md), and a title is much lower
than a row of covers. Here every row's place is known, and the view
makes the rows it's told to (`rows_between`).
"""

from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from itertools import accumulate


class Grid:
    """`shelves` are their titles ("" for a shelf without one) and how
    many cells they have. The cells are numbered through the shelves, and
    so are the rows, of which a title is one. Heights are in logical
    pixels."""

    def __init__(
        self,
        shelves: Sequence[tuple[str, int]] = (),
        columns: int = 1,
        cell_height: float = 1.0,
        title_height: float = 1.0,
    ) -> None:
        self.columns = max(1, columns)
        self.cell_height = cell_height
        # The first cell of each shelf, and the end.
        self.starts = array("I", accumulate((n for _, n in shelves), initial=0))
        # Where each row starts, and the end; its first cell, and the end
        # (a title has none: the next row starts with the same).
        self.tops = array("d", [0.0])
        self.firsts = array("I", [0])
        self._titles: dict[int, int] = {}
        for shelf, (title, count) in enumerate(shelves):
            if title and count:
                self._titles[len(self)] = shelf
                self._add(title_height, 0)
            for first in range(0, count, self.columns):
                self._add(cell_height, min(self.columns, count - first))

    def _add(self, height: float, cells: int) -> None:
        self.tops.append(self.tops[-1] + height)
        self.firsts.append(self.firsts[-1] + cells)

    def __len__(self) -> int:
        """How many rows there are."""
        return len(self.tops) - 1

    @property
    def cells(self) -> int:
        return self.firsts[-1]

    @property
    def height(self) -> float:
        return self.tops[-1]

    def title(self, row: int) -> int | None:
        """The shelf whose title the row is, None for a row of cells."""
        return self._titles.get(row)

    def row_cells(self, row: int) -> range:
        """The cells of a row; none for a title."""
        return range(self.firsts[row], self.firsts[row + 1])

    def shelf_of(self, cell: int) -> int:
        return bisect_right(self.starts, cell) - 1

    def row_of(self, cell: int) -> int:
        # The last row that starts with it or one before: not a title.
        return bisect_right(self.firsts, cell) - 1

    def rows_between(self, top: float, bottom: float) -> range:
        """The rows any part of which is between two heights."""
        if not len(self):
            return range(0)
        first = min(max(0, bisect_right(self.tops, top) - 1), len(self) - 1)
        last = min(len(self), bisect_left(self.tops, bottom))
        return range(first, max(last, first + 1))

    def reveal(self, cell: int, y: float, height: float) -> float:
        """Where the view scrolls to from `y` to show the cell; with the
        title above it, for a cell in a shelf's first row, if both fit."""
        row = self.row_of(cell)
        top, bottom = self.tops[row], self.tops[row + 1]
        if self.title(row - 1) is not None and bottom - self.tops[row - 1] <= height:
            top = self.tops[row - 1]
        if top < y:
            return top
        return max(y, min(top, bottom - height))

    def navigate(self, cell: int, key: str, height: float) -> int:
        """The cell a key moves the selection to from `cell`, or from none
        (-1), in a view `height` high; -1 if there are no cells."""
        last = self.cells - 1
        if cell < 0 or last < 0:
            return min(0, last)
        if key in ("left", "right"):
            return max(0, min(last, cell + (1 if key == "right" else -1)))
        if key in ("home", "end"):
            return 0 if key == "home" else last
        step = 1 if key in ("down", "page-down") else -1
        start = row = self.row_of(cell)
        column = cell - self.firsts[row]
        # A row away, or as many as fit.
        away = height - self.cell_height if key.startswith("page") else 0.0
        found = row
        while 0 <= row + step < len(self):
            row += step
            if not self.row_cells(row):
                continue
            if found != start and abs(self.tops[row] - self.tops[start]) > away:
                break
            found = row
            if not away > 0:
                break
        cells = self.row_cells(found)
        return min(cells.start + column, cells.stop - 1)
