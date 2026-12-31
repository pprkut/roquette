# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What's read of a track for a listen."""

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from roquette.library.config import read_config
from roquette.library.listens import ListenedTrack, read_listened_track
from roquette.library.service import LibraryService
from roquette.threads import Inbox
from tests.conftest import ARTIST_IDS, Library

A, B = "0" * 8 + "-1111-1111-1111-" + "0" * 12, "0" * 8 + "-2222-2222-2222-" + "0" * 12
SEPARATOR = "\\␀"


def read(library: Library, name: str, **fields: Any) -> ListenedTrack:
    """The track `name` with its columns set to `fields`."""
    connection = sqlite3.connect(library.path)
    for column, value in fields.items():
        connection.execute(
            f"UPDATE items SET {column} = ? WHERE id = ?", (value, library.items[name])
        )
    try:
        track = read_listened_track(connection, library.items[name])
    finally:
        connection.close()
    assert track is not None
    return track


def test_from_the_library(library: Library, beets_dir: Path) -> None:
    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            track = await service.listened_track(library.items["Avril 14th"])
            assert track is not None
            assert track[:4] == ("Avril 14th", "Aphex Twin", "Drukqs", "")
            assert track.length > 100
            assert track.artists == (ARTIST_IDS["Aphex Twin"],)
            assert await service.listened_track(9999) is None
        finally:
            service.close()
            inbox.close()

    asyncio.run(main())


def test_everything(library: Library) -> None:
    track = read(
        library,
        "Hey You",
        isrc="gb-n9y-11-00095",
        mb_trackid=A.upper(),
        mb_releasetrackid=B,
        mb_albumid=A,
        mb_releasegroupid=B,
        mb_workid=A,
        mb_artistids=f"{A}{SEPARATOR}{B}",
    )
    assert track[:5] == ("Hey You", "Pink Floyd", "The Wall", "Pink Floyd", 1)
    assert track.isrc == "GBN9Y1100095"
    assert track[7:] == (A, B, A, B, A, (A, B))


@pytest.mark.parametrize(
    ("ids", "alone", "artists"),
    [
        # From before beets had the lists.
        ("", A, (A,)),
        (None, A, (A,)),
        ("12345", "12345", ()),
        # One of them isn't MusicBrainz': the other isn't the artist.
        (f"{A}{SEPARATOR}12345", A, ()),
    ],
)
def test_artists(
    library: Library, ids: str | None, alone: str, artists: tuple[str, ...]
) -> None:
    track = read(library, "Xtal", mb_artistids=ids, mb_artistid=alone)
    assert track.artists == artists


def test_what_isnt_valid_is_left_out(library: Library) -> None:
    """Ids of other sources than MusicBrainz are in the same fields, and
    ListenBrainz refuses them."""
    track = read(
        library,
        "Xtal",
        mb_trackid="3n3Ppam7vgaVa1iaRUc9Lp",
        mb_albumid="1234567",
        isrc="GBN9Y1100095;GBN9Y1100096",
        length=None,
        track="x",
        album=None,
    )
    assert track == ListenedTrack("Xtal", "Aphex Twin")
