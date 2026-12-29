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
import unicodedata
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
    """What the views show of a version: the release it's on, and what's
    different about it (`version_detail`)."""

    # The release it's on, 0 for a singleton.
    album_id: int
    album: str
    # The release's disambiguation ("limited edition"), and its country.
    disambig: str
    country: str
    title: str
    artist: str
    format: str
    bitdepth: int
    samplerate: int
    bitrate: int
    length: float

    @property
    def release(self) -> str:
        return self.album if self.album_id else "Singleton"


def _plain(text: str) -> str:
    """The text without what's only another way to write it: case,
    punctuation, spaces, "&" for "and"."""
    folded = unicodedata.normalize("NFKC", text).casefold().replace("&", "and")
    return "".join(c for c in folded if c.isalnum()) or folded


def _edition(version: VersionText, versions: Iterable[VersionText]) -> str:
    """What tells the release a version is on from those of the same name
    that others of the recording's `versions` are on: its disambiguation,
    and its country if that isn't enough. "" if there are none."""
    if not version.album_id:
        return ""
    name = _plain(version.album)
    others = [
        v
        for v in versions
        if v.album_id not in (0, version.album_id) and _plain(v.album) == name
    ]
    if not others:
        return ""
    disambig = _plain(version.disambig)
    alike = [v for v in others if _plain(v.disambig) == disambig]
    country = any(v.country != version.country for v in alike)
    known = (version.disambig, version.country if country else "")
    return ", ".join(part for part in known if part)


def version_detail(
    version: VersionText, track: VersionText | None, versions: Iterable[VersionText]
) -> str:
    """What's different about a version: the edition, if another of the
    recording's `versions` is on a release of the same name; its title and
    artist, if they aren't those of `track`, the version it's shown below
    (None while it isn't known); and the quality the versions differ in.
    The format and the bitrate say something only if one is lossy."""
    known = list(versions)
    parts = [_edition(version, known)]
    if track is not None:
        parts += [
            text
            for text, shown in (
                (version.title, track.title),
                (version.artist, track.artist),
            )
            if _plain(text) != _plain(shown)
        ]
    if any(v.format not in LOSSLESS for v in known):
        if len({v.format for v in known}) > 1:
            parts.append(version.format)
        if len({_lossy_bitrate(v) for v in known}) > 1:
            parts.append(_lossy_bitrate(version))
    if len({_sampling(v) for v in known}) > 1:
        parts.append(_sampling(version))
    return " · ".join(part for part in parts if part)


def _sampling(version: VersionText) -> str:
    depth = f"{version.bitdepth} bit" if version.bitdepth else ""
    rate = f"{version.samplerate / 1000:g} kHz" if version.samplerate else ""
    return " / ".join(part for part in (depth, rate) if part)


def _lossy_bitrate(version: VersionText) -> str:
    if version.format in LOSSLESS or not version.bitrate:
        return ""
    return f"{round(version.bitrate / 1000):,} kbit/s"


def read_version_text(
    connection: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, VersionText]:
    """The text of the versions `ids`; ids not in the library are left
    out."""
    sql = (
        "SELECT id, album_id, album, albumdisambig, country, title, artist,"
        " format, bitdepth, samplerate, bitrate, length"
        " FROM items WHERE id IN ({})"
    )
    return {
        row[0]: VersionText(
            row[1] or 0,
            row[2] or "",
            row[3] or "",
            row[4] or "",
            row[5] or "",
            row[6] or "",
            row[7] or "",
            row[8] or 0,
            row[9] or 0,
            row[10] or 0,
            row[11] or 0.0,
        )
        for row in rows_by_id(connection, sql, list(ids))
    }
