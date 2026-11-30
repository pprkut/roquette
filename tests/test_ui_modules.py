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


# Tracks


def test_selecting_and_playing_a_track(library: Library) -> None:
    from roquette.ui.modules.tracks import TracksModule

    async def main(setup: Setup) -> None:
        module = TracksModule(setup.services, setup.ui)
        module._sort(1)
        module._select(0)
        module._navigate("down", 10)
        module._menu(0, "append")
        assert dragged(module._drag_data(0)) == (None, None)
        assert module.measurements() == (
            "track rows read: 0 (0 empty), text reads: 0 right away,"
            " 0 through the reader"
        )
        module.collection_changed(setup.collection)
        collection = setup.collection
        ids = collection.index.tracks.ids
        come_together = library.items["Come Together"]
        row = list(ids).index(come_together)
        module._select(row)
        assert module.view.current == row
        position = collection.position(come_together)
        assert position is not None
        album = collection.index.tracks.album_ids[position]
        assert setup.selected == [
            Context(
                track=come_together,
                release=album,
                artist=collection.album_artist(position),
            )
        ]
        module._navigate("home", 10)
        assert module.view.current == 0
        assert setup.selected[-1] is not None
        assert setup.selected[-1].track == ids[0]
        module._selected(-1)
        assert len(setup.selected) == 2
        module._activate(-1)
        module._menu(-1, "append")
        assert setup.actions.calls == []
        module._activate(row)
        assert setup.actions.calls == [("append-if-stopped", [come_together], False, 0)]
        module._menu(row, "play-next")
        module._menu(row, "append")
        assert setup.actions.calls[1:] == [
            ("play_next", [come_together], False, None),
            ("append", [come_together], False, None),
        ]
        module.model.row_data(row)
        dragged_tracks, text = dragged(module._drag_data(row))
        assert dragged_tracks == DraggedTracks((come_together,))
        assert text == "The Beatles – Come Together"
        assert module.measurements().startswith("track rows read: 1 (0 empty)")
        module.drop_caches()
        assert module.tracks is not None
        assert len(module.tracks.text) == 0
        module.close()

    run(main)


def test_a_singleton_is_selected_without_a_release(library: Library) -> None:
    from roquette.ui.modules.tracks import TracksModule

    async def main(setup: Setup) -> None:
        module = TracksModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        singleton = next(
            i
            for i in setup.collection.index.tracks.ids
            if not setup.collection.index.tracks.album_ids[
                setup.collection.position(i) or 0
            ]
        )
        module._select(list(setup.collection.index.tracks.ids).index(singleton))
        [context] = setup.selected
        assert context is not None
        assert (context.track, context.release) == (singleton, None)
        # A track the rows have that the collection doesn't (deleted
        # meanwhile) is selected alone.
        tracks = module.tracks
        assert tracks is not None
        tracks.sort(1)
        tracks.set_ids(array("q", [9999]))
        module._select(0)
        assert setup.selected[-1] == Context(track=9999)
        module.close()

    run(main)


def test_the_tracks_sorted_stay_sorted_when_the_library_changes(
    library: Library,
) -> None:
    from roquette.ui.modules.tracks import TracksModule

    async def main(setup: Setup) -> None:
        module = TracksModule(setup.services, setup.ui)
        module.collection_changed(setup.collection)
        tracks = module.tracks
        assert tracks is not None
        module._sort(1)
        await until(lambda: tracks.order == (1, True))
        titles = [t.title for t in (tracks.track(r) for r in range(5)) if t]
        by_title = sorted(library.items)
        module.collection_changed(await setup.service.collection())
        # Sorted again through the library, not shown in its order.
        assert tracks.order == (1, True)
        await until(lambda: not module._tasks)
        first = [tracks.id(r) for r in range(len(by_title))]
        assert first == [library.items[name] for name in by_title]
        assert titles == by_title[: len(titles)]
        # A row selected while sorted is found in the index.
        module._select(0)
        assert setup.selected[-1] is not None
        assert setup.selected[-1].track == library.items[by_title[0]]
        # A later sort wins over one still running.
        module._sort(2)
        module._sort(1)
        await until(lambda: not module._tasks)
        assert tracks.order == (1, True)
        # Back to the library's order, which needs no query.
        module._sort(0)
        await until(lambda: tracks.order == (0, True))
        assert [tracks.id(r) for r in range(3)] == list(
            setup.collection.index.tracks.ids[:3]
        )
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
        assert model.row_count() == 4
        rows = [model.row_data(r) for r in range(4)]
        assert [r["title"] for r in rows if r] == [
            "Aphex Twin",
            "The Beatles",
            "Pink Floyd",
            "Various Artists",
        ]
        assert model.row_data(4) is None
        changed: list[int] = []
        added: list[tuple[int, int]] = []
        removed: list[tuple[int, int]] = []
        cast(Any, model).notify_row_changed = changed.append
        cast(Any, model).notify_row_added = lambda s, c: added.append((s, c))
        cast(Any, model).notify_row_removed = lambda s, c: removed.append((s, c))
        module._toggle(2)
        assert (changed, added, model.row_count()) == ([2], [(3, 4)], 8)
        model.rows_loaded([1, 99])
        assert changed == [2, 1]
        assert setup.selected == []
        module._select(2)
        assert module.view.current == 2
        assert setup.selected == [Context(artist="Pink Floyd")]
        module._navigate("down", 10)
        wish = library.albums[("Wish You Were Here", "album")]
        assert setup.selected[-1] == Context(release=wish, artist="Pink Floyd")
        module._navigate("left", 10)
        module._navigate("left", 10)
        assert removed == [(3, 4)]
        assert module.view.current == 2
        # Without a move, the selection is the same.
        module._navigate("left", 10)
        assert len(setup.selected) == 3
        items = library.items
        floyd = [
            items[name]
            for name in (
                "Have a Cigar",
                "Wish You Were Here (album)",
                "Wish You Were Here (single)",
                "In the Flesh?",
                "The Thin Ice",
                "Hey You",
                "Is There Anybody Out There?",
                "Echoes (live)",
            )
        ]
        module._activate(2)
        module._menu(2, "append")
        module._menu(2, "play-next")
        module._menu(2, "replace")
        module._activate(-1)
        module._menu(9, "append")
        # The releases are pinned, the singletons aren't.
        pinned = (True,) * 7 + (False,)
        assert setup.actions.calls == [
            ("append-if-stopped", floyd, pinned, 0),
            ("append", floyd, pinned, None),
            ("play_next", floyd, pinned, None),
            ("replace", floyd, pinned, 0),
        ]
        assert dragged(tree_drag(module, 2)) == (
            DraggedTracks(tuple(floyd), pinned),
            "Pink Floyd",
        )
        assert module.tree is not None
        reads = module.tree.reads
        various_drag = module._drag_data(3, "Various Artists", "")
        # Made without reading the row.
        assert module.tree.reads == reads
        reveal = module.view.reveal
        module._menu(2, "expand-all")
        assert model.row_count() == 4 + 4 + 2 + 1 + 2 + 4 + 1
        # The rows after the artist are inserted, the rest stay.
        assert added[-1] == (3, 14)
        assert module.view.reveal == reveal
        echoes = model.row_count() - 2
        echoes_drag = tree_drag(module, echoes)
        assert dragged(echoes_drag) == (
            DraggedTracks((items["Echoes (live)"],), False),
            "Pink Floyd – Echoes (live)",
        )
        # The tracks are those of what the row is, wherever it is now.
        hits = (items["Wish You Were Here (hits)"], items["Windowlicker"])
        assert dragged(various_drag)[0] == DraggedTracks(hits, True)
        module._select(echoes)
        module._menu(2, "collapse-all")
        assert model.row_count() == 4
        # The artist the track is in is selected, and shown.
        assert module.view.current == 2
        assert setup.selected[-1] == Context(artist="Pink Floyd")
        assert module.view.reveal == reveal + 1
        # Not shown any more: nothing.
        assert dragged(echoes_drag)[0] is None
        module._menu(9, "expand-all")
        module._select(3)
        module._navigate("expand-all", 10)
        various = 3
        assert module.tree is not None
        assert module.tree.row(various + 2).title == "Wish You Were Here (hits)"
        assert dragged(tree_drag(module, various + 2))[1] == (
            "Pink Floyd – Wish You Were Here (hits)"
        )
        assert dragged(tree_drag(module, various + 1))[1] == "Various Artists – Hits"
        module._select(99)
        module.tree.current = -1
        module._navigate("expand-all", 10)
        module.prepare_autoscroll()
        assert model.row_count() == 4 + 7 + 2 + len(items)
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
        assert module.model.row_count() == 8
        # One that doesn't parse keeps what was found.
        module._search('"wish')
        await module.search.wait()
        assert view.failed
        assert view.status
        assert module.model.row_count() == 8
        module._search("title:hey")
        await module.search.wait()
        assert (view.status, view.failed) == ("1 track found", False)
        # The artist, the release, the medium, the track.
        assert module.model.row_count() == 4
        module._search("title:nothing")
        await module.search.wait()
        assert (view.status, module.model.row_count()) == ("Nothing found", 0)
        module._search("title:hey")
        await module.search.wait()
        # Collapsed; the library changes, the search runs again and stays
        # collapsed.
        assert module.tree is not None
        module._toggle(0)
        assert module.model.row_count() == 1
        module.collection_changed(await setup.service.collection())
        await module.search.wait()
        assert module.model.row_count() == 1
        assert module.tree.outline.collection is module.collection
        module._search("")
        await module.search.wait()
        assert (view.status, module.model.row_count()) == ("", 4)
        module.collection_changed(await setup.service.collection())
        assert module.model.row_count() == 4
        # A search that doesn't find the row selected: nothing is selected.
        module._select(0)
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
