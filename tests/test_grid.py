# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import pytest

from roquette.modules.grid import Grid

# Titles 30 high, cells 100, three columns: a title, cells 0-2 and 3-4;
# a title and cell 5; cells 6-9 without a title. The empty shelf has none.
SHELVES = [("Albums", 5), ("EPs", 0), ("Live", 1), ("", 4)]


def grid(columns: int = 3) -> Grid:
    return Grid(SHELVES, columns, 100.0, 30.0)


def test_where_the_rows_and_cells_are() -> None:
    g = grid()
    assert len(g) == 7
    assert g.cells == 10
    assert list(g.tops) == [0, 30, 130, 230, 260, 360, 460, 560]
    assert g.height == 560
    assert [g.title(row) for row in range(7)] == [0, None, None, 2, None, None, None]
    assert [list(g.row_cells(row)) for row in range(7)] == [
        [],
        [0, 1, 2],
        [3, 4],
        [],
        [5],
        [6, 7, 8],
        [9],
    ]
    assert [g.row_of(cell) for cell in range(10)] == [1, 1, 1, 2, 2, 4, 5, 5, 5, 6]
    assert [g.shelf_of(cell) for cell in range(10)] == [0, 0, 0, 0, 0, 2, 3, 3, 3, 3]


def test_the_rows_on_screen() -> None:
    g = grid()
    assert g.rows_between(0, 130) == range(2)
    assert g.rows_between(0, 131) == range(3)
    assert g.rows_between(129, 260) == range(1, 4)
    assert g.rows_between(130, 131) == range(2, 3)
    # Beyond both ends (an elastic view), and a view without a height yet.
    assert g.rows_between(-50, 20) == range(1)
    assert g.rows_between(500, 900) == range(6, 7)
    assert g.rows_between(900, 1000) == range(6, 7)
    assert g.rows_between(40, 40) == range(1, 2)
    assert g.rows_between(0, 1000) == range(7)


def test_an_empty_grid() -> None:
    for g in (Grid(), Grid([("Albums", 0)], 3, 100.0, 30.0)):
        assert (len(g), g.cells, g.height) == (0, 0, 0)
        assert g.rows_between(0, 100) == range(0)
        assert g.navigate(-1, "down", 100) == -1


def test_showing_a_cell() -> None:
    g = grid()
    # On screen already.
    assert g.reveal(3, 30, 250) == 30
    # Above, with the title of its shelf; below, as little as needed.
    assert g.reveal(1, 200, 250) == 0
    assert g.reveal(3, 200, 250) == 130
    assert g.reveal(9, 0, 250) == 310
    assert g.reveal(5, 0, 250) == 110
    # A view lower than the title and the cell: the title's hidden.
    assert g.reveal(5, 0, 110) == 250
    assert g.reveal(5, 400, 110) == 260


@pytest.mark.parametrize(
    ("cell", "key", "to"),
    [
        (-1, "down", 0),
        (0, "left", 0),
        (2, "right", 3),
        (9, "right", 9),
        (4, "home", 0),
        (4, "end", 9),
        # To the row below, whatever is between; to its last cell if it's
        # shorter.
        (1, "down", 4),
        (2, "down", 4),
        (4, "down", 5),
        (5, "down", 6),
        (8, "down", 9),
        (9, "down", 9),
        (4, "up", 1),
        (1, "up", 1),
        # As far as a view 300 high shows; a row at least.
        (0, "page-down", 3),
        (3, "page-down", 5),
        (6, "page-up", 5),
        (9, "page-up", 5),
        (9, "page-down", 9),
    ],
)
def test_navigating(cell: int, key: str, to: int) -> None:
    assert grid().navigate(cell, key, 300.0) == to


def test_a_page_is_as_many_rows_as_fit() -> None:
    g = Grid([("", 100)], 5, 100.0, 30.0)
    assert g.navigate(2, "page-down", 420.0) == 17
    assert g.navigate(17, "page-up", 420.0) == 2
    assert g.navigate(2, "page-down", 50.0) == 7
