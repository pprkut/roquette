# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What Browse reads of the releases: their sections, orders and details,
and the ones a query finds."""

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import beets.library
import pytest

from roquette.library.config import read_config
from roquette.library.database import ReadLibrary, open_reader
from roquette.library.query import QueryError, Stopped, query_releases
from roquette.library.releases import (
    ReleaseDetails,
    load_catalogue,
    section,
)
from roquette.library.service import LibraryService
from roquette.threads import Inbox
from tests.conftest import Library


@pytest.fixture
def reader(library: Library) -> ReadLibrary:
    return open_reader(read_config())


def change(library: Library, name: tuple[str, str], **values: Any) -> int:
    """Set fields of a release; returns its id."""
    writable = beets.library.Library(str(library.path), str(library.music))
    album = writable.get_album(library.albums[name])
    assert album is not None
    album.update(values)
    # Not the tracks'.
    album.store(inherit=False)
    writable._close()
    return library.albums[name]


@pytest.mark.parametrize(
    ("types", "title"),
    [
        (["album"], "Album"),
        (["EP"], "EP"),
        # In any order, as beets has them.
        (["live", "album"], "Album + Live"),
        (["single", "soundtrack"], "Single + Soundtrack"),
        (["live", "album", "compilation"], "Album + Compilation + Live"),
        (["dj-mix", "album"], "Album + DJ-mix"),
        (["album", "mixtape/street", "demo"], "Album + Mixtape/Street + Demo"),
        (["broadcast", "audio drama"], "Broadcast + Audio drama"),
        # From before beets had `albumtypes`.
        (["compilation"], "Compilation"),
        # Not MusicBrainz'.
        (["bootleg", "album", "live"], "Album + Live + Bootleg"),
        ([], "Unspecified Type"),
        ([" "], "Unspecified Type"),
    ],
)
def test_the_section_of_a_release(types: list[str], title: str) -> None:
    assert section(types).title == title


def test_the_order_of_the_sections() -> None:
    ordered = [
        ["album"],
        ["album", "compilation"],
        ["album", "live"],
        ["album", "demo"],
        ["album", "compilation", "soundtrack"],
        ["single"],
        ["single", "remix"],
        ["ep"],
        ["broadcast"],
        ["other"],
        ["compilation"],
    ]
    sections = [section(types) for types in ordered]
    assert sorted(reversed(sections)) == sections


def test_the_catalogue(library: Library) -> None:
    abbey = change(library, ("Abbey Road", "album"), added=300.0, artpath=None)
    wall = change(library, ("The Wall", "album"), added=100.0)
    # Accents and case don't count.
    hits = change(library, ("Hits", "compilation"), added=200.0, album="ábba hits")
    reader = open_reader(read_config())
    found = load_catalogue(reader, [wall, abbey, 9999, hits])
    assert [found.kinds[place].title for place in found.sections] == [
        "Album",
        "Album",
        "Unspecified Type",
        "Compilation",
    ]
    assert list(found.covers) == [1, 0, 0, 1]
    by_title = dict(zip([wall, abbey, 0, hits], found.by_title, strict=True))
    assert by_title[hits] < by_title[abbey] < by_title[wall]
    by_added = dict(zip([wall, abbey, 0, hits], found.by_added, strict=True))
    assert by_added[abbey] < by_added[hits] < by_added[wall]
    by_age = dict(zip([wall, abbey, 0, hits], found.by_age, strict=True))
    assert by_age[abbey] < by_age[wall] < by_age[hits]


def test_the_oldest_first(library: Library) -> None:
    keys = [
        change(library, ("The Wall", "album"), year=1979, month=11, day=30),
        change(library, ("Hits", "compilation"), year=1979, month=12, day=0),
        # Its release group's date, as it has none of its own.
        change(library, ("Abbey Road", "album"), year=0, original_year=1980),
        change(library, ("Ambient Floyd", "album"), year=0, original_year=0),
    ]
    found = load_catalogue(open_reader(read_config()), keys)
    assert sorted(range(4), key=found.by_age.__getitem__) == [0, 1, 2, 3]


def test_the_details_of_a_release(library: Library) -> None:
    wall = change(
        library,
        ("The Wall", "album"),
        albumdisambig="remaster",
        albumtypes=["album", "live"],
        month=11,
        day=30,
        original_year=1978,
        label="Harvest",
        catalognum="SHDW 411",
        country="GB",
        barcode="123",
        genres=["Rock", "Progressive Rock"],
        added=1000.0,
    )
    hits = library.albums[("Hits", "compilation")]

    async def read() -> tuple[dict[int, ReleaseDetails], ...]:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            now = service.release_details_now([wall, 9999])
            assert now is not None
            return now, await service.release_details([wall, hits, 9999])
        finally:
            service.close()
            inbox.close()

    now, found = asyncio.run(read())
    assert list(found) == [wall, hits]
    assert now == {wall: found[wall]}
    assert found[wall] == ReleaseDetails(
        title="The Wall",
        albumartist="Pink Floyd",
        disambig="remaster",
        types=("album", "live"),
        date=(1979, 11, 30),
        original_date=(1978, 0, 0),
        label="Harvest",
        catalognum="SHDW 411",
        country="GB",
        barcode="123",
        genres=("Rock", "Progressive Rock"),
        added=1000.0,
        cover=library.music / "The Wall" / "cover.jpg",
        tracks=4,
        length=104.0 + 105.0 + 106.0 + 107.0,
        media=(),
    )
    # A lossy track has no bit depth to speak of.


def test_details_beets_doesn_t_know(library: Library) -> None:
    """Columns that are NULL, or that hold something else."""
    album = library.albums[("Hits", "compilation")]
    with sqlite3.connect(library.path) as connection:
        connection.execute(
            "UPDATE albums SET genres = NULL, label = NULL, added = 'x', month = NULL,"
            " artpath = NULL, albumtypes = NULL, albumtype = NULL"
        )
        connection.execute("UPDATE items SET format = NULL, media = 'CD'")
    connection.close()
    reader = open_reader(read_config())
    from roquette.library.releases import read_release_details

    found = read_release_details(reader._connection(), [album])[album]
    assert (found.genres, found.label, found.added) == ((), "", 0.0)
    assert (found.types, found.cover, found.date) == ((), None, (2001, 0, 0))
    assert found.media == ("CD",)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "wall",
        "floyd year:1975",
        "albumtype:single , hits",
        "^floyd",
        # Of the tracks: a release is found once, however many match.
        "title::^The",
        "format:FLAC",
        # A flexible attribute, matched in Python.
        "mood:happy",
        "mood:happy floyd",
        "wall year-",
    ],
)
def test_finds_the_releases_beets_finds(library: Library, text: str) -> None:
    change(library, ("The Wall", "album"), mood="happy")
    change(library, ("Abbey Road", "album"), mood="happy")
    reader = open_reader(read_config())
    found = query_releases(reader, text)
    with reader.music_dir_context():
        assert list(found) == sorted({a.id for a in reader.albums(text) if a.id})


def test_releases_in_a_query_s_order(library: Library) -> None:
    change(library, ("The Wall", "album"), mood="b")
    change(library, ("Abbey Road", "album"), mood="a")
    reader = open_reader(read_config())
    names = {album_id: name for name, album_id in library.albums.items()}
    order = [library.albums[n] for n in reversed(library.albums)]

    def found(text: str) -> list[str]:
        ids = query_releases(reader, text, order=order)
        return [names[i][0] for i in ids]

    # Where the query has no sort, in the order given.
    assert found("") == [name for name, _ in reversed(library.albums)]
    # Its sort's order otherwise, and the one given for the same year.
    assert found("albumartist:pink floyd year-") == [
        "Ambient Floyd",
        "The Wall",
        "Wish You Were Here",
        "Wish You Were Here",
    ]
    first = query_releases(reader, "year:1975 year+", order=order)[0]
    assert first == library.albums[("Wish You Were Here", "single")]
    # Matched in Python, and sorted by a flexible attribute.
    assert found("mood::. mood+") == ["Abbey Road", "The Wall"]
    assert found("mood::. mood-") == ["The Wall", "Abbey Road"]
    # Two parts; a release not in the order given comes last.
    order.remove(library.albums[("The Wall", "album")])
    assert found("floyd albumartist+ year+") == [
        "Ambient Floyd",
        "Wish You Were Here",
        "Wish You Were Here",
        "The Wall",
    ]
    assert found("albumartist:pink floyd")[-1] == "The Wall"


def test_queries_for_releases_stop_and_fail(reader: ReadLibrary) -> None:
    with pytest.raises(QueryError):
        query_releases(reader, "year:abc")
    with pytest.raises(Stopped):
        query_releases(reader, "mood:happy", stop=lambda: True)
    assert query_releases(reader, "wall", stop=lambda: True)


def test_the_releases_of_a_path(library: Library, beets_dir: Path) -> None:
    """Relative to the music directory, as beets has them."""
    reader = open_reader(read_config())
    found = query_releases(reader, f"artpath:{library.music / 'Hits'}")
    assert list(found) == [library.albums[("Hits", "compilation")]]
