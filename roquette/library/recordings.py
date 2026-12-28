# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The recording index: which tracks are versions of the same recording.

Tracks are versions of one recording when they share `mb_trackid`
(docs/PLAN.md, "Recording versions"). Only recordings with more than one
version are indexed, about 1,000 of the dev library's 11,800 tracks; the
rest are their own group and cost nothing. The index maps each of those
tracks to the ids of all versions, best first: 33 ms and 0.1 MiB for the
dev library (docs/decisions/0003-library.md).
"""

import sqlite3
from collections.abc import Iterable
from typing import NamedTuple

import beets.library

from roquette.library.index import rows_by_id

# Formats as beets (mediafile) names them.
LOSSLESS = frozenset({"FLAC", "ALAC", "WAVE", "AIFF", "APE", "WavPack", "TTA", "DSF"})


class Version(NamedTuple):
    id: int
    recording: str
    format: str
    bitdepth: int
    samplerate: int
    bitrate: int
    length: float


def rank(version: Version) -> tuple[bool, int, int, int, float]:
    """The sort key of the best version first: lossless over lossy, then
    bit depth, sample rate, bitrate and length, each highest first."""
    return (
        version.format not in LOSSLESS,
        -version.bitdepth,
        -version.samplerate,
        -version.bitrate,
        -version.length,
    )


_VERSIONS = """
    SELECT id, mb_trackid, format, bitdepth, samplerate, bitrate, length
    FROM items
    WHERE mb_trackid IN (
        SELECT mb_trackid FROM items
        WHERE mb_trackid != ''
        GROUP BY mb_trackid HAVING count(*) > 1
    )
"""


def load_versions(library: beets.library.Library) -> list[Version]:
    """The tracks of recordings with more than one version; blocking."""
    with library.transaction() as tx:
        return [
            Version(
                row[0],
                row[1],
                row[2] or "",
                row[3] or 0,
                row[4] or 0,
                row[5] or 0,
                row[6] or 0.0,
            )
            for row in tx.query(_VERSIONS)
        ]


def index_versions(versions: Iterable[Version]) -> dict[int, tuple[int, ...]]:
    """Each track id to the ids of its recording's versions, best first.

    The tuple is shared by the versions of one recording.
    """
    by_recording: dict[str, list[Version]] = {}
    for version in versions:
        by_recording.setdefault(version.recording, []).append(version)
    index: dict[int, tuple[int, ...]] = {}
    for group in by_recording.values():
        if len(group) < 2:
            continue
        ids = tuple(v.id for v in sorted(group, key=rank))
        for track_id in ids:
            index[track_id] = ids
    return index


class VersionText(NamedTuple):
    """What the views show of a version."""

    # The release it's on (0 for a singleton), and its year.
    album_id: int
    album: str
    year: int
    format: str
    bitdepth: int
    samplerate: int
    bitrate: int
    length: float
    albumtype: str = ""

    @property
    def release(self) -> str:
        """The release it's on: "Wish You Were Here (1975)", with its type
        if it isn't an album: "Wish You Were Here (1975, single)"."""
        name, kind = "Singleton", ""
        if self.album_id:
            name = self.album
            kind = "" if self.albumtype.lower() == "album" else self.albumtype
        known = ", ".join(part for part in (str(self.year or ""), kind) if part)
        return f"{name} ({known})" if known else name

    @property
    def quality(self) -> str:
        """What it's ranked by: "FLAC · 24 bit / 96 kHz · 2,810 kbit/s"."""
        depth = f"{self.bitdepth} bit" if self.bitdepth else ""
        rate = f"{self.samplerate / 1000:g} kHz" if self.samplerate else ""
        sampling = " / ".join(part for part in (depth, rate) if part)
        bitrate = f"{round(self.bitrate / 1000):,} kbit/s" if self.bitrate else ""
        return " · ".join(part for part in (self.format, sampling, bitrate) if part)


def read_version_text(
    connection: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, VersionText]:
    """The text of the versions `ids`; ids not in the library are left
    out."""
    sql = (
        "SELECT id, album_id, album, year,"
        " format, bitdepth, samplerate, bitrate, length, albumtype"
        " FROM items WHERE id IN ({})"
    )
    return {
        row[0]: VersionText(
            row[1] or 0,
            row[2] or "",
            row[3] or 0,
            row[4] or "",
            row[5] or 0,
            row[6] or 0,
            row[7] or 0,
            row[8] or 0.0,
            row[9] or "",
        )
        for row in rows_by_id(connection, sql, list(ids))
    }
