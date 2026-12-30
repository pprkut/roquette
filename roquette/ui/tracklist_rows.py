# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""A list of tracks (`roquette.modules.tracklist`) in a view: a release's
or an artist's in Browse, a playlist's. The rows are the tree's
(`roquette.ui.tree_rows`), with their ratings, which the stars set."""

from collections.abc import Iterable
from typing import Any

from roquette.modules.host import Services
from roquette.modules.tracklist import Tracklist, TracksLeft
from roquette.ui.modules import ModuleUi
from roquette.ui.tree_rows import TreeRows


class TracklistRows(TreeRows):
    def __init__(self, services: Services, ui: ModuleUi, view: Any) -> None:
        super().__init__(services, ui, view)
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

    def clear(self) -> None:
        """No tracks are shown."""
        if self.tree is not None:
            self.tree.close()
            self.tree = None
            self.model.tree = None
            self.model.reset(0)
            self.model.covers.drop()
