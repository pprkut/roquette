# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Slint models over the view models; rows are built when a view asks."""

from typing import TYPE_CHECKING, Any

import slint

from roquette.modules.rows import split_length
from roquette.queue.pane import PlaylistPane

if TYPE_CHECKING:
    from roquette.ui.covers import ReleaseCovers

type RowData = dict[str, Any]


class LazyModel(slint.Model[RowData]):
    """A model that is given to Slint empty and filled afterwards.

    Assigning a model to a property makes Slint read every row of it once
    (slint 1.18.1b1); rows added to a model Slint already has are only
    read when a view shows them.
    """

    def __init__(self) -> None:
        super().__init__()
        self._count = 0

    def row_count(self) -> int:
        return self._count

    def reset(self, count: int) -> None:
        if self._count:
            removed, self._count = self._count, 0
            self.notify_row_removed(0, removed)
        self._count = count
        if count:
            self.notify_row_added(0, count)

    def rows_changed(self, start: int, count: int) -> None:
        """`count` rows were inserted at `start`, or removed if negative."""
        if count > 0:
            self._count += count
            self.notify_row_added(start, count)
        elif count < 0:
            self._count += count
            self.notify_row_removed(start, -count)

    def row_data(self, row: int) -> RowData | None:
        raise NotImplementedError


class PlaylistModel(LazyModel):
    """The rows of the playlist's pane; empty until it has a pane. The
    covers of releases are loaded when their rows are shown."""

    def __init__(self) -> None:
        super().__init__()
        self.pane: PlaylistPane | None = None
        self.covers: ReleaseCovers | None = None

    def row_data(self, row: int) -> RowData | None:
        pane, covers = self.pane, self.covers
        if pane is None or covers is None or not 0 <= row < len(pane):
            return None
        data: RowData = pane.row(row)._asdict()
        data["length"], data["seconds"] = split_length(data["length"])
        cover = covers.none
        found = pane.cover(row)
        if found is not None:
            album_id, path = found
            cover = covers.get(album_id, path)
            if cover.loading:
                pane.wait_for_cover(row, album_id)
        data["cover"] = cover.image
        data["has-cover"] = cover.has_cover
        return data

    def rows_loaded(self, rows: list[int]) -> None:
        """What `rows` show arrived."""
        for row in rows:
            if row < self._count:
                self.notify_row_changed(row)
