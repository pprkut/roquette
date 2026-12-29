# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The text of the rows on screen, read on the event loop's thread.

Reading it through the reader worker hands the GIL back and forth with
the main thread for every row, which costs the views frames, and the
rows come into view empty when they scroll faster than the round trip
(docs/PLAN.md, M5: 49 fps on the desktop, 28 at ten times the speed).
A block of rows by id takes well under a millisecond, so the views read
them right where they're shown, through a read-only connection of their
own whose busy timeout is 0: it never waits. While another program
holds a lock that keeps readers out (`beet` committing; a journal that
isn't WAL), the read fails at once and the views fall back to the
reader worker, which waits for the lock as before
(docs/decisions/0007-main-window.md, amending 0003).

No beets `Library` here: a beets transaction takes a lock shared by the
library's threads, which the reader may hold while it waits for the
database.
"""

import logging
import os
import sqlite3
import time
from collections.abc import Callable, Iterable

from beets import context

from roquette.library.config import LibraryConfig
from roquette.library.index import (
    MediumText,
    ReleaseText,
    TrackText,
    read_medium_text,
    read_release_text,
    read_track_text,
)
from roquette.library.ratings import read_ratings
from roquette.library.recordings import VersionText, read_version_text
from roquette.library.releases import ReleaseDetails, read_release_details
from roquette.library.statistics import TrackStatistics, read_statistics

log = logging.getLogger(__name__)

# After a read that failed, the reads go to the reader this long without
# trying: `beet` may hold the lock for a while.
BACK_OFF = 0.5


class ScreenReader:
    """On the event loop's thread only."""

    def __init__(self, settings: LibraryConfig) -> None:
        self._path = settings.database
        self._directory = os.fsencode(settings.directory)
        self._connection: sqlite3.Connection | None = None
        self._retry_at = 0.0
        # Reads that fell back to the reader, for the measurements.
        self.busy = 0

    def track_text(self, ids: Iterable[int]) -> dict[int, TrackText] | None:
        """The text of the tracks `ids`, or None if it can't be read now."""
        wanted = list(ids)
        return self._read(lambda connection: read_track_text(connection, wanted))

    def release_text(self, ids: Iterable[int]) -> dict[int, ReleaseText] | None:
        wanted = list(ids)
        return self._read(lambda connection: read_release_text(connection, wanted))

    def release_details(self, ids: Iterable[int]) -> dict[int, ReleaseDetails] | None:
        wanted = list(ids)
        return self._read(lambda connection: read_release_details(connection, wanted))

    def medium_text(self, ids: Iterable[int]) -> dict[int, MediumText] | None:
        wanted = list(ids)
        return self._read(lambda connection: read_medium_text(connection, wanted))

    def version_text(self, ids: Iterable[int]) -> dict[int, VersionText] | None:
        wanted = list(ids)
        return self._read(lambda connection: read_version_text(connection, wanted))

    def ratings(self, ids: Iterable[int]) -> dict[int, int] | None:
        wanted = list(ids)
        return self._read(lambda connection: read_ratings(connection, wanted))

    def statistics(self, ids: Iterable[int]) -> dict[int, TrackStatistics] | None:
        wanted = list(ids)
        return self._read(lambda connection: read_statistics(connection, wanted))

    def close(self) -> None:
        """Close the connection; the next read opens another (the
        database may have been replaced)."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _read[T](self, job: Callable[[sqlite3.Connection], T]) -> T | None:
        if time.monotonic() < self._retry_at:
            self.busy += 1
            return None
        try:
            if self._connection is None:
                self._connection = sqlite3.connect(
                    f"{self._path.absolute().as_uri()}?mode=ro",
                    uri=True,
                    timeout=0,
                )
            connection = self._connection
            with context.music_dir(self._directory):
                # More ids than fit in one statement take several: one
                # transaction, so that a commit between them doesn't mix
                # the text of two states of the library.
                connection.execute("BEGIN")
                try:
                    return job(connection)
                finally:
                    # Read only: nothing to keep.
                    connection.rollback()
        except Exception as error:
            # Locked or busy, mostly; anything else (an error of SQLite's,
            # or a value beets can't convert) the reader reports. Not
            # raised here: this runs inside a view's model, for Slint.
            self.busy += 1
            self._retry_at = time.monotonic() + BACK_OFF
            log.debug("the rows' text from the reader: %s", error)
            if not isinstance(error, sqlite3.OperationalError):
                self.close()
            return None
