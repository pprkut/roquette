# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Tracks module: every track of the library in a sortable table
(`roquette.modules.tracks`), in `tracks_module.slint`."""

import asyncio
import sqlite3
import sys
from collections.abc import Coroutine
from typing import Any

import slint

from roquette.library.query import QueryError
from roquette.library.service import Collection
from roquette.modules.host import Context, Module, Services
from roquette.modules.tracks import TrackList, sort_query
from roquette.ui.models import TrackModel
from roquette.ui.modules import DraggedTracks, ModuleUi


def create(services: Services, ui: ModuleUi) -> "TracksModule":
    return TracksModule(services, ui)


class TracksModule(Module):
    def __init__(self, services: Services, ui: ModuleUi) -> None:
        super().__init__(services)
        self.ui = ui
        self.view: Any = ui.window.TracksModule
        self.model = TrackModel()
        # Given to Slint empty, then filled (see LazyModel).
        self.view.rows = self.model
        self.tracks: TrackList | None = None
        self.collection: Collection | None = None
        # Counts the sorts: only the latest one's ids count.
        self._sorts = 0
        # The column and direction of the rows shown.
        self._order = (0, True)
        self._tasks: set[asyncio.Task[Any]] = set()
        v = self.view
        v.select = self._select
        v.activate = self._activate
        v.sort = self._sort
        v.navigate = self._navigate
        v.menu = self._menu
        v.drag_data = self._drag_data

    def collection_changed(self, collection: Collection) -> None:
        """The views show their text from before until it's read again,
        so that they don't flash empty; the rows stay until they're
        sorted again."""
        first = self.tracks is None
        self.collection = collection
        ids = collection.index.tracks.ids
        if self.tracks is None:
            library = self.services.library
            self.tracks = TrackList(
                ids,
                library.track_text,
                self.model.rows_loaded,
                self.ui.scale,
                library.track_text_now,
            )
        tracks = self.tracks
        tracks.text.refresh()
        if tracks.sort_column and not first:
            self._sort_tracks(sort_query(tracks.sort_column, tracks.ascending))
        else:
            tracks.set_ids(ids)
            self._order = (tracks.sort_column, tracks.ascending)
            self.view.current = -1
            self.model.set_tracks(tracks)

    def drop_caches(self) -> None:
        if self.tracks is not None:
            self.tracks.text.clear()

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self.tracks is not None:
            self.tracks.close()

    def measurements(self) -> str:
        text = self.tracks.text if self.tracks is not None else None
        reads = text.reads if text is not None else 0
        now = text.reads_now if text is not None else 0
        empty = self.tracks.empty if self.tracks is not None else 0
        return (
            f"track rows read: {self.model.reads} ({empty} empty),"
            f" text reads: {now} right away, {reads} through the reader"
        )

    def _spawn(self, coroutine: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _select(self, row: int) -> None:
        if self.tracks is None:
            return
        self.tracks.current = row
        self.view.current = row
        self._selected(row)

    def _selected(self, row: int) -> None:
        """The selection is the context of the modules that follow it."""
        if self.tracks is None or self.collection is None or row < 0:
            return
        item_id = self.tracks.id(row)
        position = self.tracks.position(row)
        if position is None:
            position = self.collection.position(item_id)
        if position is None:
            self.services.select(Context(track=item_id))
            return
        tracks = self.collection.index.tracks
        album_id = tracks.album_ids[position]
        self.services.select(
            Context(
                track=item_id,
                release=album_id or None,
                artist=self.collection.album_artist(position),
            )
        )

    def _activate(self, row: int) -> None:
        """Add the track's release to the playlist and play it from the
        track on (until the tree module decides, M6)."""
        if self.tracks is None or self.collection is None or row < 0:
            return
        item_id = self.tracks.id(row)
        ids = self.collection.release_of_track(item_id, self.tracks.position(row))
        self.services.actions.append(ids, pinned=len(ids) > 1, play=ids.index(item_id))

    def _sort(self, column: int) -> None:
        if self.tracks is None:
            return
        self._sort_tracks(self.tracks.sort(column))
        self._show_sort()

    def _show_sort(self) -> None:
        assert self.tracks is not None
        self.view.sort_column = self.tracks.sort_column
        self.view.sort_ascending = self.tracks.ascending

    def _sort_tracks(self, query: str) -> None:
        """Show the tracks in the order of a beets query's sort."""
        self._sorts += 1
        sort = self._sorts
        library = self.services.library

        async def sort_tracks() -> None:
            assert self.collection is not None
            try:
                ids = (
                    await library.query(query)
                    if query
                    else self.collection.index.tracks.ids
                )
            except (QueryError, sqlite3.Error) as error:
                # The rows stay as they were, and so does the header.
                print(f"roquette: sorting the tracks: {error}", file=sys.stderr)
                if sort == self._sorts and self.tracks is not None:
                    self.tracks.sort_column, self.tracks.ascending = self._order
                    self._show_sort()
                return
            if sort != self._sorts or self.tracks is None:
                return
            self.tracks.set_ids(ids)
            self._order = (self.tracks.sort_column, self.tracks.ascending)
            self.view.current = -1
            self.model.reset(len(self.tracks))

        self._spawn(sort_tracks())

    def _navigate(self, key: str, page: int) -> None:
        if self.tracks is not None and len(self.tracks):
            row = self.tracks.navigate(key, page)
            self.view.current = row
            self._selected(row)

    def _menu(self, row: int, action: str) -> None:
        if self.tracks is None or row < 0:
            return
        ids = [self.tracks.id(row)]
        if action == "play-next":
            self.services.actions.play_next(ids)
        else:
            self.services.actions.append(ids)

    def _drag_data(self, row: int) -> slint.DataTransfer:
        data = slint.DataTransfer()
        if self.tracks is not None:
            data.user_data = DraggedTracks((self.tracks.id(row),))
            track = self.tracks.track(row)
            if track is not None:
                data.plain_text = f"{track.artist} – {track.title}"
        return data
