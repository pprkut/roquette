# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Covers module: every release of the library with its cover
(`roquette.modules.covers`), in `covers_module.slint`.

Imported when the module is first shown, and with it Pillow.
"""

import asyncio
from pathlib import Path
from typing import Any

import slint

from roquette.covers import CoverLoader, ImageCache, Pixels
from roquette.library.service import Collection
from roquette.modules.covers import CoverGrid, cover_text
from roquette.modules.host import Context, Module, Services
from roquette.threads import Inbox
from roquette.ui.models import LazyModel, RowData
from roquette.ui.modules import DraggedTracks, ModuleUi


def create(services: Services, ui: ModuleUi) -> "CoversModule":
    return CoversModule(services, ui)


class CoverModel(LazyModel):
    """The cover grid's rows of `columns` cells; covers are loaded when a
    row is shown.

    The decoded covers are kept in a cache bounded by its size in bytes;
    a cell that scrolls back into view after its cover was evicted loads
    it again.
    """

    def __init__(
        self,
        grid: CoverGrid,
        size: int,
        thumbnails: Path | None,
        cache_bytes: int,
        inbox: Inbox,
    ) -> None:
        super().__init__()
        self.grid = grid
        self.columns = 1
        self._cache: ImageCache[int, slint.Image] = ImageCache(cache_bytes)
        self._missing: set[int] = set()
        self._empty = slint.Image()

        def deliver(index: int, pixels: Pixels | None) -> None:
            inbox.post(self._loaded, index, pixels)

        self._loader: CoverLoader[int] = CoverLoader(size, thumbnails, deliver)
        self.loaded = 0
        self.reads = 0
        # Rows with newly loaded covers, updated together.
        self._changed_rows: set[int] = set()

    @property
    def cached(self) -> tuple[int, int]:
        """How many covers are cached, and their size in bytes."""
        return len(self._cache), self._cache.bytes

    def set_cells_shown(self, cells: int) -> None:
        """At most `cells` cells are on screen at once."""
        self._loader.set_max_pending(max(64, cells))

    def set_columns(self, columns: int) -> None:
        self.columns = max(1, columns)
        self.reset(-(-len(self.grid) // self.columns))

    def cancel_loading(self) -> None:
        self._loader.cancel_all()

    def close(self) -> None:
        self._loader.close()
        self._cache.clear()

    def row_data(self, row: int) -> RowData | None:
        first = row * self.columns
        if not 0 <= first < len(self.grid):
            return None
        last = min(first + self.columns, len(self.grid))
        # Arrays in structs must be models: a list fails to convert (and
        # Slint only prints the error).
        cells = slint.ListModel([self._cell(i) for i in range(first, last)])
        return {"first": first, "cells": cells}

    def cells_loaded(self, cells: list[int]) -> None:
        """The text of cells shown empty has arrived."""
        for row in sorted({cell // self.columns for cell in cells}):
            if row < self._count:
                self.notify_row_changed(row)

    def _cell(self, index: int) -> RowData:
        self.reads += 1
        release = self.grid.release(index)
        if release is None:
            # Shown as a cover that is loading, until the text arrives.
            return {
                "title": "",
                "artist": "",
                "year": "",
                "cover": self._empty,
                "has-cover": True,
            }
        title, artist, year = cover_text(release)
        cover = self._cache.get(index)
        has_cover = index not in self._missing
        if cover is None:
            if release.cover is None:
                has_cover = False
                self._missing.add(index)
            elif has_cover:
                self._loader.request(index, release.cover)
        return {
            "title": title,
            "artist": artist,
            "year": year,
            "cover": cover or self._empty,
            "has-cover": has_cover,
        }

    def _loaded(self, index: int, pixels: Pixels | None) -> None:
        if pixels is None:
            self._missing.add(index)
        else:
            shape = (pixels.height, pixels.width, 3)
            image = slint.Image.load_from_array(
                memoryview(pixels.data).cast("B", shape)
            )
            self._cache.put(index, image, len(pixels.data))
            self.loaded += 1
        if not self._changed_rows:
            asyncio.get_running_loop().call_soon(self._update_rows)
        self._changed_rows.add(index // self.columns)

    def _update_rows(self) -> None:
        for row in sorted(self._changed_rows):
            if row < self._count:
                self.notify_row_changed(row)
        self._changed_rows.clear()


class CoversModule(Module):
    """The decoded covers are kept while the module is shown, and for a
    while after (`roquette.modules.host.DROP_AFTER`)."""

    def __init__(self, services: Services, ui: ModuleUi) -> None:
        super().__init__(services)
        self.ui = ui
        self.view: Any = ui.window.CoversModule
        self.grid: CoverGrid | None = None
        self.model: CoverModel | None = None
        v = self.view
        # As the view has them, if it was made first.
        self._columns = v.columns
        self._cells_shown = v.cells_shown
        v.columns_changed = self._columns_changed
        v.cells_shown_changed = self._cells_shown_changed
        v.select = self._select
        v.activate = self._activate
        v.navigate = self._navigate
        v.drag_data = self._drag_data
        self.collection: Collection | None = None

    def collection_changed(self, collection: Collection) -> None:
        """The cells show their text from before until it's read again;
        the covers stay if the releases are the same."""
        self.collection = collection
        ids = collection.index.releases.ids
        if self.grid is None:
            library = self.services.library
            self.grid = CoverGrid(
                ids,
                library.release_text,
                self._cells_loaded,
                self.ui.scale,
                library.release_text_now,
            )
            return
        grid = self.grid
        grid.text.refresh()
        if grid.ids != ids:
            grid.set_ids(ids)
            self.view.current = -1
            # Covers are cached by cell. The host calls this on the module
            # shown, and calls `shown` again only when it's shown anew:
            # a model there was is made again now.
            had_model = self.model is not None
            self._drop_model()
            if had_model:
                self.shown()
        elif self.model is not None:
            self.model.reset(self.model.row_count())

    def shown(self) -> None:
        if self.model is None and self.grid is not None:
            window = self.ui.window
            size = round(window.Theme.cover_size * window.scale_factor)
            self.model = CoverModel(
                self.grid,
                size,
                self.ui.thumbnails,
                self.ui.cover_cache_bytes,
                self.ui.inbox,
            )
            # Given to Slint empty, then filled (see LazyModel).
            self.view.rows = self.model
            self.model.set_cells_shown(self._cells_shown)
            self.model.set_columns(self._columns)

    def hidden(self) -> None:
        # Covers that were waiting to load aren't shown any more.
        if self.model is not None:
            self.model.cancel_loading()

    def drop_caches(self) -> None:
        self._drop_model()
        if self.grid is not None:
            self.grid.text.clear()

    def close(self) -> None:
        if self.grid is not None:
            self.grid.close()
        if self.model is not None:
            self.model.close()

    def measurements(self) -> str:
        if self.model is None:
            return ""
        count, size = self.model.cached
        return (
            f"cover cells read: {self.model.reads},"
            f" covers loaded: {self.model.loaded}, cached: {count}"
            f" ({size / 2**20:.1f} MiB)"
        )

    def _drop_model(self) -> None:
        if self.model is not None:
            self.model.close()
            self.model = None
            self.view.rows = slint.ListModel([])

    def _cells_loaded(self, cells: list[int]) -> None:
        if self.model is not None:
            self.model.cells_loaded(cells)

    def _columns_changed(self, columns: int) -> None:
        self._columns = columns
        if self.model is not None and columns != self.model.columns:
            self.model.set_columns(columns)

    def _cells_shown_changed(self, cells: int) -> None:
        self._cells_shown = cells
        if self.model is not None:
            self.model.set_cells_shown(cells)

    def _select(self, index: int) -> None:
        if self.grid is not None:
            self.grid.current = index
            self.view.current = index
            self._selected(index)

    def _selected(self, index: int) -> None:
        """The selection is the context of the modules that follow it."""
        if self.grid is None or index < 0:
            return
        release = self.grid.release(index)
        self.services.select(
            Context(
                release=self.grid.id(index),
                artist=(release.albumartist or None) if release is not None else None,
            )
        )

    def _activate(self, index: int) -> None:
        """Add the release to the playlist; play it if nothing plays."""
        if self.grid is not None and index >= 0:
            self.services.actions.append(
                self._tracks(index), pinned=True, play=0, if_stopped=True
            )

    def _navigate(self, key: str, columns: int) -> None:
        if self.grid is not None and len(self.grid):
            index = self.grid.navigate(key, columns)
            self.view.current = index
            self._selected(index)

    def _drag_data(self, index: int) -> slint.DataTransfer:
        data = slint.DataTransfer()
        if self.grid is not None:
            data.user_data = DraggedTracks(tuple(self._tracks(index)), True)
            release = self.grid.release(index)
            if release is not None:
                data.plain_text = f"{release.albumartist} – {release.title}"
        return data

    def _tracks(self, index: int) -> list[int]:
        if self.grid is None or self.collection is None:
            return []
        return self.collection.album_tracks(self.grid.id(index))
