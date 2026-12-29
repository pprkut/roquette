# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The resident index of a beets library: columns of numbers.

A beets `Item` carries every field and its flexible attributes, and
even S1's tuples of the text a view shows cost 660 bytes a track, 74 MiB
for ten times the library. The index keeps the numbers it sorts and
groups by as `array`s in the collection's order (album artist, release,
medium, track), about 30 bytes a track; the text the views show is read
by id for the rows on screen (`track_text`, `release_text`). Album
artists are the one text kept, once each, for the grouping and the
tree. Both are read with narrow SQL, never through Items
(docs/decisions/0003-library.md).

The artists a release or a singleton is credited to (`Credits`) are
known by their MusicBrainz ids, never by their names: "Christina
Aguilera feat. Redman" is two artists, Christina Aguilera and Redman,
and another artist of the same name is a third. Releases and singletons
without ids are credited to `UNKNOWN`.
"""

import math
import os
import sqlite3
from array import array
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import beets.library
from beets.dbcore.types import MULTI_VALUE_DELIMITER

from roquette.library.order import ALBUMARTIST_SORT, ARTIST, COLLECTION_ORDER
from roquette.playback.gain import ReplayGain

_TRACKS = f"""
    SELECT id, album_id, {ARTIST}, disc, track, length
    FROM items
    ORDER BY {COLLECTION_ORDER}
"""

_RELEASES = f"""
    SELECT id, albumartist, year
    FROM albums
    ORDER BY {ALBUMARTIST_SORT}, albumartist,
        COALESCE(NULLIF(original_year, 0), year),
        album COLLATE NOCASE, id
"""


@dataclass(frozen=True, slots=True)
class Tracks:
    """The tracks in the collection's order; `artist` is the number of
    the album artist (or the artist of a singleton without one)."""

    ids: array[int] = field(default_factory=lambda: array("q"))
    album_ids: array[int] = field(default_factory=lambda: array("q"))
    artists: array[int] = field(default_factory=lambda: array("I"))
    discs: array[int] = field(default_factory=lambda: array("h"))
    numbers: array[int] = field(default_factory=lambda: array("h"))
    lengths: array[float] = field(default_factory=lambda: array("f"))

    def __len__(self) -> int:
        return len(self.ids)


@dataclass(frozen=True, slots=True)
class Releases:
    """The releases (beets albums) in the collection's order."""

    ids: array[int] = field(default_factory=lambda: array("q"))
    artists: array[int] = field(default_factory=lambda: array("I"))
    years: array[int] = field(default_factory=lambda: array("h"))

    def __len__(self) -> int:
        return len(self.ids)


# The artist of the releases and singletons without MusicBrainz ids.
UNKNOWN = 0


@dataclass(frozen=True, slots=True)
class Credits:
    """The artists credited with the releases and singletons, by number:
    their MusicBrainz ids ("" for `UNKNOWN`), names and sort names, as
    the first release (or singleton) with them has them.

    Release `n` of `Releases` is credited to `release_artists[
    release_starts[n] : release_starts[n + 1]]`, and `ranks[n]` is its
    place by date, the newest first, then title. The singletons are by
    title, credited the same way.
    """

    mbids: list[str] = field(default_factory=lambda: [""])
    names: list[str] = field(default_factory=lambda: ["Unknown"])
    sorts: list[str] = field(default_factory=lambda: [""])
    release_starts: array[int] = field(default_factory=lambda: array("I", [0]))
    release_artists: array[int] = field(default_factory=lambda: array("I"))
    ranks: array[int] = field(default_factory=lambda: array("I"))
    singletons: array[int] = field(default_factory=lambda: array("q"))
    singleton_starts: array[int] = field(default_factory=lambda: array("I", [0]))
    singleton_artists: array[int] = field(default_factory=lambda: array("I"))

    def of_release(self, release: int) -> array[int]:
        starts = self.release_starts
        return self.release_artists[starts[release] : starts[release + 1]]

    def of_singleton(self, singleton: int) -> array[int]:
        starts = self.singleton_starts
        return self.singleton_artists[starts[singleton] : starts[singleton + 1]]


@dataclass(frozen=True, slots=True)
class LibraryIndex:
    tracks: Tracks
    releases: Releases
    # The album artists' names, by their number.
    artists: list[str]
    credits: Credits = field(default_factory=Credits)


def rows(
    library: beets.library.Library, sql: str, subvals: Sequence[object] = ()
) -> Iterator[tuple[Any, ...]]:
    """The rows of a query as plain tuples, one at a time, within a
    transaction of the caller's."""
    cursor = library._connection().execute(sql, subvals)
    cursor.row_factory = None
    return iter(cursor)


def load_index(library: beets.library.Library) -> LibraryIndex:
    """Read the index; blocking, so for the reader worker."""
    tracks = Tracks()
    releases = Releases()
    artists: list[str] = []
    numbers: dict[str, int] = {}

    def artist(name: object) -> int:
        text = str(name or "")
        number = numbers.get(text)
        if number is None:
            number = numbers[text] = len(artists)
            artists.append(text)
        return number

    with library.transaction():
        for row in rows(library, _TRACKS):
            tracks.ids.append(_int(row[0]))
            tracks.album_ids.append(_int(row[1]))
            tracks.artists.append(artist(row[2]))
            tracks.discs.append(_short(row[3]))
            tracks.numbers.append(_short(row[4]))
            tracks.lengths.append(_float(row[5]))
        for row in rows(library, _RELEASES):
            releases.ids.append(_int(row[0]))
            releases.artists.append(artist(row[1]))
            releases.years.append(_short(row[2]))
        credits = _load_credits(library, releases)
    return LibraryIndex(tracks, releases, artists, credits)


# The artists of a release, from its first item: beets keeps the list of
# ids only on the items (the albums' `mb_albumartistids` may be empty).
_RELEASE_CREDITS = """
    SELECT album_id, mb_albumartistids, albumartists, albumartists_sort,
        albumartist, albumartist_sort
    FROM items
    WHERE id IN (
        SELECT MIN(id) FROM items WHERE IFNULL(album_id, 0) != 0
        GROUP BY album_id)
"""

# The newest first, by the release's own full date: a reissue by when
# it was reissued, not by its release group's first date (`original_*`),
# which is only for a release without a date of its own. An unknown
# month or day after the known ones of its year; without a year, last.
_OWN_DATE = "IFNULL(year, 0) > 0"
_RANKS = f"""
    SELECT id FROM albums
    ORDER BY COALESCE(NULLIF(year, 0), original_year, 0) DESC,
        IFNULL(CASE WHEN {_OWN_DATE} THEN month ELSE original_month END, 0) DESC,
        IFNULL(CASE WHEN {_OWN_DATE} THEN day ELSE original_day END, 0) DESC,
        album COLLATE NOCASE, id
"""

# A singleton's artists are its album artists, or its artists when it
# has no album artist ids and its album artist is empty or its artist
# (as `beet import -s` leaves them).
_ALBUM_ARTISTS = """(IFNULL(mb_albumartistids, '') != ''
    OR IFNULL(albumartist, '') NOT IN ('', IFNULL(artist, '')))"""
_SINGLETON_CREDITS = f"""
    SELECT id,
        CASE WHEN {_ALBUM_ARTISTS} THEN mb_albumartistids ELSE mb_artistids END,
        CASE WHEN {_ALBUM_ARTISTS} THEN albumartists ELSE artists END,
        CASE WHEN {_ALBUM_ARTISTS} THEN albumartists_sort ELSE artists_sort END,
        CASE WHEN {_ALBUM_ARTISTS} THEN albumartist ELSE artist END,
        CASE WHEN {_ALBUM_ARTISTS} THEN albumartist_sort ELSE artist_sort END
    FROM items
    WHERE IFNULL(album_id, 0) = 0
    ORDER BY title COLLATE NOCASE, id
"""


def _split(value: object) -> list[str]:
    text = _str(value)
    return text.split(MULTI_VALUE_DELIMITER) if text else []


def _load_credits(library: beets.library.Library, releases: Releases) -> Credits:
    credits = Credits()
    numbers: dict[str, int] = {}

    def credited(row: tuple[Any, ...]) -> list[int]:
        """The artists of (ids, names, sort names, the tag, its sort
        name); `UNKNOWN` without ids."""
        ids = [i for i in _split(row[0]) if i]
        if not ids:
            return [UNKNOWN]
        names, sorts = _split(row[1]), _split(row[2])
        found: list[int] = []
        for n, mbid in enumerate(ids):
            number = numbers.get(mbid)
            if number is None:
                # The tag stands for a lone artist without the lists.
                alone = len(ids) == 1
                name = names[n] if n < len(names) else ""
                name = name or (_str(row[3]) if alone else "") or mbid
                sort = sorts[n] if n < len(sorts) else ""
                sort = sort or (_str(row[4]) if alone else "") or name
                number = numbers[mbid] = len(credits.mbids)
                credits.mbids.append(mbid)
                credits.names.append(name)
                credits.sorts.append(sort)
            if number not in found:
                found.append(number)
        return found

    by_album = {_int(row[0]): row[1:] for row in rows(library, _RELEASE_CREDITS)}
    for album_id in releases.ids:
        row = by_album.get(album_id)
        credits.release_artists.extend(credited(row) if row else [UNKNOWN])
        credits.release_starts.append(len(credits.release_artists))
    rank = {_int(row[0]): n for n, row in enumerate(rows(library, _RANKS))}
    credits.ranks.extend(rank.get(album_id, 0) for album_id in releases.ids)
    for row in rows(library, _SINGLETON_CREDITS):
        credits.singletons.append(_int(row[0]))
        credits.singleton_artists.extend(credited(row[1:]))
        credits.singleton_starts.append(len(credits.singleton_artists))
    return credits


class TrackText(NamedTuple):
    """What the views show of a track."""

    title: str
    artist: str
    album: str
    # A singleton's artist when it has no album artist.
    albumartist: str
    disc: int
    track: int
    length: float


_TEXT = f"title, artist, album, {ARTIST}, disc, track, length"


def _text(row: tuple[Any, ...], start: int) -> TrackText:
    return TrackText(
        _str(row[start]),
        _str(row[start + 1]),
        _str(row[start + 2]),
        _str(row[start + 3]),
        _int(row[start + 4]),
        _int(row[start + 5]),
        _float(row[start + 6]),
    )


class ReleaseText(NamedTuple):
    title: str
    albumartist: str
    year: int
    cover: Path | None
    # The year of the original release, 0 if unknown.
    original_year: int = 0
    # beets' `albumtypes` (MusicBrainz' primary and secondary types:
    # "album", "live", …), or its `albumtype`, and `albumdisambig`.
    albumtypes: tuple[str, ...] = ()
    disambig: str = ""


class MediumText(NamedTuple):
    """What the views show of a medium, from one of its tracks."""

    disc: int
    media: str
    disctitle: str


# SQLite's limit of variables in a statement is 999 in older builds.
CHUNK = 900


def chunks(ids: Sequence[int], size: int = CHUNK) -> Iterator[list[int]]:
    for start in range(0, len(ids), size):
        yield list(ids[start : start + size])


def _by_id(
    library: beets.library.Library, sql: str, ids: Sequence[int]
) -> Iterator[tuple[Any, ...]]:
    with library.music_dir_context(), library.transaction():
        yield from rows_by_id(library._connection(), sql, ids)


def rows_by_id(
    connection: sqlite3.Connection, sql: str, ids: Sequence[int]
) -> Iterator[tuple[Any, ...]]:
    for chunk in chunks(ids):
        cursor = connection.execute(sql.format(", ".join("?" * len(chunk))), chunk)
        cursor.row_factory = None
        yield from cursor


def track_text(
    library: beets.library.Library, ids: Iterable[int]
) -> dict[int, TrackText]:
    """The text of the tracks `ids` shows; ids not in the library are
    left out. Blocking, for the reader worker."""
    with library.music_dir_context(), library.transaction():
        return read_track_text(library._connection(), ids)


def release_text(
    library: beets.library.Library, ids: Iterable[int]
) -> dict[int, ReleaseText]:
    """The text and cover of the releases `ids`, as `track_text`."""
    with library.music_dir_context(), library.transaction():
        return read_release_text(library._connection(), ids)


def read_track_text(
    connection: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, TrackText]:
    """`track_text` through a connection of the caller's."""
    sql = f"SELECT id, {_TEXT} FROM items WHERE id IN ({{}})"
    return {
        _int(row[0]): _text(row, 1) for row in rows_by_id(connection, sql, list(ids))
    }


def release_types(albumtypes: Any, albumtype: Any) -> tuple[str, ...]:
    """A release's types, of its columns: `albumtypes`, or the one type
    releases have that were imported before beets had those."""
    field = beets.library.Album._fields["albumtypes"]
    types = field.from_sql(albumtypes) if albumtypes else [albumtype]
    return tuple(_str(t) for t in types if t)


def read_release_text(
    connection: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, ReleaseText]:
    """`release_text` through a connection of the caller's, within
    beets' music directory context (`beets.context.music_dir`)."""
    sql = (
        "SELECT id, album, albumartist, year, artpath,"
        " original_year, albumtypes, albumtype, albumdisambig"
        " FROM albums WHERE id IN ({})"
    )
    artpath = beets.library.Album._fields["artpath"]
    found = {}
    # Paths are stored relative to the music directory.
    for row in rows_by_id(connection, sql, list(ids)):
        cover = artpath.from_sql(row[4])
        found[_int(row[0])] = ReleaseText(
            _str(row[1]),
            _str(row[2]),
            _int(row[3]),
            Path(os.fsdecode(cover)) if cover else None,
            _int(row[5]),
            release_types(row[6], row[7]),
            _str(row[8]),
        )
    return found


def medium_text(
    library: beets.library.Library, ids: Iterable[int]
) -> dict[int, MediumText]:
    """The disc, media and disc title of the tracks `ids` (one track of
    each medium), as `track_text`."""
    with library.music_dir_context(), library.transaction():
        return read_medium_text(library._connection(), ids)


def read_medium_text(
    connection: sqlite3.Connection, ids: Iterable[int]
) -> dict[int, MediumText]:
    """`medium_text` through a connection of the caller's."""
    sql = "SELECT id, disc, media, disctitle FROM items WHERE id IN ({})"
    return {
        _int(row[0]): MediumText(_int(row[1]), _str(row[2]), _str(row[3]))
        for row in rows_by_id(connection, sql, list(ids))
    }


class Playable(NamedTuple):
    """What playing a track needs from beets."""

    id: int
    album_id: int
    path: Path
    length: float
    replaygain: ReplayGain
    text: TrackText


_PLAYABLE = f"""
    SELECT id, album_id, path, length,
           rg_track_gain, rg_track_peak, rg_album_gain, rg_album_peak,
           {_TEXT}
    FROM items
    WHERE id IN ({{}})
"""


def load_playables(
    library: beets.library.Library, ids: Sequence[int]
) -> list[Playable]:
    """The tracks `ids`, in that order; ids that aren't in the library
    are left out. Blocking, for the reader worker."""
    path_field = beets.library.Item._fields["path"]
    found: dict[int, Playable] = {}
    for row in _by_id(library, _PLAYABLE, ids):
        path = path_field.from_sql(row[2])
        found[_int(row[0])] = Playable(
            _int(row[0]),
            _int(row[1]),
            Path(os.fsdecode(path)),
            _float(row[3]),
            ReplayGain.from_fields(
                {
                    "rg_track_gain": row[4],
                    "rg_track_peak": row[5],
                    "rg_album_gain": row[6],
                    "rg_album_peak": row[7],
                }
            ),
            _text(row, 8),
        )
    return [found[i] for i in ids if i in found]


class PlaylistItem(NamedTuple):
    """What the live playlist keeps of a track: its release and place on
    it (for the ReplayGain mode and shuffling by release) and its path
    (to save the playlist)."""

    id: int
    album_id: int
    disc: int
    track: int
    path: bytes


_PLAYLIST_ITEM = "SELECT id, album_id, disc, track, path FROM items"


def _playlist_item(row: tuple[Any, ...], path: bytes) -> PlaylistItem:
    return PlaylistItem(
        _int(row[0]), _int(row[1]), _short(row[2]), _short(row[3]), path
    )


def load_playlist_items(
    library: beets.library.Library, ids: Sequence[int]
) -> list[PlaylistItem]:
    """The tracks `ids`, in that order; ids that aren't in the library
    are left out. Blocking, for the reader worker."""
    path_field = beets.library.Item._fields["path"]
    found = {
        _int(row[0]): _playlist_item(row, path_field.from_sql(row[4]))
        for row in _by_id(library, f"{_PLAYLIST_ITEM} WHERE id IN ({{}})", ids)
    }
    return [found[i] for i in ids if i in found]


def playlist_items_by_path(
    library: beets.library.Library, paths: Sequence[bytes]
) -> dict[bytes, PlaylistItem]:
    """The tracks of the files `paths` (absolute), by path; files that
    aren't in the library are left out. Blocking, for the reader worker."""
    path_field = beets.library.Item._fields["path"]
    found: dict[bytes, PlaylistItem] = {}
    sql = f"{_PLAYLIST_ITEM} WHERE path IN ({{}})"
    with library.music_dir_context(), library.transaction():
        stored = {path_field.to_sql(path): path for path in paths}
        keys = list(stored)
        for start in range(0, len(keys), CHUNK):
            chunk = keys[start : start + CHUNK]
            for row in rows(library, sql.format(", ".join("?" * len(chunk))), chunk):
                value = row[4]
                path = stored.get(value) if isinstance(value, bytes) else None
                if path is None:
                    path = path_field.from_sql(value)
                found[path] = _playlist_item(row, path)
    return found


# beets' columns can hold NULL, or values of another type than declared.
def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _short(value: Any) -> int:
    return max(-32768, min(32767, _int(value)))


def _float(value: Any) -> float:
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    # An infinite length can't be shown.
    return number if math.isfinite(number) else 0.0


def _str(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return "" if value is None else str(value)
