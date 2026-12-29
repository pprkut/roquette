# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The collection tree's rows on the test library, through the library
service."""

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any, cast

import pytest

from roquette.library.config import read_config
from roquette.library.index import ReleaseText
from roquette.library.service import Collection, LibraryService
from roquette.modules import tree as tree_module
from roquette.modules.host import Context
from roquette.modules.tree import (
    Kind,
    Tree,
    ViewRows,
    positions_of,
    release_detail,
)
from roquette.threads import Inbox
from tests.conftest import Library


class Setup:
    def __init__(self, service: LibraryService, collection: Collection) -> None:
        self.service = service
        self.collection = collection
        self.loaded: list[list[int]] = []

    def tree(self, copies: int = 1) -> Tree:
        return Tree(self.collection, self.service, self.loaded.append, copies)


def run(main: Callable[[Setup], Awaitable[None]]) -> None:
    async def with_library() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            await main(Setup(service, await service.collection()))
        finally:
            service.close()
            inbox.close()

    asyncio.run(with_library())


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.001)


def titles(tree: Tree) -> list[str]:
    """The rows, indented by their depth; a separator as "[letter]"."""
    return [title(tree, r) for r in range(len(tree))]


def title(tree: Tree, row: int) -> str:
    text = tree.row(row).title
    if tree.kind(row) is Kind.SEPARATOR:
        return f"[{text}]"
    return "  " * tree.depth(row) + text


def find(tree: Tree, title: str) -> int:
    return next(r for r in range(len(tree)) if tree.row(r).title == title)


def test_the_artists_releases_media_and_tracks(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        # Various Artists first, as in Amarok 1.4; then each artist after
        # the letter of its sort name.
        assert titles(tree) == [
            "Various Artists",
            "[A]",
            "Aphex Twin",
            "[B]",
            "The Beatles",
            "[P]",
            "Pink Floyd",
            # Without MusicBrainz ids, last, without a letter.
            "[]",
            "Unknown",
        ]
        artists = [r for r in range(len(tree)) if tree.kind(r) is Kind.ARTIST]
        assert artists == [0, 2, 4, 6, 8]
        assert all(tree.row(r).expandable for r in artists)
        # A separator has nothing within, nothing to add, no context.
        assert not tree.row(1).expandable
        assert tree.expand(1) == 0
        assert tree.expand_within(1) == []
        assert tree.tracks_of(1) == ([], False)
        assert tree.context(1) == Context()
        assert tree.row_of(tree.key(3)) == 3
        floyd = find(tree, "Pink Floyd")
        assert tree.toggle(floyd) == (floyd + 1, 5)
        assert tree.row(floyd).expanded
        # By year, the newest first, the release shared with Aphex Twin
        # too; the album and the single of the same name apart, the
        # singletons last.
        assert titles(tree)[floyd : floyd + 6] == [
            "Pink Floyd",
            "  Ambient Floyd",
            "  The Wall",
            "  Wish You Were Here",
            "  Wish You Were Here",
            "  Singletons",
        ]
        album, single = tree.row(floyd + 3), tree.row(floyd + 4)
        assert (album.number, album.detail) == ("1975", "")
        assert (single.number, single.detail) == ("1975", "single")
        assert tree.row(floyd + 5).detail == "1 track"
        # A release of two media shows them.
        wall = floyd + 2
        assert tree.expand(wall) == 2
        assert titles(tree)[wall + 1 : wall + 3] == ["    Disc 1", "    Disc 2"]
        assert tree.kind(wall + 1) is Kind.MEDIUM
        assert tree.expand(wall + 2) == 2
        assert titles(tree)[wall + 3 : wall + 5] == [
            "      Hey You",
            "      Is There Anybody Out There?",
        ]
        hey_you = tree.row(wall + 3)
        assert (hey_you.kind, hey_you.number, hey_you.expandable) == (
            Kind.TRACK,
            "1",
            False,
        )
        assert hey_you.length == "1:46"
        # One medium: its tracks right away.
        assert tree.expand(floyd + 1) == 1
        assert tree.depth(floyd + 2) == 2
        # Singletons have no number.
        singletons = find(tree, "Singletons")
        tree.expand(singletons)
        echoes = tree.row(singletons + 1)
        assert (echoes.title, echoes.number) == ("Echoes (live)", "")
        # A track's artist where it isn't the album artist's.
        various = find(tree, "Various Artists")
        tree.expand(various)
        tree.expand(various + 1)
        assert [tree.row(r).detail for r in (various + 2, various + 3)] == [
            "Pink Floyd",
            "Aphex Twin",
        ]
        # Expanding what's expanded, or a track without versions, does
        # nothing.
        assert tree.expand(various) == 0
        assert tree.expand(various + 3) == 0
        assert tree.collapse(various + 2) == 0
        tree.close()

    run(main)


def test_a_release_s_details(library: Library) -> None:
    def release(types: tuple[str, ...], disambig: str) -> ReleaseText:
        return ReleaseText("Pompeii", "Pink Floyd", 1972, None, 0, types, disambig)

    assert release_detail(release(("album", "live"), "")) == "live"
    assert release_detail(release(("Album",), "remaster")) == "remaster"
    assert release_detail(release(("ep", "live"), "2016")) == "ep, live · 2016"


def test_collapsing_keeps_what_s_expanded_within(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        wall = find(tree, "The Wall")
        tree.expand(wall)
        expanded = titles(tree)
        tree.current = wall + 2
        assert tree.toggle(floyd) == (floyd + 1, -7)
        # The selection within goes to the row collapsed.
        assert tree.current == floyd
        assert len(tree) == 9
        tree.expand(floyd)
        assert titles(tree) == expanded
        tree.collapse_all()
        assert len(tree) == 9
        assert tree.current == floyd
        # Only the rows after the one expanded change: its 5 groups, the
        # Wall's 2 media, 9 tracks.
        assert tree.expand_within(floyd) == [(floyd + 1, 0), (floyd + 1, 16)]
        assert len(tree) == 9 + 5 + 2 + 9
        assert tree.current == floyd
        # What's selected within stays selected.
        tree.current = find(tree, "Echoes (live)")
        selected = tree.key(tree.current)
        assert tree.expand_within(floyd) == [(floyd + 1, -16), (floyd + 1, 16)]
        assert tree.key(tree.current) == selected
        # Collapsing all, the artist it's in is selected.
        tree.collapse_all()
        assert tree.current == floyd
        tree.expand_all()
        # The shared release twice.
        assert len(tree) == 9 + 10 + 2 + len(library.items) + 1
        tree.collapse_all()
        tree.expand(floyd)
        assert tree.expand_within(floyd + 2) == [(floyd + 3, 0), (floyd + 3, 6)]
        assert len(tree) == 9 + 5 + 2 + 4
        assert tree.expand_within(floyd + 3) == [(floyd + 4, -2), (floyd + 4, 2)]
        # A track has nothing within.
        assert tree.expand_within(floyd + 4) == []
        assert len(tree) == 9 + 5 + 2 + 4
        tree.current = -1
        tree.collapse_all()
        assert tree.current == -1
        tree.close()

    run(main)


def test_the_tracks_of_a_row(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        items = library.items
        floyd = find(tree, "Pink Floyd")
        ids, pinned = tree.tracks_of(floyd)
        # The releases' tracks are pinned, the singletons' aren't.
        assert pinned == (True,) * 8 + (False,)
        assert ids == [
            items["Interstellar Drift"],
            items["In the Flesh?"],
            items["The Thin Ice"],
            items["Hey You"],
            items["Is There Anybody Out There?"],
            items["Have a Cigar"],
            items["Wish You Were Here (album)"],
            items["Wish You Were Here (single)"],
            items["Echoes (live)"],
        ]
        tree.expand(floyd)
        single = items["Wish You Were Here (single)"]
        assert tree.tracks_of(floyd + 4) == ([single], True)
        assert tree.tracks_of(floyd + 5) == ([items["Echoes (live)"]], False)
        tree.expand(floyd + 2)
        assert tree.tracks_of(floyd + 4) == (
            [items["Hey You"], items["Is There Anybody Out There?"]],
            True,
        )
        tree.expand(floyd + 4)
        assert tree.tracks_of(floyd + 5) == ([items["Hey You"]], False)
        # An artist with only releases, or only singletons: one flag.
        beatles = find(tree, "The Beatles")
        assert tree.tracks_of(beatles)[1] is True
        unknown = find(tree, "Unknown")
        assert tree.tracks_of(unknown) == ([items["Xtal"]], False)
        aphex = find(tree, "Aphex Twin")
        assert tree.tracks_of(aphex) == (
            [items["Interstellar Drift"], items["Avril 14th"]],
            (True, False),
        )
        tree.close()

    run(main)


def test_the_context_of_a_row(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        tree.expand_all()
        wall = library.albums[("The Wall", "album")]
        contexts = {
            tree.row(r).title: tree.context(r)
            for r in range(len(tree))
            if tree.row(r).title in ("Pink Floyd", "The Wall", "Disc 2", "Hey You")
        }
        assert contexts == {
            "Pink Floyd": Context(artist="Pink Floyd"),
            "The Wall": Context(release=wall, artist="Pink Floyd"),
            "Disc 2": Context(release=wall, artist="Pink Floyd"),
            "Hey You": Context(
                track=library.items["Hey You"], release=wall, artist="Pink Floyd"
            ),
        }
        singletons = find(tree, "Singletons")
        assert tree.context(singletons) == Context(artist="Aphex Twin")
        assert tree.context(singletons + 1) == Context(
            track=library.items["Avril 14th"], artist="Aphex Twin"
        )
        # A release shared is the artist's it's under.
        ambient = library.albums[("Ambient Floyd", "album")]
        shared = [r for r in range(len(tree)) if tree.row(r).title == "Ambient Floyd"]
        assert [tree.context(r) for r in shared] == [
            Context(release=ambient, artist="Aphex Twin"),
            Context(release=ambient, artist="Pink Floyd"),
        ]
        # The unknown artist is none.
        unknown = find(tree, "Unknown")
        assert tree.context(unknown) == Context()
        assert tree.context(unknown + 2) == Context(track=library.items["Xtal"])
        tree.close()

    run(main)


def test_navigating(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        # Nothing selected: the first row, Various Artists.
        assert tree.navigate("down", 10) == (0, None)
        # Separators are passed over, in the direction of the move.
        assert tree.navigate("down", 10) == (2, None)
        assert tree.navigate("end", 10) == (8, None)
        assert tree.navigate("up", 10) == (6, None)
        # Right expands, then goes in; left goes out, then collapses.
        assert tree.navigate("right", 10) == (6, (7, 5))
        assert tree.navigate("right", 10) == (7, None)
        assert tree.navigate("right", 10) == (7, (8, 1))
        assert tree.navigate("right", 10) == (8, None)
        assert tree.navigate("right", 10) == (8, None)
        assert tree.navigate("left", 10) == (7, None)
        assert tree.navigate("left", 10) == (7, (8, -1))
        assert tree.navigate("left", 10) == (6, None)
        assert tree.navigate("left", 10) == (6, (7, -5))
        assert tree.navigate("left", 10) == (6, None)
        assert tree.navigate("page-down", 10) == (8, None)
        assert tree.navigate("page-up", 10) == (0, None)
        # Up to a separator: the artist before it.
        tree.current = 2
        assert tree.navigate("up", 10) == (0, None)
        tree.current = 2
        assert tree.navigate("home", 10) == (0, None)
        assert tree.parent(0) == -1
        tree.collapse_all()
        tree.show(setup.collection, positions_of(setup.collection, []))
        assert len(tree) == 0
        assert tree.navigate("down", 10) == (-1, None)
        tree.close()

    run(main)


def test_the_versions_of_a_track(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree(copies=2)
        items, albums = library.items, library.albums
        single = items["Wish You Were Here (single)"]
        album = items["Wish You Were Here (album)"]
        hits = items["Wish You Were Here (hits)"]
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        release = floyd + 3
        tree.expand(release)
        # The album's tracks: one the library has versions of, one not.
        cigar, wish = release + 1, release + 2
        assert tree.key(wish)[2] == album
        assert tree.row(wish).expandable and not tree.row(wish).expanded
        assert not tree.row(cigar).expandable
        assert tree.toggle(cigar) == (cigar + 1, 0)
        # All of them, the best first, whatever release it's shown under.
        assert tree.toggle(wish) == (wish + 1, 3)
        assert tree.row(wish).expanded
        rows = range(wish + 1, wish + 4)
        assert [tree.kind(r) for r in rows] == [Kind.VERSION] * 3
        assert {tree.depth(r) for r in rows} == {tree.depth(wish) + 1}
        texts = [tree.row(r) for r in rows]
        assert [t.title for t in texts] == [
            "Wish You Were Here",
            "Wish You Were Here",
            "Hits",
        ]
        assert [t.number for t in texts] == ["best", "", ""]
        assert [t.detail for t in texts] == [
            "Wish You Were Here (single) · FLAC · 24 bit / 96 kHz",
            "FLAC · 16 bit / 44.1 kHz",
            "Wish You Were Here (hits) · MP3 · 320 kbit/s · 44.1 kHz",
        ]
        # The covers of the releases they're on.
        covers = [tree.cover(r) for r in rows]
        assert [c and c[0] for c in covers] == [
            albums[("Wish You Were Here", "single")],
            albums[("Wish You Were Here", "album")],
            albums[("Hits", "compilation")],
        ]
        assert tree.cover(wish) is None
        assert all(t.length and not t.expandable for t in texts)
        # The track is of its recording, a version is itself, on its own
        # release.
        assert tree.tracks_of(wish) == ([album], False)
        assert [tree.tracks_of(r) for r in rows] == [
            ([single], True),
            ([album], True),
            ([hits], True),
        ]
        assert tree.context(rows[2]) == Context(
            track=hits, release=albums[("Hits", "compilation")], artist="Pink Floyd"
        )
        assert [tree.row_of(tree.key(r)) for r in rows] == list(rows)
        assert tree.expand(rows[0]) == 0
        assert tree.parent(rows[2]) == wish
        # The keys go in and out as elsewhere.
        tree.current = wish
        assert tree.navigate("right", 10) == (wish + 1, None)
        assert tree.navigate("right", 10) == (wish + 1, None)
        assert tree.navigate("left", 10) == (wish, None)
        # Expanded with its release, and when the library changes.
        tree.current = rows[1]
        tree.toggle(release)
        tree.toggle(release)
        assert tree.kind(wish + 3) is Kind.VERSION
        tree.current = rows[1]
        tree.collection_changed(await setup.service.collection())
        assert tree.current == rows[1]
        # The second copy's is another row.
        second = next(
            r for r in range(wish + 4, len(tree)) if tree.row(r).title == "Pink Floyd"
        )
        assert not tree.is_expanded(second)
        tree.close()

    run(main)


def test_versions_deleted_or_without_a_release(library: Library) -> None:
    hits = library.items["Wish You Were Here (hits)"]
    single = library.items["Wish You Were Here (single)"]

    def change(sql: str, item_id: int) -> None:
        connection = sqlite3.connect(library.path)
        with connection:
            connection.execute(sql, (item_id,))
        connection.close()

    change("UPDATE items SET album_id = NULL WHERE id = ?", hits)

    async def main(setup: Setup) -> None:
        tree = setup.tree()
        # Deleted, and the index not read again yet.
        change("DELETE FROM items WHERE id = ?", single)
        tree.expand(find(tree, "Pink Floyd"))
        tree.expand(find(tree, "Wish You Were Here"))
        wish = next(
            r
            for r in range(len(tree))
            if tree.row(r).expandable and tree.kind(r) is Kind.TRACK
        )
        assert tree.toggle(wish) == (wish + 1, 3)
        gone, album, loose = (tree.row(r) for r in range(wish + 1, wish + 4))
        assert (gone.title, gone.detail, gone.length) == ("", "", "")
        assert album.title == "Wish You Were Here" and loose.length
        assert tree.cover(wish + 3) is None
        assert tree.context(wish + 3) == Context(
            track=hits, release=None, artist="Pink Floyd"
        )
        tree.close()
        assert setup.collection.release_of(hits) is None
        # Not in the library.
        assert setup.collection.release_of(-1) is None

    run(main)


def test_expanding_all_stops_at_the_tracks(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        tree.expand_all()
        assert Kind.VERSION not in tree.kinds
        wish = next(
            r
            for r in range(len(tree))
            if tree.row(r).expandable and tree.kind(r) is Kind.TRACK
        )
        # A track's versions, asked for.
        assert tree.expand_within(wish) == [(wish + 1, 0), (wish + 1, 3)]
        # Those a search didn't find too.
        hits = library.items["Wish You Were Here (hits)"]
        tree.show(setup.collection, positions_of(setup.collection, [hits]))
        row = next(r for r in range(len(tree)) if tree.kind(r) is Kind.TRACK)
        assert not tree.is_expanded(row)
        assert tree.expand(row) == 3
        assert (
            library.items["Wish You Were Here (single)"] in tree.tracks_of(row + 1)[0]
        )
        # The page keys count a version as the view shows it.
        tree.tall_height = 2.0
        tree.current = row
        assert tree.navigate("page-down", 4) == (row + 2, None)
        tree.close()

    run(main)


def test_a_search_shows_what_it_found_expanded(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        collection = setup.collection
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        tree.current = find(tree, "The Wall")
        browsed = titles(tree)
        found = await setup.service.query("title:wish")
        tree.show(collection, positions_of(collection, found))
        assert tree.searching
        assert titles(tree) == [
            "Various Artists",
            "  Hits",
            "    Wish You Were Here (hits)",
            "[P]",
            "Pink Floyd",
            "  Wish You Were Here",
            "    Wish You Were Here (album)",
            "  Wish You Were Here",
            "    Wish You Were Here (single)",
        ]
        # The Wall isn't there.
        assert tree.current == -1
        tree.current = 6
        assert tree.tracks_of(4) == (
            [
                library.items["Wish You Were Here (album)"],
                library.items["Wish You Were Here (single)"],
            ],
            True,
        )
        # Collapsed within the search only.
        tree.collapse(4)
        tree.show(collection, None)
        assert not tree.searching
        assert titles(tree) == browsed
        # The same search again (the library changed) keeps what's
        # collapsed; a new one expands again.
        tree.show(collection, positions_of(collection, found))
        tree.collapse(4)
        tree.show(collection, positions_of(collection, found), again=True)
        assert len(tree) == 5
        tree.show(collection, positions_of(collection, found))
        assert len(tree) == 9
        tree.close()

    run(main)


def test_a_large_search_shows_what_fits(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        collection = setup.collection
        found = await setup.service.query("pink")
        positions = positions_of(collection, found)
        monkeypatch.setattr(tree_module, "EXPAND_FOUND", 12)
        tree.show(collection, positions)
        # Two letters, three artists with seven groups; more than ten
        # tracks.
        assert titles(tree) == [
            "Various Artists",
            "  Hits",
            "[A]",
            "Aphex Twin",
            "  Ambient Floyd",
            "[P]",
            "Pink Floyd",
            "  Ambient Floyd",
            "  The Wall",
            "  Wish You Were Here",
            "  Wish You Were Here",
            "  Singletons",
        ]
        monkeypatch.setattr(tree_module, "EXPAND_FOUND", 11)
        tree.show(collection, positions)
        assert len(tree) == 5
        tree.close()

    run(main)


def test_the_library_changes(library: Library) -> None:
    """What's expanded stays, by what the rows are; a search shown stays
    until it runs again."""

    async def main(setup: Setup) -> None:
        tree = setup.tree()
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        tree.current = floyd + 3
        before = titles(tree)
        collection = await setup.service.collection()
        tree.collection_changed(collection)
        assert tree.outline.collection is collection
        assert titles(tree) == before
        assert tree.current == floyd + 3
        found = await setup.service.query("title:wish")
        tree.show(collection, positions_of(collection, found))
        searched = tree.outline
        tree.collection_changed(await setup.service.collection())
        assert tree.outline is searched
        tree.close()

    run(main)


def test_copies_are_expanded_each_on_its_own(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree(copies=2)
        # The letters again in each copy.
        assert len(tree) == 18
        assert tree.outline.artist_count == 10
        assert len(tree.outline) == 2 * (len(library.items) + 1)
        assert tree.row(10).title == "A"
        assert tree.key(1) != tree.key(10)
        assert tree.row(15).title == "Pink Floyd"
        tree.expand(15)
        assert len(tree) == 23
        assert tree.key(6) != tree.key(15)
        assert tree.tracks_of(15) == tree.tracks_of(6)
        tree.expand_all()
        assert len(tree) == 2 * (9 + 10 + 2 + len(library.items) + 1)
        tree.close()

    run(main)


def test_rows_wait_for_their_text_where_they_moved(library: Library) -> None:
    """Without the text read right away, rows are empty until it comes
    through the reader, and they're shown again where they are by then."""

    async def main(setup: Setup) -> None:
        service = cast(Any, setup.service)
        service.track_text_now = lambda ids: None
        service.release_text_now = lambda ids: None
        service.medium_text_now = lambda ids: None
        tree = setup.tree()
        tree.expand_all()
        # Various Artists' 4 rows, Aphex Twin's 5, the Beatles' 5, Pink
        # Floyd's first 3, each but the first after its letter.
        wall = 4 + 3 + 5 + 5 + 3
        assert tree.row(wall).title == ""
        assert tree.row(wall + 4).title == "Disc 2"
        assert tree.row(wall + 5).title == ""
        assert tree.empty == 3
        # Rows inserted and removed before them meanwhile.
        tree.collapse(5)
        tree.collapse(7)
        tree.expand(7)
        await until(lambda: len(setup.loaded) == 3)
        wall -= 4
        loaded = sorted(row for rows in setup.loaded for row in rows)
        assert loaded == [wall, wall + 4, wall + 5]
        assert tree.row(wall).title == "The Wall"
        assert tree.row(wall + 5).title == "Hey You"
        # Rows gone meanwhile aren't.
        tree.row(len(tree) - 1)
        tree.collapse(find(tree, "Various Artists"))
        tree.drop_text()
        assert len(tree.tracks) == 0
        tree.close()

    run(main)


def test_artists_are_their_musicbrainz_ids(library: Library) -> None:
    """Artists of the same name with different ids are two; one artist's
    groups of singletons apart in the index (sort names that differ)
    are one row."""
    import beets.library

    writable = beets.library.Library(str(library.path), str(library.music))
    added: dict[str, int] = {}
    waits, other = (
        "2a8a6f2e-2bdc-4f4e-9a62-1b3b5a1e8c11",
        "5f1b6c0e-6d0a-4a3e-8f8f-0c7e1d2b3a44",
    )
    for title, sort, mbid in (
        # As "Tom Waits" and "Waits, Tom": Various Artists come between.
        ("Downtown Train", "", waits),
        ("Jersey Girl", "Waits, Tom", waits),
        ("Cover Song", "", other),
    ):
        item_id = writable.add(
            beets.library.Item(
                path=f"/{title}.flac".encode(),
                title=title,
                artist="Tom Waits",
                albumartist="Tom Waits",
                albumartist_sort=sort,
                albumartists=["Tom Waits"],
                mb_albumartistids=[mbid],
            )
        )
        assert item_id is not None
        added[title] = item_id
    writable._close()

    async def main(setup: Setup) -> None:
        tree = setup.tree(copies=2)
        assert titles(tree)[:12] == [
            "Various Artists",
            "[A]",
            "Aphex Twin",
            "[B]",
            "The Beatles",
            "[P]",
            "Pink Floyd",
            # One letter for both.
            "[T]",
            "Tom Waits",
            "Tom Waits",
            "[]",
            "Unknown",
        ]
        # The same names and sort names: by id.
        downtown, jersey = added["Downtown Train"], added["Jersey Girl"]
        assert tree.tracks_of(8) == ([downtown, jersey], False)
        assert tree.tracks_of(9) == ([added["Cover Song"]], False)
        assert tree.key(8) != tree.key(9)
        # Its singletons, from two groups, are one row, by title.
        tree.expand(8)
        assert titles(tree)[9:10] == ["  Singletons"]
        tree.expand(9)
        assert titles(tree)[10:12] == ["    Downtown Train", "    Jersey Girl"]
        assert tree.row_of(tree.key(9)) == 9
        tree.current = 11
        tree.collapse_all()
        assert tree.current == 8
        tree.close()

    run(main)


def test_a_release_of_two_artists_is_under_each(library: Library) -> None:
    """Expanded and selected under each artist on its own."""

    async def main(setup: Setup) -> None:
        tree = setup.tree()
        aphex = find(tree, "Aphex Twin")
        tree.expand(aphex)
        assert titles(tree)[aphex : aphex + 3] == [
            "Aphex Twin",
            "  Ambient Floyd",
            "  Singletons",
        ]
        ambient = tree.row(aphex + 1)
        assert (ambient.number, ambient.title) == ("1994", "Ambient Floyd")
        tree.expand(aphex + 1)
        # The track's artist, which isn't the one it's under.
        drift = tree.row(aphex + 2)
        assert (drift.title, drift.detail) == (
            "Interstellar Drift",
            "Pink Floyd & Aphex Twin",
        )
        tree.current = aphex + 2
        selected = tree.key(aphex + 2)
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        under_floyd = floyd + 1
        assert tree.row(under_floyd).title == "Ambient Floyd"
        assert not tree.is_expanded(under_floyd)
        assert tree.key(under_floyd) != tree.key(aphex + 1)
        assert tree.tracks_of(under_floyd) == tree.tracks_of(aphex + 1)
        # The selection stays with the row it was.
        tree.expand(under_floyd)
        tree.collection_changed(await setup.service.collection())
        assert tree.key(tree.current) == selected
        assert tree.current == aphex + 2
        tree.close()

    run(main)


def test_a_reissue_shows_and_sorts_by_its_own_year(library: Library) -> None:
    import beets.library

    writable = beets.library.Library(str(library.path), str(library.music))
    for album, year in (("The Wall", 1979), ("The Wall (Immersion)", 2012)):
        item = beets.library.Item(
            path=f"/{album}.flac".encode(),
            title=album,
            album=album,
            albumartist="Roger Waters",
            original_year=1979,
            year=year,
        )
        writable.add_album([item])
    writable._close()

    async def main(setup: Setup) -> None:
        tree = setup.tree()
        # Without MusicBrainz ids: the unknown artist's.
        waters = find(tree, "Unknown")
        tree.expand(waters)
        rows = [tree.row(r) for r in (waters + 1, waters + 2)]
        assert [(r.number, r.title) for r in rows] == [
            ("2012", "The Wall (Immersion)"),
            ("1979", "The Wall"),
        ]
        tree.close()

    run(main)


def test_releases_rows_and_their_covers(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        # The view shows a release's row as two.
        rows = ViewRows(tree.kinds)
        assert len(rows) == len(tree) + 5
        assert rows.view_row(floyd + 1) == floyd + 1
        assert rows.view_rows(floyd + 2) == range(floyd + 3, floyd + 5)
        assert rows.tree_row(floyd + 4) == (floyd + 2, 1)
        assert rows.tree_row(floyd + 5) == (floyd + 3, 0)
        assert rows.tree_row(len(rows)) == (-1, 0)
        assert rows.view_row(-1) == -1
        assert len(ViewRows()) == 0
        # A release's cover, once its text is read; not the singletons'.
        assert tree.cover(floyd) is None
        wall = find(tree, "The Wall")
        found = tree.cover(wall)
        album = setup.collection.groups.album_ids
        assert found is not None
        assert found[0] in album
        assert found[1] is not None and found[1].name == "cover.jpg"
        assert tree.cover(find(tree, "Singletons")) is None
        # Rows waiting for it are told where they are once it's loaded.
        tree.wait_for_cover(wall, found[0])
        assert tree.expand(find(tree, "Aphex Twin")) == 2
        setup.loaded.clear()
        tree.covers_loaded([found[0]])
        assert setup.loaded == [[wall + 2]]
        assert find(tree, "The Wall") == wall + 2
        tree.close()

    run(main)


def test_a_page_is_fewer_rows_where_releases_are_taller(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        tree.tall_height = 2.0
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        tree.current = floyd
        # Two releases' rows of two rows each.
        assert tree.navigate("page-down", 4) == (floyd + 2, None)
        # The release's row and the artist's.
        assert tree.navigate("page-up", 3) == (floyd, None)
        # A page smaller than a row still moves.
        assert tree.navigate("page-down", 1) == (floyd + 1, None)
        tree.tall_height = 1.0
        assert tree.navigate("page-up", 3) == (floyd - 2, None)
        tree.close()

    run(main)
