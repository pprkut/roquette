# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What a listen says of a track (`roquette.scrobble`): the names as its
tags have them, and the MusicBrainz ids."""

import re
import sqlite3
from typing import Any, NamedTuple

from beets.dbcore.types import MULTI_VALUE_DELIMITER

from roquette.library.index import _float, _int, _str

# beets keeps the ids of other sources (Discogs, Spotify, …) in the
# same fields. ListenBrainz refuses a listen with one of those.
_MBID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_ISRC = re.compile(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}")


class ListenedTrack(NamedTuple):
    """Empty for what beets doesn't know, 0 for numbers."""

    title: str
    artist: str
    album: str = ""
    albumartist: str = ""
    track: int = 0
    # In seconds.
    length: float = 0.0
    isrc: str = ""
    # MusicBrainz ids.
    recording: str = ""
    release_track: str = ""
    release: str = ""
    release_group: str = ""
    work: str = ""
    artists: tuple[str, ...] = ()


_LISTENED = """
    SELECT title, artist, album, albumartist, track, length, isrc, mb_trackid,
           mb_releasetrackid, mb_albumid, mb_releasegroupid,
           mb_workid, mb_artistids, mb_artistid
    FROM items
    WHERE id = ?
"""


def _mbid(value: Any) -> str:
    text = _str(value).strip().lower()
    return text if _MBID.fullmatch(text) else ""


def _isrc(value: Any) -> str:
    text = _str(value).strip().upper().replace("-", "")
    return text if _ISRC.fullmatch(text) else ""


def read_listened_track(
    connection: sqlite3.Connection, item_id: int
) -> ListenedTrack | None:
    """Of the track `item_id`, or None if it isn't in the library."""
    row = connection.execute(_LISTENED, (item_id,)).fetchone()
    if row is None:
        return None
    ids = [_mbid(i) for i in _str(row[12]).split(MULTI_VALUE_DELIMITER)]
    # Unless all of its artists have one, the ids would name some of them
    # as all.
    artists = tuple(ids) if all(ids) else ()
    if not artists and (alone := _mbid(row[13])) and len(ids) == 1:
        artists = (alone,)
    return ListenedTrack(
        title=_str(row[0]).strip(),
        artist=_str(row[1]).strip(),
        album=_str(row[2]).strip(),
        albumartist=_str(row[3]).strip(),
        track=max(0, _int(row[4])),
        length=max(0.0, _float(row[5])),
        isrc=_isrc(row[6]),
        recording=_mbid(row[7]),
        release_track=_mbid(row[8]),
        release=_mbid(row[9]),
        release_group=_mbid(row[10]),
        work=_mbid(row[11]),
        artists=artists,
    )
