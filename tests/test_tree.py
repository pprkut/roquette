# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The collection tree's rows on the test library, through the library
service."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, cast

import pytest

from roquette.library.config import read_config
from roquette.library.index import ReleaseText
from roquette.library.service import Collection, LibraryService
from roquette.modules import tree as tree_module
from roquette.modules.host import Context
from roquette.modules.tree import Kind, Tree, positions_of, release_detail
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
    """The rows, indented by their depth."""
    return ["  " * tree.depth(r) + tree.row(r).title for r in range(len(tree))]


def find(tree: Tree, title: str) -> int:
    return next(r for r in range(len(tree)) if tree.row(r).title == title)


def test_the_artists_releases_media_and_tracks(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        assert titles(tree) == [
            "Aphex Twin",
            "The Beatles",
            "Pink Floyd",
            "Various Artists",
        ]
        assert all(tree.row(r).expandable for r in range(len(tree)))
        floyd = find(tree, "Pink Floyd")
        assert tree.toggle(floyd) == (floyd + 1, 4)
        assert tree.row(floyd).expanded
        # The album and the single of the same name apart, the singletons
        # last.
        assert titles(tree)[floyd : floyd + 5] == [
            "Pink Floyd",
            "  Wish You Were Here",
            "  Wish You Were Here",
            "  The Wall",
            "  Singletons",
        ]
        album, single = tree.row(floyd + 1), tree.row(floyd + 2)
        assert (album.number, album.detail) == ("1975", "")
        assert (single.number, single.detail) == ("1975", "single")
        assert tree.row(floyd + 4).detail == "1 track"
        # A release of two media shows them.
        wall = floyd + 3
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
        assert tree.expand(floyd + 1) == 2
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
        # Expanding what's expanded, or a track, does nothing.
        assert tree.expand(various) == 0
        assert tree.expand(various + 2) == 0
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
        assert tree.toggle(floyd) == (floyd + 1, -6)
        # The selection within goes to the row collapsed.
        assert tree.current == floyd
        assert len(tree) == 4
        tree.expand(floyd)
        assert titles(tree) == expanded
        tree.collapse_all()
        assert len(tree) == 4
        assert tree.current == floyd
        # Only the rows after the one expanded change.
        assert tree.expand_within(floyd) == [(floyd + 1, 0), (floyd + 1, 14)]
        assert len(tree) == 4 + 4 + 2 + 1 + 2 + 4 + 1
        assert tree.current == floyd
        # What's selected within stays selected.
        tree.current = len(tree) - 2
        selected = tree.key(tree.current)
        assert tree.expand_within(floyd) == [(floyd + 1, -14), (floyd + 1, 14)]
        assert tree.key(tree.current) == selected
        # Collapsing all, the album artist it's in is selected.
        tree.collapse_all()
        assert tree.current == floyd
        tree.expand_all()
        assert len(tree) == 4 + 7 + 2 + len(library.items)
        tree.collapse_all()
        tree.expand(floyd)
        assert tree.expand_within(floyd + 3) == [(floyd + 4, 0), (floyd + 4, 6)]
        assert len(tree) == 4 + 4 + 2 + 4
        assert tree.expand_within(floyd + 4) == [(floyd + 5, -2), (floyd + 5, 2)]
        # A track has nothing within.
        assert tree.expand_within(floyd + 5) == []
        assert len(tree) == 4 + 4 + 2 + 4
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
        assert pinned == (True,) * 7 + (False,)
        assert ids == [
            items["Have a Cigar"],
            items["Wish You Were Here (album)"],
            items["Wish You Were Here (single)"],
            items["In the Flesh?"],
            items["The Thin Ice"],
            items["Hey You"],
            items["Is There Anybody Out There?"],
            items["Echoes (live)"],
        ]
        tree.expand(floyd)
        single = items["Wish You Were Here (single)"]
        assert tree.tracks_of(floyd + 2) == ([single], True)
        assert tree.tracks_of(floyd + 4) == ([items["Echoes (live)"]], False)
        tree.expand(floyd + 3)
        assert tree.tracks_of(floyd + 5) == (
            [items["Hey You"], items["Is There Anybody Out There?"]],
            True,
        )
        tree.expand(floyd + 5)
        assert tree.tracks_of(floyd + 6) == ([items["Hey You"]], False)
        # An artist with only releases, or only singletons: one flag.
        beatles = find(tree, "The Beatles")
        assert tree.tracks_of(beatles)[1] is True
        aphex = find(tree, "Aphex Twin")
        assert tree.tracks_of(aphex)[1] is False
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
        tree.close()

    run(main)


def test_navigating(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        # Nothing selected: the first row.
        assert tree.navigate("down", 10) == (0, None)
        assert tree.navigate("end", 10) == (3, None)
        assert tree.navigate("up", 10) == (2, None)
        # Right expands, then goes in; left goes out, then collapses.
        assert tree.navigate("right", 10) == (2, (3, 4))
        assert tree.navigate("right", 10) == (3, None)
        assert tree.navigate("right", 10) == (3, (4, 2))
        assert tree.navigate("right", 10) == (4, None)
        assert tree.navigate("right", 10) == (4, None)
        assert tree.navigate("left", 10) == (3, None)
        assert tree.navigate("left", 10) == (3, (4, -2))
        assert tree.navigate("left", 10) == (2, None)
        assert tree.navigate("left", 10) == (2, (3, -4))
        assert tree.navigate("left", 10) == (2, None)
        assert tree.navigate("page-down", 10) == (3, None)
        assert tree.navigate("page-up", 10) == (0, None)
        assert tree.navigate("home", 10) == (0, None)
        assert tree.parent(0) == -1
        tree.collapse_all()
        tree.show(setup.collection, positions_of(setup.collection, []))
        assert len(tree) == 0
        assert tree.navigate("down", 10) == (-1, None)
        tree.close()

    run(main)


def test_a_search_shows_what_it_found_expanded(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tree = setup.tree()
        collection = setup.collection
        floyd = find(tree, "Pink Floyd")
        tree.expand(floyd)
        tree.current = floyd + 3
        browsed = titles(tree)
        found = await setup.service.query("title:wish")
        tree.show(collection, positions_of(collection, found))
        assert tree.searching
        assert titles(tree) == [
            "Pink Floyd",
            "  Wish You Were Here",
            "    Wish You Were Here (album)",
            "  Wish You Were Here",
            "    Wish You Were Here (single)",
            "Various Artists",
            "  Hits",
            "    Wish You Were Here (hits)",
        ]
        # The Wall isn't there.
        assert tree.current == -1
        tree.current = 2
        assert tree.tracks_of(0) == (
            [
                library.items["Wish You Were Here (album)"],
                library.items["Wish You Were Here (single)"],
            ],
            True,
        )
        # Collapsed within the search only.
        tree.collapse(0)
        tree.show(collection, None)
        assert not tree.searching
        assert titles(tree) == browsed
        # The same search again (the library changed) keeps what's
        # collapsed; a new one expands again.
        tree.show(collection, positions_of(collection, found))
        tree.collapse(0)
        tree.show(collection, positions_of(collection, found), again=True)
        assert len(tree) == 4
        tree.show(collection, positions_of(collection, found))
        assert len(tree) == 8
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
        monkeypatch.setattr(tree_module, "EXPAND_FOUND", 10)
        tree.show(collection, positions)
        # Two artists with four releases and one, nine tracks in all.
        assert titles(tree) == [
            "Pink Floyd",
            "  Wish You Were Here",
            "  Wish You Were Here",
            "  The Wall",
            "  Singletons",
            "Various Artists",
            "  Hits",
        ]
        monkeypatch.setattr(tree_module, "EXPAND_FOUND", 6)
        tree.show(collection, positions)
        assert len(tree) == 2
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
        assert len(tree) == 8
        assert tree.outline.artist_count == 8
        assert len(tree.outline) == 2 * len(library.items)
        assert tree.row(6).title == "Pink Floyd"
        tree.expand(6)
        assert len(tree) == 12
        assert tree.key(2) != tree.key(6)
        assert tree.tracks_of(6) == tree.tracks_of(2)
        tree.expand_all()
        assert len(tree) == 2 * (4 + 7 + 2 + len(library.items))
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
        # Aphex Twin's 4 rows, the Beatles' 5, Pink Floyd's first 6.
        wall = 4 + 5 + 6
        assert tree.row(wall).title == ""
        assert tree.row(wall + 4).title == "Disc 2"
        assert tree.row(wall + 5).title == ""
        assert tree.empty == 3
        # Rows inserted and removed before them meanwhile.
        tree.collapse(0)
        tree.collapse(1)
        tree.expand(1)
        await until(lambda: len(setup.loaded) == 3)
        wall -= 3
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


def test_an_artist_is_shown_once(library: Library) -> None:
    """Groups of one album artist apart in the index (sort names that
    differ) are one artist, where it first comes; two groups of its
    singletons are two rows, each its own."""
    import beets.library

    writable = beets.library.Library(str(library.path), str(library.music))
    added: dict[str, int] = {}
    # As "Tom Waits" and "Waits, Tom": Various Artists come between.
    for title, sort in (("Downtown Train", ""), ("Jersey Girl", "Waits, Tom")):
        item_id = writable.add(
            beets.library.Item(
                path=f"/{title}.flac".encode(),
                title=title,
                artist="Tom Waits",
                albumartist="Tom Waits",
                albumartist_sort=sort,
            )
        )
        assert item_id is not None
        added[title] = item_id
    writable._close()

    async def main(setup: Setup) -> None:
        tree = setup.tree(copies=2)
        assert titles(tree)[:5] == [
            "Aphex Twin",
            "The Beatles",
            "Pink Floyd",
            "Tom Waits",
            "Various Artists",
        ]
        tree.expand(3)
        assert titles(tree)[4:6] == ["  Singletons", "  Singletons"]
        downtown, jersey = added["Downtown Train"], added["Jersey Girl"]
        assert tree.tracks_of(3) == ([downtown, jersey], False)
        # Each row is found as itself.
        first, second = tree.key(4), tree.key(5)
        assert first != second
        assert (tree.row_of(first), tree.row_of(second)) == (4, 5)
        assert tree.tracks_of(5) == ([jersey], False)
        # What's expanded and selected stays with its row.
        tree.expand(5)
        tree.current = 5
        tree.collapse(3)
        tree.expand(3)
        assert (tree.is_expanded(4), tree.is_expanded(5)) == (False, True)
        tree.collapse_all()
        assert tree.current == 3
        assert tree.row(8).title == "Tom Waits"
        assert not tree.is_expanded(8)
        tree.close()

    run(main)
