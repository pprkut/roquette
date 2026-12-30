# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Browse's pages on the test library, through the library service."""

from collections.abc import Awaitable, Callable
from typing import Any, cast

import beets.library
import pytest

from roquette.library.index import ReleaseText
from roquette.library.releases import ALBUM, ReleaseDetails, section
from roquette.modules.browse import (
    Browse,
    Found,
    Kind,
    Link,
    Page,
    Place,
    Sort,
    release_header,
    singletons_header,
)
from roquette.modules.host import Context
from tests.conftest import ARTIST_IDS, Library
from tests.test_library_releases import change
from tests.test_tree import Setup, until
from tests.test_tree import run as run_with_library

FLOYD = ARTIST_IDS["Pink Floyd"]
APHEX = ARTIST_IDS["Aphex Twin"]
BEATLES = ARTIST_IDS["The Beatles"]
VARIOUS = ARTIST_IDS["Various Artists"]


async def make(setup: Setup, *, now: bool = True, scale: int = 1) -> Browse:
    service, collection = setup.service, setup.collection
    browse = Browse(
        service.release_text,
        setup.loaded.append,
        service.release_text_now if now else None,
        cell_height=100.0,
        title_height=30.0,
        scale=scale,
    )
    browse.set_library(collection, await service.catalogue(collection.groups.album_ids))
    return browse


SINGLE = section(["single"])


def run(main: Callable[[Setup, Browse], Awaitable[None]]) -> None:
    async def with_browse(setup: Setup) -> None:
        browse = await make(setup)
        await main(setup, browse)
        browse.close()

    run_with_library(with_browse)


def cells(browse: Browse) -> list[str]:
    return [browse.cell(cell).title for cell in range(browse.grid.cells)]


def shelves(browse: Browse) -> dict[str, list[str]]:
    titles = cells(browse)
    starts = browse.grid.starts
    return {
        shelf.title: titles[starts[n] : starts[n + 1]]
        for n, shelf in enumerate(browse.shelves)
    }


def find(browse: Browse, title: str) -> int:
    return cells(browse).index(title)


def test_all_artists(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        assert browse.page == Page(Kind.ARTISTS)
        assert not browse.can_go_back
        # In the tree's order.
        assert shelves(browse) == {
            "": [
                "Various Artists",
                "Aphex Twin",
                "The Beatles",
                "Pink Floyd",
                "Unknown",
            ]
        }
        assert browse.summary() == "5 artists"
        details = [browse.cell(c).detail for c in range(5)]
        assert details == [
            "1 release",
            "1 release · 1 singleton",
            "1 release",
            "4 releases · 1 singleton",
            "1 singleton",
        ]
        assert browse.sorts == (Sort.NAME, Sort.ADDED)

    run(main)


def test_an_artists_cover(library: Library) -> None:
    """Of the newest album with one, else of the newest release."""
    change(library, ("Ambient Floyd", "album"), artpath=None)
    change(library, ("The Wall", "album"), albumtypes=["album", "live"])

    async def main(setup: Setup, browse: Browse) -> None:
        cell = browse.cell(find(browse, "Pink Floyd"))
        assert cell.release == library.albums["Wish You Were Here", "album"]
        assert cell.cover is not None
        # Its only release's has none, though it has a singleton.
        cell = browse.cell(find(browse, "Aphex Twin"))
        assert (cell.release, cell.cover, cell.read) == (0, None, True)
        # No album: the compilation's.
        cell = browse.cell(find(browse, "Various Artists"))
        assert cell.release == library.albums["Hits", "compilation"]

    run(main)


def test_all_releases_and_one_type(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        browse.show_top(Kind.RELEASES)
        # By artist, each release once, an artist's newest first.
        everything = {
            "": [
                "Hits",
                "Ambient Floyd",
                "Abbey Road",
                "The Wall",
                "Wish You Were Here",
                "Wish You Were Here",
            ]
        }
        assert shelves(browse) == everything
        assert browse.summary() == "6 releases"
        cell = browse.cell(1)
        assert cell.detail == "Pink Floyd & Aphex Twin · 1994"
        assert [(link.before, link.name) for link in cell.links] == [
            ("", "Pink Floyd"),
            ("Pink Floyd & ", "Aphex Twin"),
        ]
        assert browse.artist_page(1, 0) == Page(Kind.ARTIST, FLOYD)
        assert browse.artist_page(1, 1) == Page(Kind.ARTIST, cell.links[1].artist)
        assert browse.open(Page(Kind.ARTIST, cell.links[1].artist))
        assert browse.name() == "Aphex Twin"
        assert browse.back()
        for nothing in [(1, 2), (1, -1), (-1, 0), (99, 0)]:
            assert browse.artist_page(*nothing) is None
        # Credited under a name that isn't the artist's.
        album_id = library.albums["The Wall", "album"]
        links = browse._links("The Floyd · 1979", "The Floyd", album_id)
        assert links == (Link("", "The Floyd", FLOYD),)
        assert browse._links("1979", "", album_id) == ()
        assert browse.types() == [
            None,
            ALBUM,
            SINGLE,
            section(["compilation"]),
        ]
        browse.show_only(SINGLE)
        assert shelves(browse) == {"": ["Wish You Were Here"]}
        browse.show_only(None)
        assert shelves(browse) == everything

    run(main)


def test_the_orders(library: Library) -> None:
    for days, key in enumerate(
        [
            ("The Wall", "album"),
            ("Hits", "compilation"),
            ("Abbey Road", "album"),
            ("Wish You Were Here", "album"),
            ("Wish You Were Here", "single"),
            ("Ambient Floyd", "album"),
        ]
    ):
        change(library, key, added=1e9 - days * 86400)

    async def main(setup: Setup, browse: Browse) -> None:
        browse.set_sort(Sort.ADDED)
        assert cells(browse) == [
            "Pink Floyd",
            "Various Artists",
            "The Beatles",
            "Aphex Twin",
            # With a singleton only.
            "Unknown",
        ]
        browse.show_top(Kind.RELEASES)
        # The top pages have their own.
        assert browse.sort is Sort.ARTIST
        browse.set_sort(Sort.NAME)
        assert browse.sort is Sort.ARTIST
        wish = ["Wish You Were Here"] * 2
        browse.set_sort(Sort.TITLE)
        assert cells(browse) == [
            "Abbey Road",
            "Ambient Floyd",
            "Hits",
            "The Wall",
            *wish,
        ]
        browse.set_sort(Sort.NEWEST)
        assert cells(browse) == [
            "Hits",
            "Ambient Floyd",
            "The Wall",
            *wish,
            "Abbey Road",
        ]
        browse.set_sort(Sort.OLDEST)
        assert cells(browse) == [
            "Abbey Road",
            *wish,
            "The Wall",
            "Ambient Floyd",
            "Hits",
        ]
        browse.set_sort(Sort.ADDED)
        assert cells(browse) == [
            "The Wall",
            "Hits",
            "Abbey Road",
            *wish,
            "Ambient Floyd",
        ]

    run(main)


def test_an_artists_page(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        page = browse.page_of(find(browse, "Pink Floyd"))
        assert page == Page(Kind.ARTIST, FLOYD)
        assert browse.open(page)
        assert browse.name() == "Pink Floyd"
        assert browse.summary() == "4 releases · 1 singleton"
        assert shelves(browse) == {
            "Album": ["Ambient Floyd", "The Wall", "Wish You Were Here"],
            "Single": ["Wish You Were Here"],
            "Singletons": ["Singletons"],
        }
        # Its artist where it isn't only this one.
        assert browse.cell(0).detail == "1994 · Pink Floyd & Aphex Twin"
        # The other one is a link.
        assert [(link.before, link.name) for link in browse.cell(0).links] == [
            ("1994 · Pink Floyd & ", "Aphex Twin")
        ]
        assert browse.cell(1).detail == "1979"
        assert browse.cell(1).links == ()
        singletons = browse.cell(4)
        assert (singletons.detail, singletons.release) == ("1 track", 0)
        assert browse.page_of(4) == Page(Kind.TRACKS, FLOYD)
        assert browse.sort is Sort.NEWEST
        browse.set_sort(Sort.OLDEST)
        assert cells(browse)[:3] == ["Wish You Were Here", "The Wall", "Ambient Floyd"]
        # The artist without ids has a page too.
        browse.back()
        assert browse.open(Page(Kind.ARTIST))
        assert (browse.name(), cells(browse)) == ("Unknown", ["Singletons"])
        # There's no page of what isn't there.
        assert not browse.open(Page(Kind.ARTIST, "nobody"))
        assert not browse.open(Page(Kind.TRACKS, BEATLES))
        assert not browse.open(Page(Kind.TRACKS, FLOYD, 9999))
        assert not browse.open(browse.page)

    run(main)


def test_going_back(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        assert not browse.back()
        browse.select(find(browse, "Pink Floyd"))
        browse.y = 120.0
        browse.open(Page(Kind.ARTIST, FLOYD))
        assert (browse.current, browse.y) == (-1, 0.0)
        assert browse.can_go_back
        browse.select(1)
        browse.y = 40.0
        wall = browse.page_of(1)
        assert wall == Page(Kind.TRACKS, FLOYD, library.albums["The Wall", "album"])
        browse.open(wall)
        assert (browse.grid.cells, browse.sorts) == (0, ())
        # Its artist's page is the one it came from: back.
        assert browse.open(Page(Kind.ARTIST, FLOYD))
        assert (browse.current, browse.y) == (1, 40.0)
        assert browse.back()
        assert (browse.cell(browse.current).title, browse.y) == ("Pink Floyd", 120.0)
        assert not browse.can_go_back
        # The other top page, and back to this one as it was left.
        browse.show_top(Kind.RELEASES)
        assert (browse.current, browse.y) == (-1, 0.0)
        browse.open(Page(Kind.TRACKS, APHEX))
        assert browse.top == Page(Kind.RELEASES)
        browse.show_top(Kind.ARTISTS)
        assert (browse.cell(browse.current).title, browse.y) == ("Pink Floyd", 120.0)
        # Again: from the start.
        browse.show_top(Kind.ARTISTS)
        assert browse.y == 0.0

    run(main)


def test_the_pages_open_on_each_top_page(library: Library) -> None:
    wall = library.albums["The Wall", "album"]

    async def main(setup: Setup, browse: Browse) -> None:
        browse.y = 120.0
        browse.open(Page(Kind.ARTIST, FLOYD))
        browse.select(1)
        browse.y = 40.0
        browse.show_top(Kind.RELEASES)
        assert (browse.page, browse.can_go_back) == (Page(Kind.RELEASES), False)
        browse.open(Page(Kind.TRACKS, FLOYD, wall))
        # Each as it was left.
        browse.show_top(Kind.ARTISTS)
        assert (browse.page, browse.top) == (
            Page(Kind.ARTIST, FLOYD),
            Page(Kind.ARTISTS),
        )
        assert (browse.current, browse.y) == (1, 40.0)
        browse.show_top(Kind.RELEASES)
        assert browse.page == Page(Kind.TRACKS, FLOYD, wall)
        # A release that's gone is closed there too.
        browse.show_top(Kind.ARTISTS)
        remove(library, ("The Wall", "album"))
        collection = await setup.service.collection()
        catalogue = await setup.service.catalogue(collection.groups.album_ids)
        browse.set_library(collection, catalogue)
        assert browse.page == Page(Kind.ARTIST, FLOYD)
        browse.show_top(Kind.RELEASES)
        assert browse.page == Page(Kind.RELEASES)
        # The tab of the one shown: all artists, then from the start.
        browse.show_top(Kind.ARTISTS)
        browse.show_top(Kind.ARTISTS)
        assert (browse.page, browse.y) == (Page(Kind.ARTISTS), 120.0)
        assert not browse.can_go_back
        browse.show_top(Kind.ARTISTS)
        assert browse.y == 0.0

    run(main)


def test_a_release_of_two_artists(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        ambient = library.albums["Ambient Floyd", "album"]
        assert browse.credited(ambient) == {FLOYD: "Pink Floyd", APHEX: "Aphex Twin"}
        assert browse.credited(9999) == {}
        # Under the artist it's opened from, or the first one credited.
        browse.open(Page(Kind.ARTIST, APHEX))
        assert browse.page_of(0) == Page(Kind.TRACKS, APHEX, ambient)
        browse.show_top(Kind.RELEASES)
        cell = find(browse, "Ambient Floyd")
        assert browse.page_of(cell) == Page(Kind.TRACKS, FLOYD, ambient)
        assert browse.context(browse.page_of(cell)) == Context(
            release=ambient, artist="Pink Floyd"
        )

    run(main)


def test_the_filter(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        found = Found(
            {
                library.albums["Abbey Road", "album"],
                library.albums["Hits", "compilation"],
            },
            {library.items["Xtal"]},
        )
        browse.select(find(browse, "The Beatles"))
        browse.filter(found)
        assert cells(browse) == ["Various Artists", "The Beatles", "Unknown"]
        assert browse.current == 1
        browse.show_top(Kind.RELEASES)
        assert cells(browse) == ["Hits", "Abbey Road"]
        # Not an artist's page.
        browse.open(Page(Kind.ARTIST, FLOYD))
        assert browse.grid.cells == 5
        browse.back()
        browse.filter(Found(set(), set()))
        assert browse.summary() == "Nothing found"
        assert browse.grid.cells == 0
        browse.filter(None)
        assert browse.grid.cells == 6

    run(main)


def test_what_cells_add(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        tracks = setup.collection.album_tracks
        ids, pinned = browse.tracks_of(browse.page_of(find(browse, "The Beatles")))
        assert (ids, pinned) == (tracks(library.albums["Abbey Road", "album"]), True)
        # Singletons aren't pinned to their versions.
        ids, pinned = browse.tracks_of(browse.page_of(find(browse, "Aphex Twin")))
        assert ids == [
            library.items["Interstellar Drift"],
            library.items["Avril 14th"],
        ]
        assert pinned == (True, False)
        unknown = find(browse, "Unknown")
        assert browse.tracks_of(browse.page_of(unknown)) == (
            [library.items["Xtal"]],
            False,
        )
        assert browse.context(browse.page_of(unknown)) == Context(artist=None)
        browse.open(Page(Kind.ARTIST, FLOYD))
        wall = library.albums["The Wall", "album"]
        assert browse.tracks_of(browse.page_of(1)) == (tracks(wall), True)
        assert browse.context(browse.page_of(1)) == Context(
            release=wall, artist="Pink Floyd"
        )
        assert browse.tracks_of(browse.page_of(4)) == (
            [library.items["Echoes (live)"]],
            False,
        )
        assert browse.context(browse.page_of(4)) == Context(artist="Pink Floyd")
        for nothing in (-1, 5):
            assert browse.page_of(nothing) is None
        for page in (None, Page(Kind.ARTISTS), Page(Kind.RELEASES)):
            assert browse.tracks_of(page) == ([], False)
            assert browse.context(page) is None

    run(main)


def test_the_rows_of_the_grid(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        browse.set_columns(2)
        browse.open(Page(Kind.ARTIST, FLOYD))
        rows = [browse.row(row) for row in range(len(browse.grid))]
        assert [(row.y, row.title, row.total, row.first) for row in rows] == [
            (0, "Album", 3, 0),
            (30, "", 0, 0),
            (130, "", 0, 2),
            (230, "Single", 1, 0),
            (260, "", 0, 3),
            (360, "Singletons", 1, 0),
            (390, "", 0, 4),
        ]
        assert [cell.title for cell in rows[1].cells] == ["Ambient Floyd", "The Wall"]
        browse.select(0)
        browse.navigate("down", 300.0)
        assert browse.current == 2
        assert browse.plain_text(2) == "Pink Floyd – Wish You Were Here"
        assert browse.plain_text(4) == "Pink Floyd – Singletons"
        assert browse.plain_text(5) == ""
        browse.set_columns(5)
        assert (len(browse.grid), browse.current) == (6, 2)
        browse.back()
        assert browse.plain_text(find(browse, "Unknown")) == "Unknown"

    run(main)


def test_the_columns_change(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        browse.set_columns(3)
        browse.open(Page(Kind.ARTIST, FLOYD))
        # The top stays the top.
        browse.set_columns(2)
        assert browse.y == 0
        # Scrolled to the third cell's row, by 5 px of it: it stays.
        browse.y = 135.0
        browse.set_columns(1)
        assert browse.y == 235.0
        browse.set_columns(2)
        assert browse.y == 135.0
        # To the title "Single".
        browse.y = 230.0
        browse.set_columns(1)
        assert browse.grid.title(browse.grid.rows_between(browse.y, 999).start) == 1
        browse.set_columns(1)
        browse.set_columns(3)
        assert browse.y == 130.0

    run(main)


def test_text_from_the_reader(library: Library) -> None:
    """Cells without their text yet are shown again once it's there."""

    async def main(setup: Setup) -> None:
        browse = await make(setup, now=False)
        browse.show_top(Kind.RELEASES)
        cell = browse.cell(0)
        assert (cell.title, cell.cover, cell.read) == ("", None, False)
        browse.cell(2)
        await until(lambda: bool(setup.loaded))
        assert setup.loaded == [[0, 2]]
        assert browse.cell(0).title == "Hits"
        # A cover that's loaded is waited for, too.
        browse.wait_for_cover([0, 5], 7)
        browse.cover_loaded(7)
        browse.cover_loaded(7)
        assert setup.loaded == [[0, 2], [0, 5]]
        # The text's let go of, and read again.
        browse.drop_text()
        assert not browse.cell(0).read
        browse.close()

    run_with_library(main)


def test_the_library_changes(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        browse.show_top(Kind.RELEASES)
        browse.select(find(browse, "The Wall"))
        ambient = library.albums["Ambient Floyd", "album"]
        browse.open(Page(Kind.ARTIST, APHEX))
        browse.open(Page(Kind.TRACKS, APHEX, ambient))
        change(library, ("Abbey Road", "album"), album="Yesterday")
        remove(library, ("Ambient Floyd", "album"))
        collection = await setup.service.collection()
        catalogue = await setup.service.catalogue(collection.groups.album_ids)
        browse.set_library(collection, catalogue)
        # The release is gone; its artist has a singleton.
        assert browse.page == Page(Kind.ARTIST, APHEX)
        assert cells(browse) == ["Singletons"]
        browse.back()
        assert browse.cell(browse.current).title == "The Wall"
        await until(lambda: "Yesterday" in cells(browse))

    run(main)


def remove(library: Library, key: tuple[str, str]) -> None:
    lib = beets.library.Library(str(library.path), str(library.music))
    album = lib.get_album(library.albums[key])
    assert album is not None
    album.remove(delete=False)
    lib._close()


def test_a_larger_library(library: Library) -> None:
    async def main(setup: Setup) -> None:
        browse = await make(setup, scale=3)
        assert browse.grid.cells == 15
        assert browse.cell(5).title == browse.cell(0).title
        browse.show_top(Kind.RELEASES)
        assert browse.grid.cells == 18
        browse.select(5)
        browse.open(browse.page_of(5) or browse.page)
        browse.back()
        assert browse.cell(browse.current).title == "Wish You Were Here"
        browse.close()

    run_with_library(main)


def test_without_a_library() -> None:
    async def load(ids: list[int]) -> dict[int, ReleaseText]:
        return {}

    browse = Browse(load, lambda cells: None)
    browse.show_top(Kind.RELEASES)
    assert (browse.grid.cells, browse.summary()) == (0, "")
    assert not browse.open(Page(Kind.ARTIST, FLOYD))
    browse.navigate("down", 100.0)
    assert browse.current == -1


DETAILS = ReleaseDetails(
    title="The Wall",
    albumartist="Pink Floyd",
    disambig="remaster",
    types=("album", "live"),
    date=(1994, 0, 0),
    original_date=(1979, 11, 30),
    label="Harvest",
    catalognum="SHDW 411",
    country="GB",
    barcode="077774603621",
    genres=("Rock", "Art Rock"),
    added=1_600_000_000.0,
    cover=None,
    tracks=26,
    length=4863.0,
    media=("CD",),
)


def test_a_releases_header() -> None:
    header = release_header(DETAILS, {FLOYD: "Pink Floyd"})
    assert header.title == "The Wall"
    assert header.artists == ((FLOYD, "Pink Floyd"),)
    assert header.lines == (
        "1994 (first released 1979-11-30) · Album + Live · remaster",
        "26 tracks · 1:21:03 · CD",
        "Harvest SHDW 411 · GB · 077774603621",
        "Rock, Art Rock",
        "Added 2020-09-13",
    )


@pytest.mark.parametrize(
    ("date", "original", "line"),
    [
        ((1979, 11, 30), (1979, 11, 30), "1979-11-30"),
        # The same, as far as it's known.
        ((1979, 11, 30), (1979, 0, 0), "1979-11-30"),
        ((1979, 11, 0), (1979, 0, 0), "1979-11"),
        ((1994, 5, 0), (0, 0, 0), "1994-05"),
        ((0, 0, 0), (1979, 0, 0), "1979"),
        ((0, 0, 0), (0, 0, 0), "EP"),
    ],
)
def test_a_releases_dates(
    date: tuple[int, int, int], original: tuple[int, int, int], line: str
) -> None:
    details = DETAILS._replace(
        date=date, original_date=original, types=("ep",), disambig=""
    )
    first = release_header(details, {}).lines[0]
    assert first == (line if line == "EP" else f"{line} · EP")


def test_a_header_with_little_known() -> None:
    details = ReleaseDetails(
        "Demo", "Friends", "", (), (0, 0, 0), (0, 0, 0), "", "", "", "", (), 0.0,
        None, 1, 61.0, (),
    )  # fmt: skip
    header = release_header(details, {"": "Unknown"})
    # The artist without ids, as the release has it.
    assert header.artists == (("", "Friends"),)
    assert header.lines == ("1 track · 1:01",)


def test_the_singletons_header(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        header = singletons_header(setup.collection, FLOYD)
        assert header.title == "Singletons"
        assert header.artists == ((FLOYD, "Pink Floyd"),)
        [line] = header.lines
        assert line.startswith("1 track · 1:")
        browse.open(Page(Kind.TRACKS, FLOYD))
        assert browse.name() == "Singletons"

    run(main)


def test_back_after_the_width_changed(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        browse.open(Page(Kind.ARTIST, FLOYD))
        for title in (False, True):
            browse.set_columns(1)
            # Halfway into the single's row, or into the title above it.
            single = browse.key(3)
            row = browse.grid.row_of(3) - (1 if title else 0)
            browse.y = browse.grid.tops[row] + 5
            browse.open(browse.page_of(3) or browse.page)
            browse.set_columns(2)
            browse.back()
            row = browse.grid.row_of(browse.cell_of(single)) - (1 if title else 0)
            assert browse.y == browse.grid.tops[row] + 5
        # As it was, with the same width.
        browse.open(browse.page_of(3) or browse.page)
        browse.back()
        assert browse.y == browse.grid.tops[row] + 5

    run(main)


def test_the_unknown_artist_is_a_link(library: Library) -> None:
    async def main(setup: Setup, browse: Browse) -> None:
        album_id = library.albums["The Wall", "album"]
        cast(Any, browse).credited = lambda album_id: {"": "Someone"}
        browse.show_top(Kind.RELEASES)
        assert browse._links("Someone · 1979", "Someone", album_id) == (
            Link("", "Someone", ""),
        )
        # Not on that artist's own page.
        browse._open.append(Place(Page(Kind.ARTIST, "")))
        assert browse._links("1979 · Someone", "Someone", album_id) == ()

    run(main)
