# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Tracks and Covers modules' UI code on the test library, through
the library service, with a stand-in for the Slint window."""

import asyncio
from array import array
from collections.abc import Awaitable, Callable, Sequence
from types import SimpleNamespace
from typing import Any, cast

import beets.library
import slint
from PIL import Image

from roquette.library.config import read_config
from roquette.library.service import Collection, LibraryService
from roquette.measure import Stopwatch
from roquette.modules.host import Context
from roquette.threads import Inbox
from roquette.ui.modules import DraggedTracks, ModuleUi
from tests.conftest import Library
from tests.test_ui import stub_window


class Actions:
    """What the modules ask of the live playlist."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[int], bool, int | None]] = []

    def append(
        self,
        ids: Sequence[int],
        *,
        pinned: bool = False,
        play: int | None = None,
        if_stopped: bool = False,
    ) -> None:
        # Shown as "append-if-stopped" when it plays only then.
        how = "append-if-stopped" if if_stopped else "append"
        self.calls.append((how, list(ids), pinned, play))

    def play_next(self, ids: Sequence[int], *, pinned: bool = False) -> None:
        self.calls.append(("play_next", list(ids), pinned, None))

    def replace(
        self, ids: Sequence[int], *, pinned: bool = False, play: int | None = 0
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
    return cast(DraggedTracks | None, data.user_data), data.plain_text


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
        assert setup.actions.calls == [("append", tracks, True, 0)]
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
        release = collection.release_of_track(come_together)
        assert setup.actions.calls == [
            ("append", release, True, release.index(come_together))
        ]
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
