# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Tree module: the collection by artist, release, medium and track
(`roquette.modules.tree`), searched with a beets query, in
`tree_module.slint`. Separators with the artists' letters are rows the
view shows but that can't be selected, added or dragged.

A double-click (or Return) adds what the row is to the live playlist
and plays it if nothing plays; the context menu appends, plays next or
replaces; a row dragged to the playlist is appended. A release, a
medium or an artist's releases are pinned to their versions, a track on
its own or the singletons aren't (docs/PLAN.md, "Recording versions").
"""

import sqlite3
from array import array
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import slint

from roquette.covers import CoverLoader, ImageCache, Pixels
from roquette.library.query import QueryError
from roquette.library.search import Search
from roquette.library.service import Collection
from roquette.modules.host import Context, Module, Services
from roquette.modules.tree import Key, Kind, Tree, ViewRows, positions_of
from roquette.threads import Inbox
from roquette.ui.models import LazyModel, RowData
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi


def create(services: Services, ui: ModuleUi) -> "TreeModule":
    return TreeModule(services, ui)


# The decoded covers of releases' rows kept, in bytes, at 1× (40 px):
# about 870 covers, the dev library's. At 2× (80 px) four times as much,
# so that as many fit.
COVER_CACHE_BYTES = 4 << 20


class TreeModel(LazyModel):
    """The view's rows of the tree's (`ViewRows`: a release's row is two);
    a release's cover is loaded when its row is shown, on a worker made
    once the first one is, and kept in a cache bounded by its size in
    bytes."""

    def __init__(
        self,
        size: int = 40,
        thumbnails: Path | None = None,
        inbox: Inbox | None = None,
        cache_bytes: int = COVER_CACHE_BYTES,
    ) -> None:
        super().__init__()
        self.tree: Tree | None = None
        self.rows = ViewRows()
        self._size = size
        self._thumbnails = thumbnails
        self._inbox = inbox
        self._loader: CoverLoader[int] | None = None
        self._cache: ImageCache[int, slint.Image] = ImageCache(cache_bytes)
        # Releases whose cover can't be read.
        self._missing: set[int] = set()
        self._empty = slint.Image()
        self.loaded = 0

    def set_tree(self, tree: Tree) -> None:
        self.tree = tree
        self.reset_rows()

    def reset_rows(self) -> None:
        """All the tree's rows changed."""
        assert self.tree is not None
        self.rows = ViewRows(self.tree.kinds)
        self.reset(len(self.rows))

    def tree_changed(self, changes: Iterable[tuple[int, int]]) -> None:
        """The tree's rows from `start` on were inserted (`count`), or
        removed (if negative), in turn: the view's are."""
        assert self.tree is not None
        before = self.rows
        self.rows = ViewRows(self.tree.kinds)
        for start, count in changes:
            if count > 0:
                rows = self.rows
                self.rows_changed(
                    rows.view_row(start),
                    rows.starts[start + count] - rows.starts[start],
                )
            elif count < 0:
                end = before.starts[start - count]
                self.rows_changed(before.view_row(start), before.view_row(start) - end)

    def row_changed(self, row: int) -> None:
        """The tree's `row` changed: its view's rows."""
        if 0 <= row < len(self.rows.starts) - 1:
            for view_row in self.rows.view_rows(row):
                if view_row < self._count:
                    self.notify_row_changed(view_row)

    def tree_row(self, view_row: int) -> int:
        return self.rows.tree_row(view_row)[0]

    def view_row(self, row: int) -> int:
        return self.rows.view_row(row)

    @property
    def cached(self) -> tuple[int, int]:
        """How many covers are cached, and their size in bytes."""
        return len(self._cache), self._cache.bytes

    def row_data(self, view_row: int) -> RowData | None:
        tree = self.tree
        row, part = self.rows.tree_row(view_row)
        if tree is None or not 0 <= row < len(tree):
            return None
        data: RowData = tree.row(row)._asdict()
        data["part"] = part
        data["stripe"] = row % 2 == 1
        cover, has_cover = self._empty, False
        found = tree.cover(row)
        if found is not None:
            album_id, path = found
            image = self._cache.get(album_id)
            if image is not None:
                cover, has_cover = image, True
            elif path is not None and album_id not in self._missing:
                # The placeholder's frame until it's loaded.
                has_cover = True
                tree.wait_for_cover(row, album_id)
                self._request(album_id, path)
        data["cover"] = cover
        data["has-cover"] = has_cover
        return data

    def drop_covers(self) -> None:
        self._cache.clear()
        self._missing.clear()
        if self._loader is not None:
            self._loader.cancel_all()

    def close(self) -> None:
        if self._loader is not None:
            self._loader.close()
            self._loader = None
        self._cache.clear()

    def _request(self, album_id: int, path: Path) -> None:
        if self._inbox is None:
            return
        if self._loader is None:
            inbox = self._inbox

            def deliver(album_id: int, pixels: Pixels | None) -> None:
                inbox.post(self._loaded, album_id, pixels)

            self._loader = CoverLoader(self._size, self._thumbnails, deliver)
        self._loader.request(album_id, path)

    def _loaded(self, album_id: int, pixels: Pixels | None) -> None:
        if pixels is None:
            self._missing.add(album_id)
        else:
            shape = (pixels.height, pixels.width, 3)
            image = slint.Image.load_from_array(
                memoryview(pixels.data).cast("B", shape)
            )
            self._cache.put(album_id, image, len(pixels.data))
            self.loaded += 1
        if self.tree is not None:
            self.tree.covers_loaded([album_id])

    def rows_loaded(self, rows: list[int]) -> None:
        """The text (or the cover) of the tree's rows shown without it has
        arrived."""
        for row in rows:
            self.row_changed(row)


# What a search found: the positions of its tracks in the index of the
# collection it ran on, or None for the whole collection.
type Found = tuple[Collection, array[int] | None]


class TreeModule(Module):
    def __init__(self, services: Services, ui: ModuleUi) -> None:
        super().__init__(services)
        self.ui = ui
        self.view: Any = ui.window.TreeModule
        window = ui.window
        scale = window.scale_factor
        size = round(window.Theme.tree_cover_size * scale)
        cache = round(COVER_CACHE_BYTES * max(1.0, scale) ** 2)
        self.model = TreeModel(size, ui.thumbnails, ui.inbox, cache)
        # Given to Slint empty, then filled (see LazyModel).
        self.view.rows = self.model
        self.tree: Tree | None = None
        self.collection: Collection | None = None
        self.search: Search[Found] = Search(self._run, self._found, self._failed)
        # The text of the search shown.
        self._shown_text = ""
        # The context of the row selected the modules were told last.
        self._context: Context | None = None
        # The view's rows are the model's, the methods' the tree's.
        tree_row = self.model.tree_row
        v = self.view
        v.search = self._search
        v.select = lambda row: self._select(tree_row(row))
        v.toggle = lambda row: self._toggle(tree_row(row))
        v.activate = lambda row: self._activate(tree_row(row))
        v.navigate = self._navigate
        v.menu = lambda row, action: self._menu(tree_row(row), action)
        v.drag_data = lambda row, title, detail: self._drag_data(
            tree_row(row), title, detail
        )

    def collection_changed(self, collection: Collection) -> None:
        """The rows show their text from before until it's read again; a
        search shown runs again."""
        self.collection = collection
        if self.tree is None:
            self.tree = Tree(
                collection, self.services.library, self.model.rows_loaded, self.ui.scale
            )
            # As the view shows it.
            self.tree.release_height = 2.0
            self.model.set_tree(self.tree)
            # The text of the view made before, if any.
            if self.view.query:
                self._search(self.view.query)
            return
        tree = self.tree
        searching = tree.searching
        tree.collection_changed(collection)
        if searching and self.search.text:
            self.search.cancel()
            self.search.set_text(self.search.text)
        else:
            self._show()

    def drop_caches(self) -> None:
        if self.tree is not None:
            self.tree.drop_text()
        self.model.drop_covers()

    def close(self) -> None:
        self.search.cancel()
        self.model.close()
        if self.tree is not None:
            self.tree.close()

    def prepare_autoscroll(self) -> None:
        """The autoscroll measurement scrolls through the whole tree."""
        if self.tree is not None:
            self.tree.expand_all()
            self._show()

    def measurements(self) -> str:
        tree = self.tree
        if tree is None:
            return ""
        texts = (tree.releases, tree.media, tree.tracks)
        now = sum(t.reads_now for t in texts)
        reads = sum(t.reads for t in texts)
        count, size = self.model.cached
        return (
            f"tree rows read: {tree.reads} ({tree.empty} empty) of {len(tree)},"
            f" text reads: {now} right away, {reads} through the reader,"
            f" covers loaded: {self.model.loaded}, cached: {count}"
            f" ({size / 2**20:.1f} MiB)"
        )

    # Searching

    def _search(self, text: str) -> None:
        if self.tree is not None:
            self.search.set_text(text)

    async def _run(self, text: str, stop: Callable[[], bool]) -> Found:
        collection = self.collection
        assert collection is not None
        if not text:
            return collection, None
        try:
            ids = await self.services.library.query(text, stop)
        except sqlite3.Error as error:
            # Shown as the search's error; the last results stay.
            raise QueryError(f"the library can't be searched: {error}") from error
        # The library may have changed meanwhile: the index the ids are
        # found in is the one of the collection now.
        collection = self.collection
        assert collection is not None
        return collection, positions_of(collection, ids)

    def _found(self, text: str, found: Found) -> None:
        tree = self.tree
        if tree is None:
            return
        collection, positions = found
        again = positions is not None and tree.searching and text == self._shown_text
        self._shown_text = text
        tree.show(collection, positions, again=again)
        if positions is None:
            self.view.status = ""
        elif not len(positions):
            self.view.status = "Nothing found"
        else:
            count = len(positions) * self.ui.scale
            self.view.status = f"{count:,} track{'' if count == 1 else 's'} found"
        self.view.failed = False
        self._show()

    def _failed(self, text: str, message: str) -> None:
        """The query doesn't parse (yet): the last results stay."""
        self.view.status = message
        self.view.failed = True

    # The rows

    def _show(self) -> None:
        """All the rows changed: the row selected is shown."""
        assert self.tree is not None
        self.model.reset_rows()
        self._show_current()
        self.view.reveal += 1
        self._selected(again=False)

    def _show_current(self) -> None:
        """The row selected, as the view's row."""
        tree = self.tree
        assert tree is not None
        self.view.current = self.model.view_row(tree.current)

    def _changed(self, row: int, change: tuple[int, int] | None) -> None:
        if change is not None:
            self.model.row_changed(row)
            self.model.tree_changed([change])
        assert self.tree is not None
        self._show_current()

    def _expand_within(self, row: int) -> None:
        """Expand all within a row; the rows before it stay as they are."""
        tree = self.tree
        if tree is None or not 0 <= row < len(tree):
            return
        before = tree.current
        changes = tree.expand_within(row)
        self.model.row_changed(row)
        self.model.tree_changed(changes)
        self._show_current()
        if tree.current != before:
            self._selected()

    def _select(self, row: int) -> None:
        if not self._is_row(row):
            return
        assert self.tree is not None
        self.tree.current = row
        self._show_current()
        self._selected()

    def _selected(self, *, again: bool = True) -> None:
        """The selection is the context of the modules that follow it;
        none once the row selected is gone. Unless the user selected it
        (`again`: it's the context again, whatever another module's
        selection was meanwhile), only if it changed."""
        tree = self.tree
        context = None
        if tree is not None and 0 <= tree.current < len(tree):
            context = tree.context(tree.current)
        if again or context != self._context:
            self._context = context
            self.services.select(context)

    def _toggle(self, row: int) -> None:
        if self.tree is None or not 0 <= row < len(self.tree):
            return
        self._changed(row, self.tree.toggle(row))

    def _navigate(self, key: str, page: int) -> None:
        tree = self.tree
        if tree is None:
            return
        if key == "expand-all":
            self._expand_within(tree.current)
            return
        before = tree.current
        row, change = tree.navigate(key, page)
        self._changed(row, change)
        if row != before:
            self._selected()

    def _activate(self, row: int) -> None:
        """Add the row's tracks and play them if nothing plays."""
        tracks = self._tracks(row)
        if tracks is not None:
            ids, pinned = tracks
            self.services.actions.append(ids, pinned=pinned, play=0, if_stopped=True)

    def _menu(self, row: int, action: str) -> None:
        tree = self.tree
        if tree is None:
            return
        if action == "collapse-all":
            tree.collapse_all()
            self._show()
            return
        if action == "expand-all":
            self._expand_within(row)
            return
        tracks = self._tracks(row)
        if tracks is None:
            return
        ids, pinned = tracks
        actions = self.services.actions
        if action == "play-next":
            actions.play_next(ids, pinned=pinned)
        elif action == "replace":
            actions.replace(ids, pinned=pinned)
        else:
            actions.append(ids, pinned=pinned)

    def _is_row(self, row: int) -> bool:
        """Whether it's a row to select or add: not a separator."""
        tree = self.tree
        return (
            tree is not None
            and 0 <= row < len(tree)
            and tree.kind(row) is not Kind.SEPARATOR
        )

    def _tracks(self, row: int) -> tuple[list[int], bool | tuple[bool, ...]] | None:
        if not self._is_row(row):
            return None
        assert self.tree is not None
        return self.tree.tracks_of(row)

    def _drag_data(self, row: int, title: str, detail: str) -> slint.DataTransfer:
        """What dragging the row carries, made for every row shown (with
        the row's `title` and `detail`, as shown): its tracks are looked
        up only once it's dropped."""
        data = slint.DataTransfer()
        tree = self.tree
        if tree is not None and self._is_row(row):
            key = tree.key(row)
            data.user_data = DraggedLater(lambda: self._dragged(key))
            data.plain_text = _plain_text(tree, row, title, detail)
        return data

    def _dragged(self, key: Key) -> DraggedTracks | None:
        """The tracks of the row dragged, if it's still shown."""
        tree = self.tree
        row = tree.row_of(key) if tree is not None else -1
        tracks = self._tracks(row)
        if tracks is None:
            return None
        ids, pinned = tracks
        return DraggedTracks(tuple(ids), pinned)


def _plain_text(tree: Tree, row: int, title: str, detail: str) -> str:
    """What a row dragged elsewhere is as text: "artist – title"."""
    kind = tree.kind(row)
    if kind is Kind.ARTIST:
        return title
    artist = detail if kind is Kind.TRACK and detail else tree.context(row).artist
    return f"{artist or ''} – {title}"
