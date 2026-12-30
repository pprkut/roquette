# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Browse module: the collection's artists and releases as grids of
covers, and a page for each (`roquette.modules.browse`), in
`browse_module.slint`.

A click (or Return) opens a cell's page, one on an artist's name below
a release's cover that artist's; a cell's context menu
appends, plays next or replaces, and a cell dragged to the playlist is
appended, as the tree's rows. A release's tracks are the tree's rows too
(`roquette.ui.tree_rows`), in the global `ReleaseTracks`, and so are an
artist's recordings.

The grid's view has the rows on screen and the next ones, no others:
it's told of them as it scrolls. Their covers come from a cache that is
bounded by its size and let go of when the module has been hidden for a
while (`roquette.modules.host.DROP_AFTER`).
"""

import asyncio
import sqlite3
import sys
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Sequence
from typing import Any

import slint

from roquette.library.query import QueryError
from roquette.library.releases import ReleaseDetails, Section
from roquette.library.search import Search
from roquette.library.service import Collection
from roquette.modules.browse import (
    Browse,
    Found,
    Header,
    Kind,
    Page,
    release_header,
    singletons_header,
)
from roquette.modules.host import Context, Module, Services
from roquette.modules.tracklist import (
    Recordings,
    Tracklist,
    TracksLeft,
    recordings_outline,
    release_outline,
)
from roquette.ui.covers import ReleaseCovers
from roquette.ui.models import LazyModel, RowData
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi
from roquette.ui.tree_rows import TreeRows

# The decoded covers of releases' pages kept: a few, at 1× and 2×.
PAGE_COVERS_BYTES = 2 << 20


# How long until the library is read again when it can't be.
RETRY_SECONDS = 2.0


def _name(showing: Section | None) -> str:
    return "All Types" if showing is None else showing.title


def create(services: Services, ui: ModuleUi) -> "BrowseModule":
    return BrowseModule(services, ui)


class GridModel(LazyModel):
    """The rows of the grid that the view has: `window` of them."""

    def __init__(self, browse: Browse, covers: ReleaseCovers) -> None:
        super().__init__()
        self.browse = browse
        self.covers = covers
        self.window = range(0)
        # The cells of those rows, by row: each is changed on its own.
        self._cells: dict[int, slint.ListModel[RowData]] = {}
        # Cells made, for the measurements.
        self.reads = 0

    def show(self, y: float, height: float) -> None:
        """Another page, or other rows: all are made again."""
        self._cells.clear()
        self.window = range(0)
        self.reset(0)
        self.scroll(y, height)

    def clear(self) -> None:
        self._cells.clear()
        self.window = range(0)
        self.reset(0)

    def scroll(self, y: float, height: float) -> None:
        """The rows on screen from `y` on, and those within a row's
        height of them."""
        grid = self.browse.grid
        around = grid.cell_height
        rows = grid.rows_between(y - around, y + height + around)
        old = self.window
        if rows == old:
            return
        self.covers.set_shown(len(rows) * grid.columns)
        for row in old:
            if row not in rows:
                self._cells.pop(row, None)
        if rows.start >= old.stop or rows.stop <= old.start:
            self.window = rows
            self.reset(len(rows))
            return
        # The model is told of one change at a time, and has the rows of
        # each when it is.
        if rows.stop < old.stop:
            self.window = range(old.start, rows.stop)
            self.rows_changed(rows.stop - old.start, rows.stop - old.stop)
        if rows.start != old.start:
            self.window = range(rows.start, self.window.stop)
            self.rows_changed(0, old.start - rows.start)
        if rows.stop > old.stop:
            count = self._count
            self.window = rows
            self.rows_changed(count, rows.stop - old.stop)

    def row_data(self, row: int) -> RowData | None:
        if not 0 <= row < len(self.window):
            return None
        number = self.window[row]
        text = self.browse.row(number)
        cells = self._cells.get(number)
        if cells is None:
            # Arrays in structs must be models: a list fails to convert
            # (and Slint only prints the error).
            first = text.first
            cells = slint.ListModel(
                [self._cell(first + n) for n in range(len(text.cells))]
            )
            self._cells[number] = cells
        return {
            "y": text.y,
            "title": text.title,
            "total": f"{text.total:,}",
            "first": text.first,
            "cells": cells,
        }

    def cells_loaded(self, numbers: Iterable[int]) -> None:
        """The text or the cover of cells shown without it has arrived."""
        grid = self.browse.grid
        for number in numbers:
            if number >= grid.cells:
                continue
            row = grid.row_of(number)
            cells = self._cells.get(row)
            if cells is not None:
                cells[number - grid.firsts[row]] = self._cell(number)

    def _cell(self, number: int) -> RowData:
        self.reads += 1
        cell = self.browse.cell(number)
        cover = self.covers.none
        if cell.release and cell.read:
            cover = self.covers.get(cell.release, cell.cover)
            if cover.loading:
                self.browse.wait_for_cover([number], cell.release)
        return {
            "title": cell.title,
            "detail": cell.detail,
            "cover": cover.image,
            # Until the text arrives, as a cover that's loading.
            "has-cover": cover.has_cover or not cell.read,
            "links": slint.ListModel(
                [{"before": link.before, "name": link.name} for link in cell.links]
            ),
        }


class ReleaseRows(TreeRows):
    """The tracks of the page shown."""

    def __init__(self, services: Services, ui: ModuleUi, browse: Browse) -> None:
        super().__init__(services, ui, ui.window.ReleaseTracks)
        self._browse = browse
        self.hidden = False
        self.view.can_rate = services.library.writable
        self.view.rate = lambda row, rating: self._rate(
            self.model.tree_row(row), rating
        )

    def _rate(self, row: int, rating: int) -> None:
        """The stars of a track were clicked."""
        library = self.services.library
        if isinstance(self.tree, Tracklist) and library.writable:
            track = self.tree.track_id(row)
            if track is not None:
                library.rate([track], rating)

    def rated(self, ids: Iterable[int]) -> None:
        if isinstance(self.tree, Tracklist):
            for row in self.tree.rated(ids):
                self.model.row_changed(row)

    def show_again(self) -> None:
        """The library changed: the view stays where it is, whether that
        shows the row selected or not."""
        self.view.held = True
        self.model.update_rows()
        self._show_current()
        self._selected(again=False)

    def show(self, tracks: Tracklist, y: float) -> None:
        """Scrolled down to `y`, whether that shows the row selected or
        not."""
        if self.tree is not None and self.tree is not tracks:
            self.tree.close()
        self.set_tree(tracks)
        self._show()
        self.view.held = True
        self.view.content_y = -y

    def left(self) -> TracksLeft | None:
        if not isinstance(self.tree, Tracklist):
            return None
        return self.tree.left(max(0.0, -self.view.content_y))

    def _selected(self, *, again: bool = True) -> None:
        # What's read while another module is shown isn't the user's
        # selection.
        if not self.hidden:
            super()._selected(again=again)

    def _select(self, row: int) -> None:
        self.view.held = False
        super()._select(row)

    def _navigate(self, key: str, page: int) -> None:
        self.view.held = False
        super()._navigate(key, page)

    def clear(self) -> None:
        """No page of tracks is shown."""
        if self.tree is not None:
            self.tree.close()
            self.tree = None
            self.model.tree = None
            self.model.reset(0)
            self.model.covers.drop()

    def _context_now(self) -> Context | None:
        """The page is what's selected while none of its rows is."""
        browse = self._browse
        return super()._context_now() or browse.context(browse.page)


class BrowseModule(Module):
    def __init__(self, services: Services, ui: ModuleUi) -> None:
        super().__init__(services)
        self.ui = ui
        window = ui.window
        self.view: Any = window.BrowseModule
        library, theme, scale = services.library, window.Theme, window.scale_factor
        self.browse = Browse(
            library.release_text,
            self._cells_loaded,
            library.release_text_now,
            cell_height=theme.cover_cell_height,
            title_height=theme.shelf_title_height,
            scale=ui.scale,
        )
        self.model = GridModel(
            self.browse,
            ReleaseCovers(
                round(theme.cover_size * scale),
                ui.thumbnails,
                ui.inbox,
                ui.cover_cache_bytes,
                self.browse.cover_loaded,
            ),
        )
        # The covers of releases' pages, larger.
        self.page_covers = ReleaseCovers(
            round(theme.page_cover_size * scale),
            ui.thumbnails,
            ui.inbox,
            PAGE_COVERS_BYTES,
            self._page_cover_loaded,
            min_entries=1,
        )
        self.collection: Collection | None = None
        self.rows: ReleaseRows | None = None
        # The page whose tracks are shown, and its release's details.
        self._tracks_of: Page | None = None
        # The page was just opened: its tracks are shown as they were left,
        # or from the first on.
        self._arrived = False
        self._details: ReleaseDetails | None = None
        self.search: Search[Found | None] = Search(self._run, self._found, self._failed)
        # The filter's error, shown instead of how much the page has.
        self._error = ""
        self._tasks: set[asyncio.Task[None]] = set()
        # The one reading an artist's recordings.
        self._reading: asyncio.Task[None] | None = None
        # Hidden, with the covers the rows waited for cancelled; and with
        # nothing kept: the model has no rows until it's shown again.
        self._hidden = self._dropped = False
        # What `_offer` gave the view.
        self._offered: dict[str, list[str]] = {}

        v = self.view
        # Given to Slint empty, then filled (see LazyModel).
        v.rows = self.model
        self.browse.set_columns(v.columns)
        v.show_top = lambda page: self._show_top(Kind(page))
        v.show_recordings = self._show_recordings
        v.back = self._back
        v.search = self._search
        v.sort_selected = self._sort_selected
        v.type_selected = self._type_selected
        v.scrolled = self._scrolled
        v.resized = self._resized
        v.select = self._select
        v.activate = self._activate
        v.activate_link = self._activate_link
        v.navigate = self._navigate
        v.menu = self._menu
        v.drag_data = self._drag_data
        v.open_artist = self._open_artist
        v.add = lambda action: self._add(self.browse.page, action)
        self._show_page()

    # The host's

    def collection_changed(self, collection: Collection) -> None:
        """The page shows its text from before until it's read again; the
        filter runs again."""
        self.collection = collection
        self._spawn(self._load(collection))

    def shown(self) -> None:
        if self.rows is not None:
            self.rows.hidden = False
        if self._dropped:
            self._show_page()
        elif self._hidden:
            self._show_grid()
        self._hidden = self._dropped = False

    def hidden(self) -> None:
        # Covers that were waiting to load aren't shown any more; the
        # rows ask for them again when they're shown.
        self._hidden = True
        if self.rows is not None:
            self.rows.hidden = True
        self.model.covers.cancel()

    def drop_caches(self) -> None:
        self._dropped = True
        self.model.clear()
        self.model.covers.drop()
        self.page_covers.drop()
        self.view.cover = self.page_covers.none.image
        self.browse.drop_text()
        if self.rows is not None:
            self.rows.drop_rows()

    def rated(self, ids: Sequence[int]) -> None:
        if self.rows is not None:
            self.rows.rated(ids)

    def close(self) -> None:
        self.search.cancel()
        for task in self._tasks:
            task.cancel()
        self.model.covers.close()
        self.page_covers.close()
        self.browse.close()
        if self.rows is not None:
            self.rows.close_rows()

    def prepare_autoscroll(self) -> None:
        """The autoscroll measurement scrolls through all releases."""
        self._show_top(Kind.RELEASES)

    def measurements(self) -> str:
        text, covers = self.browse.releases, self.model.covers
        count, size = covers.cached
        return (
            f"browse cells read: {self.model.reads} of {self.browse.grid.cells},"
            f" text reads: {text.reads_now} right away, {text.reads} through the"
            f" reader, covers loaded: {covers.loaded}, cached: {count}"
            f" ({size / 2**20:.1f} MiB)"
        )

    async def _load(self, collection: Collection) -> None:
        catalogue = await self._read(
            lambda: self.services.library.catalogue(collection.groups.album_ids),
            lambda: collection is self.collection,
        )
        if catalogue is None:
            # It changed again meanwhile.
            return
        self.browse.set_library(collection, catalogue)
        # Covers may be there now that weren't.
        self.model.covers.retry()
        self.page_covers.retry()
        self._show_page()
        if self.view.query:
            self.search.cancel()
            self.search.set_text(self.view.query)

    async def _read[T](
        self, read: Callable[[], Awaitable[T]], wanted: Callable[[], bool]
    ) -> T | None:
        """What `read` returns, or None once it isn't `wanted` any more. If
        the library can't be read, as while an import has it locked, it's
        tried again."""
        told = False
        while wanted():
            try:
                found = await read()
            except sqlite3.Error as error:
                if not told:
                    print(
                        f"roquette: the library can't be read: {error}",
                        file=sys.stderr,
                    )
                told = True
                await asyncio.sleep(RETRY_SECONDS)
            else:
                return found if wanted() else None
        return None

    # The pages

    def _leave(self) -> None:
        """Another page may be shown: keep how this one's tracks are."""
        if self.browse.page == self._tracks_of and self.rows is not None:
            left = self.rows.left()
            # Not while they are still being read.
            if left is not None:
                self.browse.tracks = left

    def _show_top(self, kind: Kind) -> None:
        self._leave()
        self.browse.show_top(kind)
        self._arrived = True
        self._show_page()
        if self.browse.can_go_back:
            # An artist's or a release's, as when it was opened.
            self._selected()

    def _show_recordings(self, shown: bool) -> None:
        self._leave()
        self.browse.show_recordings(shown)
        self._arrived = True
        self._show_page()
        self._selected()

    def _open(self, page: Page | None) -> None:
        self._leave()
        if page is not None and self.browse.open(page):
            self._arrived = True
            self._show_page()
            self._selected()

    def _back(self) -> None:
        if self.browse.back():
            self._arrived = True
            self._show_page()
            self._selected()

    def _open_artist(self, number: int) -> None:
        """The artist `number` of those credited with the page's release."""
        page = self.browse.page
        if page.kind is Kind.TRACKS:
            artists = (
                list(self.browse.credited(page.release))
                if page.release
                else [page.artist]
            )
            if 0 <= number < len(artists):
                self._open(Page(Kind.ARTIST, artists[number]))

    def _show_page(self) -> None:
        """All of the page changed."""
        browse, v = self.browse, self.view
        page = browse.page
        v.can_go_back = browse.can_go_back
        if page.kind in (Kind.ARTIST, Kind.RECORDINGS):
            v.title = browse.name()
            v.has_recordings = browse.has_recordings
        sort = browse.sort
        if sort is not None:
            self._offer("sorts", [s.value for s in browse.sorts])
            v.sort = sort.value
        if page.kind is Kind.RELEASES:
            self._offer("types", [_name(t) for t in browse.types()])
            v.type_shown = _name(browse.showing)
        v.top = browse.top.kind.value
        v.page = page.kind.value
        self._show_status()
        self._show_tracks()
        self._show_grid()

    def _offer(self, name: str, choices: list[str]) -> None:
        """The choices of a menu; it's not told of the same ones again."""
        if self._offered.get(name) != choices:
            self._offered[name] = choices
            setattr(self.view, name, slint.ListModel(choices))

    def _show_status(self) -> None:
        top = self.browse.page == self.browse.top
        self.view.failed = top and bool(self._error)
        self.view.status = (top and self._error) or self.browse.summary()

    def _show_grid(self) -> None:
        browse, v = self.browse, self.view
        v.content_height = browse.grid.height
        self._scroll_to(browse.y)
        v.current = browse.current
        self.model.show(browse.y, v.visible_height)

    def _scroll_to(self, y: float) -> None:
        browse, v = self.browse, self.view
        browse.y = max(0.0, min(y, browse.grid.height - v.visible_height))
        v.content_y = -browse.y

    # The filter

    def _search(self, text: str) -> None:
        self.search.set_text(text)

    async def _run(self, text: str, stop: Callable[[], bool]) -> Found | None:
        if not text:
            return None
        library = self.services.library
        try:
            releases = await library.query_releases(text, stop)
            tracks = await library.query(text, stop)
        except sqlite3.Error as error:
            # Shown as the filter's error; the last results stay.
            raise QueryError(f"the library can't be searched: {error}") from error
        assert self.collection is not None
        singletons = self.collection.index.credits.singletons
        return Found(set(releases), set(singletons).intersection(tracks))

    def _found(self, text: str, found: Found | None) -> None:
        self._error = ""
        self.browse.filter(found)
        if self.browse.page == self.browse.top:
            self._show_status()
            self._show_grid()

    def _failed(self, text: str, message: str) -> None:
        """The query doesn't parse (yet): the last results stay."""
        self._error = message
        if self.browse.page == self.browse.top:
            self._show_status()

    def _sort_selected(self, number: int) -> None:
        sorts = self.browse.sorts
        if 0 <= number < len(sorts):
            self.browse.set_sort(sorts[number])
            self.view.sort = sorts[number].value
            self.browse.y = 0.0
            self._show_grid()

    def _type_selected(self, number: int) -> None:
        types = self.browse.types()
        if 0 <= number < len(types):
            self.browse.show_only(types[number])
            self.view.type_shown = _name(types[number])
            # Without the one shown before, if it had no releases left.
            self._offer("types", [_name(t) for t in self.browse.types()])
            self.browse.y = 0.0
            self._show_status()
            self._show_grid()

    # The grid

    def _cells_loaded(self, cells: list[int]) -> None:
        self.model.cells_loaded(cells)

    def _scrolled(self) -> None:
        if self.browse.page.kind in (Kind.TRACKS, Kind.RECORDINGS):
            return
        self.browse.y = max(0.0, -self.view.content_y)
        if not self._dropped:
            self.model.scroll(self.browse.y, self.view.visible_height)

    def _resized(self) -> None:
        browse, v = self.browse, self.view
        columns = browse.grid.columns
        browse.set_columns(v.columns)
        if self._dropped:
            return
        if browse.grid.columns != columns:
            self._show_grid()
        else:
            # Higher, it may have been past the end.
            self._scroll_to(browse.y)
            self.model.scroll(browse.y, v.visible_height)

    def _select(self, cell: int) -> None:
        self.browse.select(cell)
        self.view.current = self.browse.current
        self._selected()

    def _selected(self) -> None:
        """The cell selected, or else the page, is the context of the
        modules that follow the selection."""
        browse, rows = self.browse, self.rows
        if browse.page == self._tracks_of and rows is not None:
            tracks = rows.tree
            if tracks is not None and tracks.current >= 0:
                # A row that was selected when the page was left.
                rows._selected()
                return
        page = browse.page_of(browse.current) or browse.page
        self.services.select(browse.context(page))

    def _navigate(self, key: str) -> None:
        browse, v = self.browse, self.view
        before = browse.current
        browse.navigate(key, v.visible_height)
        if browse.current < 0:
            return
        v.current = browse.current
        # To the very top or the end with the keys for it.
        self._scroll_to(
            0.0
            if key == "home"
            else browse.grid.reveal(browse.current, browse.y, v.visible_height)
        )
        self.model.scroll(browse.y, v.visible_height)
        if browse.current != before:
            self._selected()

    def _activate(self, cell: int) -> None:
        # Once the click is over: opening the page takes away the cell
        # that is telling of it.
        page = self.browse.page_of(cell)
        asyncio.get_running_loop().call_soon(self._open, page)

    def _activate_link(self, cell: int, link: int) -> None:
        """An artist's name below a cover was clicked."""
        page = self.browse.artist_page(cell, link)
        asyncio.get_running_loop().call_soon(self._open, page)

    def _menu(self, cell: int, action: str) -> None:
        page = self.browse.page_of(cell)
        if action == "open":
            self._open(page)
        else:
            self._add(page, action)

    def _add(self, page: Page | None, action: str) -> None:
        """Add the tracks of what the page is of to the playlist."""
        ids, pinned = self.browse.tracks_of(page)
        if not ids:
            return
        actions = self.services.actions
        if action == "play-next":
            actions.play_next(ids, pinned=pinned)
        elif action == "replace":
            actions.replace(ids, pinned=pinned)
        else:
            actions.append(ids, pinned=pinned)

    def _drag_data(self, cell: int, title: str, detail: str) -> slint.DataTransfer:
        """What dragging the cell carries, made for every cell shown
        (again once its text is there): its tracks are looked up only once
        it's dropped."""
        data = slint.DataTransfer()
        page = self.browse.page_of(cell)
        if page is not None:
            data.user_data = DraggedLater(lambda: self._dragged(page))
            data.plain_text = self.browse.plain_text(cell)
        return data

    def _dragged(self, page: Page) -> DraggedTracks | None:
        ids, pinned = self.browse.tracks_of(page)
        return DraggedTracks(tuple(ids), pinned) if ids else None

    # A release's page

    def _show_tracks(self) -> None:
        """The tracks of the page and what's above them, if it has any."""
        page, collection = self.browse.page, self.collection
        if page.kind is Kind.RECORDINGS and collection is not None:
            self._details = None
            if (self._arrived or page != self._tracks_of) and self.rows is not None:
                self.rows.clear()
            self._tracks_of = page
            # Only the last one is shown: the page may be left and opened
            # again before it's read.
            if self._reading is not None:
                self._reading.cancel()
            self._reading = self._spawn(self._read_recordings(page, collection))
            return
        if page.kind is not Kind.TRACKS or collection is None:
            self._tracks_of = None
            self._arrived = False
            self._details = None
            if self.rows is not None:
                self.rows.clear()
            return
        shown = release_outline(collection, page.artist, page.release)
        if shown is None:
            # The library changed: the page is closed once it's been read.
            return
        artist = collection.index.artists[collection.groups.artists[shown.groups[0]]]
        if self.rows is None:
            self.rows = ReleaseRows(self.services, self.ui, self.browse)
            self.rows.hidden = self._hidden
        tracks = self.rows.tree
        again = page == self._tracks_of and not self._arrived
        if again and isinstance(tracks, Tracklist):
            tracks.show_again(shown, artist)
            self.rows.show_again()
        else:
            library, loaded = self.services.library, self.rows.model.rows_loaded
            self._show_header(Header("", (), ()))
            self._show_new(Tracklist(shown, library, loaded, artist))
        self._tracks_of = page
        if not page.release:
            self._details = None
            self._show_header(singletons_header(collection, page.artist))
            self._show_page_cover()
            return
        found = self.services.library.release_details_now([page.release])
        if found is None:
            self._spawn(self._read_details(page))
        else:
            self._show_details(page, found)

    async def _read_recordings(self, page: Page, collection: Collection) -> None:
        titles = await self._read(
            lambda: self.services.library.artist_tracks(page.artist),
            lambda: page == self._tracks_of and collection is self.collection,
        )
        if titles is None:
            # Another page meanwhile, or read again.
            return
        shown = recordings_outline(collection, page.artist, titles)
        count = len(shown) if shown is not None else 0
        self.view.status = f"{count:,} recording{'' if count == 1 else 's'}"
        if self.rows is None:
            self.rows = ReleaseRows(self.services, self.ui, self.browse)
            self.rows.hidden = self._hidden
        if shown is None:
            self.rows.clear()
            return
        name, tracks = self.browse.name(), self.rows.tree
        if isinstance(tracks, Recordings):
            tracks.titles = titles
            tracks.show_again(shown, name)
            self.rows.show_again()
        else:
            library, loaded = self.services.library, self.rows.model.rows_loaded
            tracks = Recordings(shown, library, loaded, name)
            tracks.titles = titles
            self._show_new(tracks)

    def _show_new(self, tracks: Tracklist) -> None:
        """The tracks of a page that's opened: as they were left, or from
        the first on."""
        assert self.rows is not None
        left = self.browse.tracks
        if left is not None:
            tracks.restore(left)
        self._arrived = False
        self.rows.show(tracks, left.y if left is not None else 0.0)
        if tracks.current >= 0:
            # The context again, after the page's.
            self.rows._selected()

    async def _read_details(self, page: Page) -> None:
        found = await self._read(
            lambda: self.services.library.release_details([page.release]),
            lambda: page == self._tracks_of,
        )
        if found is not None:
            self._show_details(page, found)

    def _show_details(self, page: Page, found: dict[int, ReleaseDetails]) -> None:
        details = found.get(page.release)
        if page != self._tracks_of or details is None:
            return
        self._details = details
        self._show_header(release_header(details, self.browse.credited(page.release)))
        self._show_page_cover()

    def _show_header(self, header: Header) -> None:
        v = self.view
        v.title = header.title
        v.artists = slint.ListModel([name for _, name in header.artists])
        v.lines = slint.ListModel(list(header.lines))

    def _show_page_cover(self) -> None:
        page, details = self._tracks_of, self._details
        cover = self.page_covers.none
        if page is not None and details is not None:
            cover = self.page_covers.get(page.release, details.cover)
        self.view.cover = cover.image
        self.view.has_cover = cover.has_cover

    def _page_cover_loaded(self, album_id: int) -> None:
        if self._tracks_of is not None and self._tracks_of.release == album_id:
            self._show_page_cover()

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task
