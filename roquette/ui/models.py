# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Slint models over the view models; rows are built when a view asks."""

from enum import Enum
from typing import Any

import slint

from roquette.modules.tracks import TrackList
from roquette.queue.pane import PlaylistPane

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

    def row_data(self, row: int) -> RowData | None:
        raise NotImplementedError


class TrackModel(LazyModel):
    def __init__(self) -> None:
        super().__init__()
        self.tracks: TrackList | None = None
        # How many rows the view asked for, for the measurements.
        self.reads = 0

    def set_tracks(self, tracks: TrackList) -> None:
        self.tracks = tracks
        self.reset(len(tracks))

    def row_data(self, row: int) -> RowData | None:
        if self.tracks is None or not 0 <= row < len(self.tracks):
            return None
        self.reads += 1
        return self.tracks.row(row)._asdict()

    def rows_loaded(self, rows: list[int]) -> None:
        """The text of rows shown empty has arrived."""
        for row in rows:
            if row < self._count:
                self.notify_row_changed(row)


class PlaylistModel(LazyModel):
    def __init__(self, pane: PlaylistPane, kinds: type[Enum]) -> None:
        super().__init__()
        self.pane = pane
        # The Slint enum PlaylistRowKind, by RowKind's values.
        self._kinds = list(kinds)
        self.reset(len(pane))

    def row_data(self, row: int) -> RowData | None:
        if not 0 <= row < len(self.pane):
            return None
        data = self.pane.row(row)._asdict()
        data["kind"] = self._kinds[data["kind"]]
        return data

    def rows_changed(self, start: int, count: int) -> None:
        """`count` rows were inserted at `start`, or removed if negative."""
        if count > 0:
            self._count += count
            self.notify_row_added(start, count)
        elif count < 0:
            self._count += count
            self.notify_row_removed(start, -count)
