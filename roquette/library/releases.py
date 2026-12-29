# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What Browse needs of the releases (beets albums) besides the index:
the section each is in by its types, whether it has a cover, its place
by title and by when it was added (`Catalogue`), and the details of a
release's page (`ReleaseDetails`).

The catalogue is a few numbers a release, in columns beside the index's
(`roquette.library.index.Releases`). It's read when Browse is first
shown, not with the index: it costs the start nothing.
"""

import os
import sqlite3
from array import array
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any, NamedTuple

import beets.library

from roquette.library.grouping import fold
from roquette.library.index import (
    _float,
    _int,
    _str,
    release_types,
    rows,
    rows_by_id,
)
from roquette.library.recordings import LOSSLESS, sampling


class Section(IntEnum):
    """Where Browse shows a release, in this order."""

    ALBUMS = 0
    EPS = 1
    SINGLES = 2
    LIVE = 3
    COMPILATIONS = 4
    SOUNDTRACKS = 5
    REMIXES = 6
    OTHER = 7


# A release is in the section of the first of these types that it has:
# MusicBrainz' secondary types, then the primary ones, in beets'
# `albumtypes`. A live EP is under Live, a compilation of remixes under
# Compilations. Types that aren't here ("demo") say nothing.
_SECTIONS = {
    "soundtrack": Section.SOUNDTRACKS,
    "compilation": Section.COMPILATIONS,
    "live": Section.LIVE,
    "remix": Section.REMIXES,
    "dj-mix": Section.REMIXES,
    "mixtape/street": Section.REMIXES,
    "audiobook": Section.OTHER,
    "audio drama": Section.OTHER,
    "spokenword": Section.OTHER,
    "interview": Section.OTHER,
    "field recording": Section.OTHER,
    "album": Section.ALBUMS,
    "ep": Section.EPS,
    "single": Section.SINGLES,
}


def section(types: Iterable[str]) -> Section:
    """The section of a release of these types; Other if they're none of
    those known, or there are none."""
    has = {t.strip().lower() for t in types}
    return next((s for t, s in _SECTIONS.items() if t in has), Section.OTHER)


@dataclass(frozen=True, slots=True)
class Catalogue:
    """Of the releases it was read for, in their order. One that's no
    longer in the library is in Other, without a cover, and first in all
    orders."""

    sections: array[int] = field(default_factory=lambda: array("B"))
    # 1 for a release with a cover, as beets has it.
    covers: array[int] = field(default_factory=lambda: array("B"))
    # Its place by title; by when it was added, the newest first; and by
    # date, the oldest first and those without one last (the newest
    # first are `Credits.ranks`).
    by_title: array[int] = field(default_factory=lambda: array("I"))
    by_added: array[int] = field(default_factory=lambda: array("I"))
    by_age: array[int] = field(default_factory=lambda: array("I"))


def load_catalogue(
    library: beets.library.Library, album_ids: Sequence[int]
) -> Catalogue:
    """The catalogue of the releases `album_ids`; blocking, for the
    reader worker."""
    sections: dict[int, Section] = {}
    covers: set[int] = set()
    titles: list[tuple[str, int]] = []
    added: list[tuple[float, int]] = []
    dates: list[tuple[bool, tuple[int, ...], str, int]] = []
    sql = """
        SELECT id, albumtypes, albumtype, LENGTH(artpath), album, added,
            year, month, day, original_year, original_month, original_day
        FROM albums
    """
    with library.transaction():
        for row in rows(library, sql):
            album_id = _int(row[0])
            sections[album_id] = section(release_types(row[1], row[2]))
            if row[3]:
                covers.add(album_id)
            title = fold(_str(row[4]))
            titles.append((title, album_id))
            added.append((-_float(row[5]), album_id))
            # Its own date, or else its release group's first, as the
            # index's ranks.
            date = tuple(map(_int, row[6:9] if _int(row[6]) else row[9:12]))
            dates.append((not date[0], date, title, album_id))
    by_title = {album_id: n for n, (_, album_id) in enumerate(sorted(titles))}
    by_added = {album_id: n for n, (_, album_id) in enumerate(sorted(added))}
    by_age = {row[-1]: n for n, row in enumerate(sorted(dates))}
    return Catalogue(
        array("B", (sections.get(i, Section.OTHER) for i in album_ids)),
        array("B", (i in covers for i in album_ids)),
        array("I", (by_title.get(i, 0) for i in album_ids)),
        array("I", (by_added.get(i, 0) for i in album_ids)),
        array("I", (by_age.get(i, 0) for i in album_ids)),
    )


class ReleaseDetails(NamedTuple):
    """What a release's page shows of it."""

    title: str
    albumartist: str
    disambig: str
    types: tuple[str, ...]
    # Year, month and day, 0 for what isn't known: of the release, and of
    # the first one of its release group.
    date: tuple[int, int, int]
    original_date: tuple[int, int, int]
    label: str
    catalognum: str
    country: str
    barcode: str
    genres: tuple[str, ...]
    # Seconds since the epoch, 0 if it's not known.
    added: float
    cover: Path | None
    # Of its tracks in the library: how many, their length, and their
    # media ("CD") and quality ("FLAC 16 bit / 44.1 kHz"), each once.
    tracks: int
    length: float
    media: tuple[str, ...]
    quality: tuple[str, ...]


_DETAILS = """
    SELECT id, album, albumartist, albumdisambig, albumtypes, albumtype,
        year, month, day, original_year, original_month, original_day,
        label, catalognum, country, barcode, genres, added, artpath
    FROM albums WHERE id IN ({})
"""
_TRACKS = """
    SELECT album_id, length, media, format, bitdepth, samplerate, bitrate
    FROM items WHERE album_id IN ({}) ORDER BY disc, track, id
"""


def read_release_details(
    connection: sqlite3.Connection, album_ids: Iterable[int]
) -> dict[int, ReleaseDetails]:
    """The details of the releases `album_ids`; those not in the library
    are left out. Within beets' music directory context, as
    `read_release_text`."""
    wanted = list(album_ids)
    tracks: dict[int, list[tuple[Any, ...]]] = {}
    for row in rows_by_id(connection, _TRACKS, wanted):
        tracks.setdefault(_int(row[0]), []).append(row[1:])
    fields = beets.library.Album._fields
    found = {}
    for row in rows_by_id(connection, _DETAILS, wanted):
        album_id = _int(row[0])
        on_it = tracks.get(album_id, [])
        cover = fields["artpath"].from_sql(row[18])
        genres = fields["genres"].from_sql(row[16]) if row[16] else ()
        found[album_id] = ReleaseDetails(
            title=_str(row[1]),
            albumartist=_str(row[2]),
            disambig=_str(row[3]),
            types=release_types(row[4], row[5]),
            date=(_int(row[6]), _int(row[7]), _int(row[8])),
            original_date=(_int(row[9]), _int(row[10]), _int(row[11])),
            label=_str(row[12]),
            catalognum=_str(row[13]),
            country=_str(row[14]),
            barcode=_str(row[15]),
            genres=tuple(_str(g) for g in genres if g),
            added=_float(row[17]),
            cover=Path(os.fsdecode(cover)) if cover else None,
            tracks=len(on_it),
            length=sum(_float(t[0]) for t in on_it),
            media=tuple(dict.fromkeys(_str(t[1]) for t in on_it if t[1])),
            quality=_quality(on_it),
        )
    return found


def _quality(tracks: Iterable[tuple[Any, ...]]) -> tuple[str, ...]:
    """The formats of tracks (rows of `_TRACKS`, without the id): lossless
    ones with their bit depth and sample rate, lossy ones with the
    bitrate they have on average."""
    lossless: dict[str, None] = {}
    lossy: dict[str, list[int]] = {}
    for _, _, name, bitdepth, samplerate, bitrate in tracks:
        kind = _str(name)
        if kind in LOSSLESS:
            text = f"{kind} {sampling(_int(bitdepth), _int(samplerate))}"
            lossless[text.strip()] = None
        elif kind:
            lossy.setdefault(kind, []).append(_int(bitrate))
    found = list(lossless)
    for kind, rates in lossy.items():
        rate = round(sum(rates) / len(rates) / 1000)
        found.append(f"{kind} {rate:,} kbit/s" if rate else kind)
    return tuple(found)
