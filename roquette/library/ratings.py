# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The ratings of the tracks: `fmps_rating` in beets, 0 to 1.

roquette counts them in half stars, 1 to 10; 0 is "not rated". A track
that isn't rated has no `fmps_rating`: clearing a rating removes the
field, so that `beet ls fmps_rating:..0.3` finds the tracks rated low,
not the ones without a rating. A 0.0 written by something else
(Amarok's tags have it for tracks it never rated) is "not rated" too
(docs/decisions/0014-ratings.md).
"""

import math
import sqlite3
from collections.abc import Iterable
from typing import Any, Protocol

from roquette.library.index import rows_by_id

FIELD = "fmps_rating"
# Five stars, in half stars.
HIGHEST = 10


class Ratings(Protocol):
    """The library service, as the views use it for ratings (in half
    stars, 0 for "not rated")."""

    @property
    def writable(self) -> bool: ...

    async def ratings(self, ids: Iterable[int]) -> dict[int, int]: ...

    def ratings_now(self, ids: Iterable[int]) -> dict[int, int] | None:
        """`ratings` without waiting; None when they can't be read now."""
        ...

    def rate(self, ids: Iterable[int], rating: int) -> None: ...


def half_stars(value: Any) -> int:
    """The rating of a field's (or a tag's) value; 0 if it isn't one."""
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number):
        return 0
    return max(0, min(HIGHEST, round(number * HIGHEST)))


def field_value(rating: int) -> float | None:
    """What beets keeps for a rating; None for no field."""
    if not 0 <= rating <= HIGHEST:
        raise ValueError(f"a rating is 0 to {HIGHEST} half stars, not {rating}")
    return rating / HIGHEST if rating else None


def read_ratings(connection: sqlite3.Connection, ids: Iterable[int]) -> dict[int, int]:
    """The ratings of the tracks `ids`, 0 for the ones without."""
    wanted = list(ids)
    sql = (
        "SELECT entity_id, value FROM item_attributes"
        f" WHERE key = '{FIELD}' AND entity_id IN ({{}})"
    )
    found = dict.fromkeys(wanted, 0)
    for item_id, value in rows_by_id(connection, sql, wanted):
        found[item_id] = half_stars(value)
    return found
