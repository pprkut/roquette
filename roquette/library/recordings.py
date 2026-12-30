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

import math
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

import beets.library

from roquette.library.index import _float, _int, _str, rows_by_id

# Formats as beets (mediafile) names them.
DSD = "DSD Stream File"
LOSSLESS = frozenset(
    {"FLAC", "ALAC", "WAVE", "AIFF", "APE", "WavPack", "TTA", DSD},
)


# How far ahead a version is by its dynamics (dB) or its length (seconds):
# less than that says nothing.
DYNAMICS_AHEAD = 1.0
LENGTH_AHEAD = 2.0


class Version(NamedTuple):
    id: int
    recording: str
    format: str
    bitdepth: int
    samplerate: int
    bitrate: int
    length: float
    # ReplayGain's of the track: the gain in dB, and the peak (1.0 is full
    # scale); None if it has none.
    gain: float | None = None
    peak: float | None = None
    # The release's, 0 if unknown.
    year: int = 0

    @property
    def dynamics(self) -> float | None:
        """How far the peak is above the loudness, in dB: higher for a
        master that's compressed less, whatever its level (which
        ReplayGain evens out). Only to compare versions: it's off by
        ReplayGain's reference level."""
        if self.gain is None or not self.peak or self.peak < 0:
            return None
        dynamics = self.gain + 20 * math.log10(self.peak)
        return dynamics if math.isfinite(dynamics) else None


def _highest(
    value: Callable[[Version], float],
) -> Callable[[list[Version]], list[Version]]:
    def choose(versions: list[Version]) -> list[Version]:
        highest = max(map(value, versions))
        return [v for v in versions if value(v) == highest]

    return choose


def _bitrate(version: Version) -> int:
    """Of a lossless file, it says how well the music compresses."""
    return 0 if version.format in LOSSLESS else version.bitrate


def _lossless(version: Version) -> int:
    """DSD is between lossy files and lossless PCM: its 1 bit at some MHz
    can't be compared with PCM's bit depth and sample rate."""
    if version.format == DSD:
        return 1
    return 2 if version.format in LOSSLESS else 0


def _most_dynamic(versions: list[Version]) -> list[Version]:
    """All, if it isn't known of one."""
    known = [(v, v.dynamics) for v in versions]
    values = [dynamics for _, dynamics in known if dynamics is not None]
    if len(values) < len(versions):
        return versions
    least = max(values) - DYNAMICS_AHEAD
    return [v for v, dynamics in known if dynamics is not None and dynamics > least]


def _longest(versions: list[Version]) -> list[Version]:
    least = max(v.length for v in versions) - LENGTH_AHEAD
    return [v for v in versions if v.length > least]


def _oldest(versions: list[Version]) -> list[Version]:
    year = min((v.year for v in versions if v.year), default=0)
    return [v for v in versions if v.year == year]


# What makes a version the best, in this order: each leaves those that
# are as good as each other. Lossy files are compared by their bitrate,
# lossless ones by their bit depth and sample rate: what a lossy file says
# of its bit depth depends on the format (none for MP3, 16 for AAC).
# Not a sort key, as versions a little apart
# are as good: of three, the first may be as good as the second and the
# second as the third, but not the first as the third.
CRITERIA: dict[str, Callable[[list[Version]], list[Version]]] = {
    "lossless": _highest(_lossless),
    "bit depth": _highest(lambda v: v.bitdepth if v.format in LOSSLESS else 0),
    "sample rate": _highest(lambda v: v.samplerate if v.format in LOSSLESS else 0),
    "bitrate": _highest(_bitrate),
    "dynamics": _most_dynamic,
    "length": _longest,
    "release year": _oldest,
}


def best_first(versions: Iterable[Version]) -> list[Version]:
    """The versions of a recording: the best, the best of the others, and
    so on. Those nothing tells apart are in the order of their ids."""
    left = sorted(versions, key=lambda v: v.id)
    ordered = []
    while left:
        found = left
        for choose in CRITERIA.values():
            if len(found) == 1:
                break
            # All, should values that make no sense rule out every one.
            found = choose(found) or found
        ordered.append(found[0])
        left.remove(found[0])
    return ordered


_VERSIONS = """
    SELECT id, mb_trackid, format, bitdepth, samplerate, bitrate, length,
        rg_track_gain, rg_track_peak, year
    FROM items
    WHERE mb_trackid IN (
        SELECT mb_trackid FROM items
        WHERE mb_trackid != ''
        GROUP BY mb_trackid HAVING count(*) > 1
    )
"""


def _known(value: Any) -> float | None:
    """A number, or None if it isn't one: 0 dB would be a gain."""
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def load_versions(library: beets.library.Library) -> list[Version]:
    """The tracks of recordings with more than one version; blocking."""
    with library.transaction() as tx:
        return [
            Version(
                row[0],
                _str(row[1]),
                _str(row[2]),
                _int(row[3]),
                _int(row[4]),
                _int(row[5]),
                _float(row[6]),
                _known(row[7]),
                _known(row[8]),
                _int(row[9]),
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
        ids = tuple(v.id for v in best_first(group))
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
    The format says something only if one is lossy or DSD, the bitrate
    only of lossy ones."""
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
    if any(v.format not in LOSSLESS or v.format == DSD for v in known):
        if len({v.format for v in known}) > 1:
            parts.append(version.format)
        if len({_lossy_bitrate(v) for v in known}) > 1:
            parts.append(_lossy_bitrate(version))
    if len({_sampling(v) for v in known}) > 1:
        parts.append(_sampling(version))
    return " · ".join(part for part in parts if part)


def sampling(bitdepth: int, samplerate: int) -> str:
    """ "16 bit / 44.1 kHz", without what's 0 (unknown)."""
    depth = f"{bitdepth} bit" if bitdepth else ""
    rate = f"{samplerate / 1000:g} kHz" if samplerate else ""
    return " / ".join(part for part in (depth, rate) if part)


def _sampling(version: VersionText) -> str:
    return sampling(version.bitdepth, version.samplerate)


def _lossy_bitrate(version: VersionText) -> str:
    if version.format in LOSSLESS or not version.bitrate:
        return ""
    return f"{round(version.bitrate / 1000):,} kbit/s"


def track_quality(version: VersionText) -> str:
    """A track's format, and how it's sampled: "FLAC 16 bit / 44.1 kHz".
    A lossy one has its bitrate instead of the bit depth, which says
    nothing about it: "MP3 320 kbit/s / 44.1 kHz"."""
    if version.format in LOSSLESS:
        detail = _sampling(version)
    else:
        parts = (_lossy_bitrate(version), sampling(0, version.samplerate))
        detail = " / ".join(part for part in parts if part)
    return f"{version.format} {detail}".strip()


# A track without its artists' ids counts as its album artists'.
_ARTIST_TRACKS = """
    SELECT id, title, trackdisambig FROM items
    WHERE instr(mb_artistids, :artist)
        OR (IFNULL(mb_artistids, '') = '' AND instr(mb_albumartistids, :artist))
"""
_UNKNOWN_TRACKS = """
    SELECT id, title, trackdisambig FROM items
    WHERE IFNULL(mb_artistids, '') = '' AND IFNULL(mb_albumartistids, '') = ''
"""


def read_artist_tracks(connection: sqlite3.Connection, artist: str) -> dict[int, str]:
    """The titles of the tracks credited to the artist with this
    MusicBrainz id, by the tracks' ids: on releases of others too. For "",
    those of tracks without any artist's id. With what tells recordings of
    the same title apart, as MusicBrainz has it: "Numb (live, 2003)"."""
    sql = _ARTIST_TRACKS if artist else _UNKNOWN_TRACKS
    found = {}
    for item_id, name, disambig in connection.execute(
        sql, {"artist": artist} if artist else {}
    ):
        title, note = _str(name), _str(disambig)
        if note and _plain(note) not in _plain(title):
            title = f"{title} ({note})"
        found[_int(item_id)] = title
    return found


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
            _int(row[1]),
            _str(row[2]),
            _str(row[3]),
            _str(row[4]),
            _str(row[5]),
            _str(row[6]),
            _str(row[7]),
            _int(row[8]),
            _int(row[9]),
            _int(row[10]),
            _float(row[11]),
        )
        for row in rows_by_id(connection, sql, list(ids))
    }
