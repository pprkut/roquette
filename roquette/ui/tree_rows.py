# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The rows of a tree (`roquette.modules.tree`) in a view: the Tree
module's, and the tracks on a release's page in Browse. The view is a
`TreeList` (`tree_list.slint`) behind a global with its properties and
callbacks.

A double-click (or Return) adds what the row is to the live playlist
and plays it if nothing plays; the context menu appends, plays next or
replaces; a row dragged to the playlist is appended. A release, a
medium or an artist's releases are pinned to their versions, a track on
its own or the singletons aren't: the best version plays. A track's
versions, within it, are pinned too (docs/PLAN.md, "Recording
versions").
"""

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import slint

from roquette.modules.host import Context, Services
from roquette.modules.rows import split_length
from roquette.modules.tree import Key, Kind, Tree, ViewRows
from roquette.threads import Inbox
from roquette.ui.covers import ReleaseCovers
from roquette.ui.models import LazyModel, RowData
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi

# The decoded covers of releases' rows kept, in bytes, at 1× (40 px):
# about 870 covers, the dev library's. At 2× (80 px) four times as much,
# so that as many fit.
COVER_CACHE_BYTES = 4 << 20


class TreeModel(LazyModel):
    """The view's rows of the tree's (`ViewRows`: a release's row is two,
    a version's too); a release's cover is loaded when its row, or a
    version's on it, is shown."""

    def __init__(
        self,
        size: int,
        thumbnails: Path | None,
        inbox: Inbox,
        cache_bytes: int,
    ) -> None:
        super().__init__()
        self.tree: Tree | None = None
        self.rows = ViewRows()
        self.covers = ReleaseCovers(
            size, thumbnails, inbox, cache_bytes, self._cover_loaded
        )

    def set_tree(self, tree: Tree) -> None:
        self.tree = tree
        self.reset_rows()

    def reset_rows(self) -> None:
        """All the tree's rows changed."""
        assert self.tree is not None
        self.rows = ViewRows(self.tree.kinds)
        self.reset(len(self.rows))

    def update_rows(self) -> None:
        """All the tree's rows may have changed, but it's the same list:
        unlike with `reset_rows`, the view stays where it is (Slint's
        ListView goes to the top once all its rows are removed)."""
        assert self.tree is not None
        self.rows = ViewRows(self.tree.kinds)
        before, count = self._count, len(self.rows)
        self.rows_changed(min(before, count), count - before)
        for row in range(min(before, count)):
            self.notify_row_changed(row)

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

    def row_data(self, view_row: int) -> RowData | None:
        tree = self.tree
        row, part = self.rows.tree_row(view_row)
        if tree is None or not 0 <= row < len(tree):
            return None
        data: RowData = tree.row(row)._asdict()
        data["length"], data["seconds"] = split_length(data["length"])
        data["part"] = part
        data["stripe"] = row % 2 == 1
        cover = self.covers.none
        found = tree.cover(row)
        if found is not None:
            album_id, path = found
            cover = self.covers.get(album_id, path)
            if cover.loading:
                tree.wait_for_cover(row, album_id)
        data["cover"] = cover.image
        data["has-cover"] = cover.has_cover
        return data

    def _cover_loaded(self, album_id: int) -> None:
        if self.tree is not None:
            self.tree.covers_loaded([album_id])

    def rows_loaded(self, rows: list[int]) -> None:
        """The text (or the cover) of the tree's rows shown without it has
        arrived."""
        for row in rows:
            self.row_changed(row)


class TreeRows:
    """The rows of `tree` (None until it's set) in the view `view`, and
    what's done to them there."""

    def __init__(self, services: Services, ui: ModuleUi, view: Any) -> None:
        self.services = services
        self.view = view
        window = ui.window
        scale = window.scale_factor
        size = round(window.Theme.tree_cover_size * scale)
        cache = round(COVER_CACHE_BYTES * max(1.0, scale) ** 2)
        self.model = TreeModel(size, ui.thumbnails, ui.inbox, cache)
        # Given to Slint empty, then filled (see LazyModel).
        view.rows = self.model
        self.tree: Tree | None = None
        # What a double-click does, instead of adding to the live playlist.
        self.on_activate: Callable[[DraggedTracks], None] | None = None
        # The context of the row selected the modules were told last.
        self._context: Context | None = None
        # The view's rows are the model's, the methods' the tree's.
        tree_row = self.model.tree_row
        view.select = lambda row: self._select(tree_row(row))
        view.toggle = lambda row: self._toggle(tree_row(row))
        view.activate = lambda row: self._activate(tree_row(row))
        view.navigate = self._navigate
        view.menu = lambda row, action: self._menu(tree_row(row), action)
        view.drag_data = lambda row, title, detail: self._drag_data(
            tree_row(row), title, detail
        )

    def set_tree(self, tree: Tree) -> None:
        self.tree = tree
        # As the view shows it.
        tree.tall_height = 2.0
        self.model.set_tree(tree)

    def drop_rows(self) -> None:
        """Let go of the rows' text and covers."""
        if self.tree is not None:
            self.tree.drop_text()
        self.model.covers.drop()

    def close_rows(self) -> None:
        self.model.covers.close()
        if self.tree is not None:
            self.tree.close()

    def _show(self) -> None:
        """All the rows changed: the row selected is shown."""
        assert self.tree is not None
        self.view.held = False
        self.model.reset_rows()
        self._show_current()
        self.view.reveal += 1
        self._selected(again=False)

    def _show_again(self) -> None:
        """The library changed: the view stays where it is, whether that
        shows the row selected or not."""
        self.view.held = True
        self.model.update_rows()
        self._show_current()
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
        self.view.held = False
        self._show_current()

    def _expand_within(self, row: int) -> None:
        """Expand all within a row; the rows before it stay as they are."""
        tree = self.tree
        if tree is None or not 0 <= row < len(tree):
            return
        self.view.held = False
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
        self.view.held = False
        self._show_current()
        self._selected()

    def _selected(self, *, again: bool = True) -> None:
        """The selection is the context of the modules that follow it;
        none once the row selected is gone. Unless the user selected it
        (`again`: it's the context again, whatever another module's
        selection was meanwhile), only if it changed."""
        context = self._context_now()
        if again or context != self._context:
            self._context = context
            self.services.select(context)

    def _context_now(self) -> Context | None:
        """What's selected."""
        tree = self.tree
        if tree is None or not 0 <= tree.current < len(tree):
            return None
        return tree.context(tree.current)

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
        if tracks is None:
            return
        ids, pinned = tracks
        if self.on_activate is not None:
            self.on_activate(DraggedTracks(tuple(ids), pinned))
        else:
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
        elif action == "add-to-playlist":
            self.services.add_to_playlist(ids, pinned=pinned)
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
    if kind is Kind.VERSION:
        # The track it's a version of, and its release.
        track = tree.parent(row)
        text = tree.row(track)
        return f"{_plain_text(tree, track, text.title, text.detail)} – {title}"
    artist = detail if kind is Kind.TRACK and detail else tree.context(row).artist
    return f"{artist or ''} – {title}"
