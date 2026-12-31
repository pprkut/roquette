# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Tree module's UI code, and the registry of modules, on the test library, through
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
from roquette.ui.entry_view import DraggedEntries
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi
from tests.conftest import Library
from tests.test_ui import stub_window

if TYPE_CHECKING:
    from roquette.ui.modules.tree import TreeModule


class Actions:
    """What the modules ask of the live playlist."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[int], bool | Sequence[bool], int | None]] = []
        # Of each call, whether it adds every track.
        self.every: list[bool] = []
        # What's in the live playlist.
        self.live: list[tuple[bytes, bool]] = []
        # Its tracks, for `jump`; and whether nothing plays.
        self.there: list[int] = []
        self.stopped = True

    def append(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = None,
        if_stopped: bool = False,
        every: bool = False,
    ) -> None:
        # Shown as "append-if-stopped" when it plays only then.
        how = "append-if-stopped" if if_stopped else "append"
        self.calls.append((how, list(ids), pinned, play))
        self.every.append(every)

    def play_next(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None:
        self.calls.append(("play_next", list(ids), pinned, None))
        self.every.append(every)

    def replace(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = 0,
        every: bool = False,
    ) -> None:
        self.calls.append(("replace", list(ids), pinned, play))
        self.every.append(every)

    def jump(
        self,
        ids: Sequence[int],
        play: int,
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> bool:
        if self.there != list(ids):
            return False
        self.calls.append(("jump", list(ids), pinned, play))
        self.every.append(every)
        return True

    def files(self) -> list[tuple[bytes, bool]]:
        return self.live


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
        # What's added to a saved playlist, by its menu.
        self.added: list[tuple[list[int], bool | Sequence[bool]]] = []
        self.services: Any = SimpleNamespace(
            library=service,
            actions=self.actions,
            add_to_playlist=lambda ids, pinned, every=False: self.added.append(
                (ids, pinned)
            ),
            select=self.selected.append,
            show_beside=self._show_beside,
        )
        # The module shown beside another one: the tree, made once.
        self.beside: TreeModule | None = None
        self.tree: TreeModule | None = None

    def _show_beside(self, other: str | None) -> "TreeModule | None":
        if other is not None and self.tree is None:
            from roquette.ui.modules.tree import create

            assert other == "tree"
            self.tree = create(self.services, self.ui)
            self.tree.collection_changed(self.collection)
        self.beside = self.tree if other is not None else None
        return self.beside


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
    if isinstance(tracks, DraggedLater | DraggedEntries):
        tracks = tracks.tracks()
    return cast(DraggedTracks | None, tracks), data.plain_text


def tree_drag(module: "TreeModule", row: int) -> slint.DataTransfer:
    """A tree row's drag data, with its text as the view has it."""
    if module.tree is None or not 0 <= row < len(module.tree):
        return module._drag_data(row, "", "")
    text = module.tree.row(row)
    return module._drag_data(row, text.title, text.detail)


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
        module._menu(6, "add-to-playlist")
        module._menu(99, "append")
        # The releases are pinned, the singletons aren't.
        pinned = (True,) * 8 + (False,)
        assert setup.actions.calls == [
            ("append-if-stopped", floyd, pinned, 0),
            ("append", floyd, pinned, None),
            ("play_next", floyd, pinned, None),
            ("replace", floyd, pinned, 0),
        ]
        assert setup.added == [(floyd, pinned)]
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


def test_the_tree_stays_put_when_the_library_changes(library: Library) -> None:
    from roquette.ui.modules.tree import TreeModule

    async def main(setup: Setup) -> None:
        module = TreeModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        module._select(0)
        assert not module.view.held
        # Slint's list goes to the top if all its rows are removed.
        removed: list[tuple[int, int]] = []
        cast(Any, module.model).notify_row_removed = lambda s, c: removed.append((s, c))
        module.collection_changed(await setup.service.collection())
        assert (removed, module.view.held) == ([], True)
        module._navigate("down", 10)
        assert not module.view.held
        # What a search found, too, but not another search.
        module._search("title:wish")
        await module.search.wait()
        assert removed and not module.view.held
        removed.clear()
        module.collection_changed(await setup.service.collection())
        await module.search.wait()
        assert (removed, module.view.held) == ([], True)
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
