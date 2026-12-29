# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Tracks and Covers modules' UI code on the test library, through
the library service, with a stand-in for the Slint window."""

import asyncio
from array import array
from collections.abc import Awaitable, Callable, Sequence
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import beets.library
import slint
from PIL import Image

from roquette.library.config import read_config
from roquette.library.service import Collection, LibraryService
from roquette.measure import Stopwatch
from roquette.modules.host import Context
from roquette.threads import Inbox
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi
from tests.conftest import Library
from tests.test_ui import stub_window

if TYPE_CHECKING:
    from roquette.ui.modules.tree import TreeModule


class Actions:
    """What the modules ask of the live playlist."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[int], bool | Sequence[bool], int | None]] = []

    def append(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = None,
        if_stopped: bool = False,
    ) -> None:
        # Shown as "append-if-stopped" when it plays only then.
        how = "append-if-stopped" if if_stopped else "append"
        self.calls.append((how, list(ids), pinned, play))

    def play_next(
        self, ids: Sequence[int], *, pinned: bool | Sequence[bool] = False
    ) -> None:
        self.calls.append(("play_next", list(ids), pinned, None))

    def replace(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = 0,
    ) -> None:
        self.calls.append(("replace", list(ids), pinned, play))


class Setup:
    def __init__(
        self, inbox: Inbox, service: LibraryService, collection: Collection
    ) -> None:
        self.window = stub_window()
        self.ui = ModuleUi(self.window, inbox, Stopwatch(False))
        self.service = service
        self.collection = collection
        self.actions = Actions()
        self.selected: list[Context | None] = []
        self.services: Any = SimpleNamespace(
            library=service,
            actions=self.actions,
            select=self.selected.append,
        )


def run(main: Callable[[Setup], Awaitable[None]]) -> None:
    async def with_library() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            await main(Setup(inbox, service, await service.collection()))
        finally:
            service.close()
            inbox.close()

    asyncio.run(with_library())


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.001)


def beets_library(library: Library) -> beets.library.Library:
    return beets.library.Library(str(library.path), str(library.music))


def dragged(data: slint.DataTransfer) -> tuple[DraggedTracks | None, str | None]:
    """What a drag carries: its tracks, looked up as when it's dropped,
    and its text."""
    tracks = data.user_data
    if isinstance(tracks, DraggedLater):
        tracks = tracks.tracks()
    return cast(DraggedTracks | None, tracks), data.plain_text


def tree_drag(module: "TreeModule", row: int) -> slint.DataTransfer:
    """A tree row's drag data, with its text as the view has it."""
    if module.tree is None or not 0 <= row < len(module.tree):
        return module._drag_data(row, "", "")
    text = module.tree.row(row)
    return module._drag_data(row, text.title, text.detail)


# Covers


def test_the_cover_cells(library: Library) -> None:
    """A cell's text, read right away, and its cover once it's loaded;
    none for a release without one or whose cover can't be read."""
    from roquette.ui.modules.covers import CoversModule

    # No cover for one release at all.
    beets = beets_library(library)
    [abbey] = beets.albums("album:Abbey")
    abbey.artpath = None
    abbey.store()
    beets._close()
    wall = library.music / "The Wall" / "cover.jpg"
    wall.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), "red").save(wall)

    async def main(setup: Setup) -> None:
        module = CoversModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        assert module.measurements() == ""
        module.shown()
        model = module.model
        assert model is not None
        releases = len(setup.collection.index.releases.ids)
        assert model.row_count() == releases
        module._columns_changed(3)
        assert model.columns == 3
        assert model.row_count() == -(-releases // 3)
        module._cells_shown_changed(30)
        rows = [model.row_data(row) for row in range(model.row_count())]
        assert model.row_data(model.row_count()) is None
        cells = [cell for row in rows if row for cell in row["cells"]]
        assert len(cells) == releases
        # The last row has the cells that are left.
        last = rows[-1]
        assert last is not None
        assert last["first"] == 3 * (len(rows) - 1)
        titles = [cell["title"] for cell in cells]
        assert "The Wall" in titles
        # The covers of the others don't exist: none, once they're tried.
        await until(lambda: model.loaded == 1 and len(model._missing) == releases - 1)
        await asyncio.sleep(0.01)
        index = titles.index("The Wall")
        row = model.row_data(index // 3)
        assert row is not None
        cell = row["cells"][index % 3]
        assert cell["has-cover"]
        # Not scaled up.
        assert (cell["cover"].width, cell["cover"].height) == (40, 40)
        again = [model.row_data(r) for r in range(model.row_count())]
        shown = [c["has-cover"] for r in again if r for c in r["cells"]]
        assert shown == [i == index for i in range(releases)]
        assert module.measurements().startswith(
            f"cover cells read: {model.reads}, covers loaded: 1, cached: 1"
        )
        module.hidden()
        module.drop_caches()
        assert module.model is None
        assert isinstance(module.view.rows, slint.ListModel)
        assert module.grid is not None
        assert len(module.grid.text) == 0
        module.close()

    run(main)


def test_a_cover_cell_waits_for_its_text(library: Library) -> None:
    """While the database is locked, the text comes through the reader;
    the cell is shown loading until then."""
    from roquette.ui.modules.covers import CoversModule

    async def main(setup: Setup) -> None:
        cast(Any, setup.service).release_text_now = lambda ids: None
        module = CoversModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        module.shown()
        model = module.model
        assert model is not None
        changed: list[int] = []
        cast(Any, model).notify_row_changed = changed.append
        row = model.row_data(0)
        assert row is not None
        [cell] = row["cells"]
        assert (cell["title"], cell["has-cover"]) == ("", True)
        await until(lambda: 0 in changed)
        row = model.row_data(0)
        assert row is not None
        assert row["cells"][0]["title"] != ""
        module.close()

    run(main)


def test_selecting_and_playing_a_release(library: Library) -> None:
    from roquette.ui.modules.covers import CoversModule

    async def main(setup: Setup) -> None:
        module = CoversModule(setup.services, setup.ui)
        # Not before the library is there.
        module._select(0)
        module._navigate("right", 3)
        module._activate(0)
        assert dragged(module._drag_data(0)) == (None, None)
        assert setup.selected == []
        module.collection_changed(setup.collection)
        collection = setup.collection
        ids = collection.index.releases.ids
        module._select(1)
        assert module.view.current == 1
        [context] = setup.selected
        assert context is not None
        assert context.release == ids[1]
        assert context.artist
        module._navigate("end", 3)
        assert module.view.current == len(ids) - 1
        last = setup.selected[-1]
        assert last is not None
        assert last.release == ids[-1]
        module._activate(-1)
        assert setup.actions.calls == []
        module._activate(0)
        tracks = collection.album_tracks(ids[0])
        assert setup.actions.calls == [("append-if-stopped", tracks, True, 0)]
        dragged_tracks, text = dragged(module._drag_data(0))
        assert dragged_tracks == DraggedTracks(tuple(tracks), True)
        assert module.grid is not None
        release = module.grid.release(0)
        assert release is not None
        assert text == f"{release.albumartist} – {release.title}"
        module.close()

    run(main)


def test_the_cover_grid_keeps_its_covers_for_the_same_releases(
    library: Library,
) -> None:
    """A library change with the same releases updates the cells in
    place; the cells loaded meanwhile are shown again."""
    from roquette.ui.modules.covers import CoversModule

    async def main(setup: Setup) -> None:
        module = CoversModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        module.shown()
        model = module.model
        assert model is not None
        changed: list[int] = []
        cast(Any, model).notify_row_changed = changed.append
        module.collection_changed(await setup.service.collection())
        assert module.model is model
        module._cells_loaded([0, 1])
        assert changed == [0, 1]
        module.close()

    run(main)


def test_the_registry_makes_each_module(library: Library) -> None:
    from roquette.modules.host import Module
    from roquette.ui.modules import MODULES, infos

    async def main(setup: Setup) -> None:
        made = [info.create(setup.services) for info in infos(setup.ui)]
        assert [type(m).__name__ for m in made] == [
            f"{entry.title}Module" for entry in MODULES
        ]
        for module in made:
            assert isinstance(module, Module)
            module.close()

    run(main)


# Tree


def test_the_tree_s_rows_and_what_they_add(library: Library) -> None:
    from roquette.ui.modules.tree import TreeModule

    async def main(setup: Setup) -> None:
        module = TreeModule(setup.services, setup.ui)
        # Not before the library is there.
        calls: list[Callable[[], None]] = [
            lambda: module._select(0),
            lambda: module._toggle(0),
            lambda: module._navigate("down", 10),
            lambda: module._activate(0),
            lambda: module._menu(0, "append"),
            lambda: module._menu(0, "collapse-all"),
            lambda: module._search("pink"),
            module.prepare_autoscroll,
        ]
        for call in calls:
            call()
        assert dragged(tree_drag(module, 0)) == (None, None)
        assert module.measurements() == ""
        module.collection_changed(setup.collection)
        model = module.model
        assert model.row_count() == 9
        rows = [model.row_data(r) for r in range(9)]
        assert [r["title"] for r in rows if r] == [
            "Various Artists",
            "A",
            "Aphex Twin",
            "B",
            "The Beatles",
            "P",
            "Pink Floyd",
            "",
            "Unknown",
        ]
        assert model.row_data(9) is None
        # A separator isn't selected, added or dragged.
        module._select(1)
        module._activate(1)
        module._menu(1, "append")
        assert module.tree is not None and module.tree.current == -1
        assert (setup.selected, setup.actions.calls) == ([], [])
        assert dragged(tree_drag(module, 1)) == (None, None)
        changed: list[int] = []
        added: list[tuple[int, int]] = []
        removed: list[tuple[int, int]] = []
        cast(Any, model).notify_row_changed = changed.append
        cast(Any, model).notify_row_added = lambda s, c: added.append((s, c))
        cast(Any, model).notify_row_removed = lambda s, c: removed.append((s, c))
        # Its five releases, each two of the view's rows.
        module._toggle(6)
        assert (changed, added, model.row_count()) == ([6], [(7, 10)], 19)
        model.rows_loaded([1, 99])
        assert changed == [6, 1]
        assert setup.selected == []
        module._select(6)
        assert module.view.current == 6
        assert setup.selected == [Context(artist="Pink Floyd")]
        module._navigate("down", 10)
        ambient = library.albums[("Ambient Floyd", "album")]
        assert setup.selected[-1] == Context(release=ambient, artist="Pink Floyd")
        module._navigate("left", 10)
        module._navigate("left", 10)
        assert removed == [(7, 10)]
        assert module.view.current == 6
        # Without a move, the selection is the same.
        module._navigate("left", 10)
        assert len(setup.selected) == 3
        items = library.items
        floyd = [
            items[name]
            for name in (
                "Interstellar Drift",
                "In the Flesh?",
                "The Thin Ice",
                "Hey You",
                "Is There Anybody Out There?",
                "Have a Cigar",
                "Wish You Were Here (album)",
                "Wish You Were Here (single)",
                "Echoes (live)",
            )
        ]
        module._activate(6)
        module._menu(6, "append")
        module._menu(6, "play-next")
        module._menu(6, "replace")
        module._activate(-1)
        module._menu(99, "append")
        # The releases are pinned, the singletons aren't.
        pinned = (True,) * 8 + (False,)
        assert setup.actions.calls == [
            ("append-if-stopped", floyd, pinned, 0),
            ("append", floyd, pinned, None),
            ("play_next", floyd, pinned, None),
            ("replace", floyd, pinned, 0),
        ]
        assert dragged(tree_drag(module, 6)) == (
            DraggedTracks(tuple(floyd), pinned),
            "Pink Floyd",
        )
        assert module.tree is not None
        reads = module.tree.reads
        various_drag = module._drag_data(0, "Various Artists", "")
        # Made without reading the row.
        assert module.tree.reads == reads
        reveal = module.view.reveal
        module._menu(6, "expand-all")
        assert model.row_count() == 9 + 5 * 2 + 2 + 9
        # The rows after the artist are inserted, the rest stay.
        assert added[-1] == (7, 21)
        assert module.view.reveal == reveal
        # Before the unknown artist and its separator.
        echoes = len(module.tree) - 3
        echoes_drag = tree_drag(module, echoes)
        assert dragged(echoes_drag) == (
            DraggedTracks((items["Echoes (live)"],), False),
            "Pink Floyd – Echoes (live)",
        )
        # The tracks are those of what the row is, wherever it is now.
        hits = (items["Wish You Were Here (hits)"], items["Windowlicker"])
        assert dragged(various_drag)[0] == DraggedTracks(hits, True)
        module._select(echoes)
        module._menu(6, "collapse-all")
        assert model.row_count() == 9
        # The artist the track is in is selected, and shown.
        assert module.view.current == 6
        assert setup.selected[-1] == Context(artist="Pink Floyd")
        assert module.view.reveal == reveal + 1
        # Not shown any more: nothing.
        assert dragged(echoes_drag)[0] is None
        module._menu(99, "expand-all")
        module._select(0)
        module._navigate("expand-all", 10)
        various = 0
        assert module.tree is not None
        assert module.tree.row(various + 2).title == "Wish You Were Here (hits)"
        assert dragged(tree_drag(module, various + 2))[1] == (
            "Pink Floyd – Wish You Were Here (hits)"
        )
        assert dragged(tree_drag(module, various + 1))[1] == "Various Artists – Hits"
        # A track's versions are two of the view's rows each, and pinned.
        count = model.row_count()
        module._toggle(various + 2)
        assert model.row_count() == count + 3 * 2
        best = (items["Wish You Were Here (single)"],)
        assert dragged(tree_drag(module, various + 3)) == (
            DraggedTracks(best, True),
            "Pink Floyd – Wish You Were Here (hits) – Wish You Were Here",
        )
        module._activate(various + 2)
        module._activate(various + 3)
        assert setup.actions.calls[-2:] == [
            (
                "append-if-stopped",
                [items["Wish You Were Here (hits)"]],
                False,
                0,
            ),
            ("append-if-stopped", list(best), True, 0),
        ]
        module._toggle(various + 2)
        assert model.row_count() == count
        module._select(99)
        module.tree.current = -1
        module._navigate("expand-all", 10)
        module.prepare_autoscroll()
        # The release of two artists twice; the releases' rows two each.
        assert model.row_count() == 9 + 10 * 2 + 2 + len(items) + 1
        assert module.measurements().startswith("tree rows read: ")
        module.drop_caches()
        assert len(module.tree.tracks) == 0
        module.close()

    run(main)


def test_searching_the_tree(library: Library) -> None:
    from roquette.ui.modules.tree import TreeModule

    async def main(setup: Setup) -> None:
        # The text of a view made before the module is searched for.
        setup.window.TreeModule.query = "title:wish"
        module = TreeModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        await module.search.wait()
        view = module.view
        assert (view.status, view.failed) == ("3 tracks found", False)
        # Three releases, each two of the view's rows.
        assert module.model.row_count() == 12
        # One that doesn't parse keeps what was found.
        module._search('"wish')
        await module.search.wait()
        assert view.failed
        assert view.status
        assert module.model.row_count() == 12
        module._search("title:hey")
        await module.search.wait()
        assert (view.status, view.failed) == ("1 track found", False)
        # The letter, the artist, the release (two rows), the medium, the
        # track.
        assert module.model.row_count() == 6
        module._search("title:nothing")
        await module.search.wait()
        assert (view.status, module.model.row_count()) == ("Nothing found", 0)
        module._search("title:hey")
        await module.search.wait()
        # Collapsed; the library changes, the search runs again and stays
        # collapsed.
        assert module.tree is not None
        module._toggle(1)
        assert module.model.row_count() == 2
        module.collection_changed(await setup.service.collection())
        await module.search.wait()
        assert module.model.row_count() == 2
        assert module.tree.outline.collection is module.collection
        module._search("")
        await module.search.wait()
        assert (view.status, module.model.row_count()) == ("", 9)
        module.collection_changed(await setup.service.collection())
        assert module.model.row_count() == 9
        # A search that doesn't find the row selected: nothing is selected.
        module._select(2)
        assert setup.selected[-1] == Context(artist="Aphex Twin")
        module.collection_changed(await setup.service.collection())
        module._search("title:hey")
        await module.search.wait()
        assert module.view.current == -1
        assert setup.selected[-1] is None
        # Until the selection changes, the modules aren't told again.
        told = len(setup.selected)
        module._search("title:hey you")
        await module.search.wait()
        assert len(setup.selected) == told
        module.close()

    run(main)


def test_the_tree_s_search_reports_a_database_error(library: Library) -> None:
    import sqlite3

    from roquette.ui.modules.tree import TreeModule

    async def main(setup: Setup) -> None:
        async def query(text: str, stop: Callable[[], bool]) -> array[int]:
            raise sqlite3.OperationalError("disk I/O error")

        cast(Any, setup.service).query = query
        module = TreeModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        module._search("pink")
        await module.search.wait()
        assert module.view.failed
        assert module.view.status == "the library can't be searched: disk I/O error"
        module.close()

    run(main)


def test_the_tree_s_release_covers(library: Library) -> None:
    """A release's row shows its cover once it's loaded, wherever the row
    is by then; the placeholder for a release without one."""
    from roquette.modules.tree import Kind
    from roquette.ui.modules.tree import TreeModule

    beets = beets_library(library)
    [abbey] = beets.albums("album:Abbey")
    abbey.artpath = None
    abbey.store()
    beets._close()
    wall = library.music / "The Wall" / "cover.jpg"
    wall.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (100, 100), "red").save(wall)

    async def main(setup: Setup) -> None:
        module = TreeModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        tree, model = module.tree, module.model
        assert tree is not None
        floyd = next(r for r in range(len(tree)) if tree.row(r).title == "Pink Floyd")
        module._toggle(floyd)
        beatles = next(
            r for r in range(len(tree)) if tree.row(r).title == "The Beatles"
        )
        module._toggle(beatles)
        rows = {
            tree.row(r).title: r
            for r in range(len(tree))
            if tree.kind(r) is Kind.RELEASE
        }
        # Asked for: a frame, until it's loaded (or can't be).
        shown = {
            title: model.row_data(model.view_row(row)) for title, row in rows.items()
        }
        assert shown["The Wall"] is not None and shown["The Wall"]["has-cover"]
        assert shown["Ambient Floyd"] is not None
        assert shown["Ambient Floyd"]["has-cover"]
        # Without a cover, or the singletons: the placeholder at once.
        assert shown["Abbey Road"] is not None
        assert not shown["Abbey Road"]["has-cover"]
        assert shown["Singletons"] is not None
        assert not shown["Singletons"]["has-cover"]
        # Rows removed before them meanwhile: the rows where they are now.
        changed: list[int] = []
        cast(Any, model).notify_row_changed = changed.append
        module._toggle(beatles)
        # The Wall's, and two that can't be read (Ambient Floyd's and one of
        # the two Wish You Were Here, by title).
        await until(
            lambda: model.covers.loaded == 1 and len(model.covers._missing) == 2
        )
        moved = rows["The Wall"] - 1
        assert tree.row(moved).title == "The Wall"
        # Both its halves.
        assert {model.view_row(moved), model.view_row(moved) + 1} <= set(changed)
        data = model.row_data(model.view_row(moved) + 1)
        assert data is not None and data["part"] == 1
        data = model.row_data(model.view_row(moved))
        assert data is not None and data["has-cover"]
        # At the size shown, from the stub window's 40 px.
        assert (data["cover"].width, data["cover"].height) == (40, 40)
        # A cover that can't be read: the placeholder.
        ambient = model.row_data(model.view_row(rows["Ambient Floyd"] - 1))
        assert ambient is not None and not ambient["has-cover"]
        assert "covers loaded: 1, cached: 1" in module.measurements()
        # A click on a release's bottom half selects the release; the view
        # is told its top half.
        module.view.select(model.view_row(moved) + 1)
        assert (tree.current, module.view.current) == (moved, model.view_row(moved))
        module.drop_caches()
        assert model.covers.cached == (0, 0)
        module.close()

    run(main)


def test_the_tree_s_cover_cache_grows_with_the_scale(library: Library) -> None:
    """As many covers fit at 2× as at 1×."""
    from roquette.ui.modules.tree import TreeModule
    from roquette.ui.tree_rows import COVER_CACHE_BYTES

    async def main(setup: Setup) -> None:
        for scale, cache in ((1.0, COVER_CACHE_BYTES), (2.0, 4 * COVER_CACHE_BYTES)):
            setup.window.scale_factor = scale
            module = TreeModule(setup.services, setup.ui)
            assert module.model.covers.size == round(40 * scale)
            assert module.model.covers.max_bytes == cache
            module.close()

    run(main)
