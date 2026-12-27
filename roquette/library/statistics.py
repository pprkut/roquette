# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the views show of a track besides its text: its rating, how
often it was played and when last (`fmps_rating`, `play_count` and
`last_played` in beets), read together for the rows on screen."""

import math
import sqlite3
from collections.abc import Iterable
from typing import Any, NamedTuple

from roquette.library.index import rows_by_id
from roquette.library.ratings import FIELD, half_stars


class TrackStatistics(NamedTuple):
    # In half stars, 0 for "not rated".
    rating: int = 0
    plays: int = 0
    # Seconds since the epoch; 0 if it's not known.
    last_played: float = 0.0


def _number(value: Any) -> float:
    """A field's value; 0 if it isn't a number above it."""
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, number) if math.isfinite(number) else 0.0


def read_statistics(
    connection: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, TrackStatistics]:
    """Of the tracks `ids`, each of them."""
    wanted = list(ids)
    sql = (
        "SELECT entity_id, key, value FROM item_attributes"
        f" WHERE key IN ('{FIELD}', 'play_count', 'last_played')"
        " AND entity_id IN ({})"
    )
    found = dict.fromkeys(wanted, TrackStatistics())
    for item_id, key, value in rows_by_id(connection, sql, wanted):
        track = found[item_id]
        if key == FIELD:
            found[item_id] = track._replace(rating=half_stars(value))
        elif key == "play_count":
            found[item_id] = track._replace(plays=int(_number(value)))
        else:
            found[item_id] = track._replace(last_played=_number(value))
    return found
