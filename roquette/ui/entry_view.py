# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The entries of a playlist as an `EntryList` (`entry_list.slint`) shows
them: the live playlist's (`roquette.ui.playlist`) and those of the
Playlists module. The rows are `roquette.queue.pane`'s.

- Entries of a release after one another are grouped under a header with
  its cover; an entry on its own shows its release itself.
- A click selects a row, Ctrl+click adds it to the selection or takes
  it out, Shift+click selects the rows from the last one clicked; the
  arrow and page keys, Home and End too, with Shift; Ctrl+A all. A
  header stands for its group: clicked, dragged, or in the menu.
- The stars of a row rate its track.
- An entry whose recording has several versions in the library has a
  triangle, which shows them below it (as Right and Left do).
- Dragged to another playlist, the selection (or the row, if it isn't in
  it) is added there.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import slint

from roquette.library.ratings import Ratings
from roquette.modules.rows import counted
from roquette.queue.pane import Change, PlaylistPane, Texts
from roquette.queue.playlist import Entry
from roquette.queue.versions import Versions
from roquette.threads import Inbox
from roquette.ui.models import PlaylistModel
from roquette.ui.modules import DraggedLater, DraggedTracks

# The decoded covers kept, in bytes, at 1× (36 px): about 270. At 2×,
# four times as much, so that as many fit.
COVER_CACHE_BYTES = 1 << 20


class DraggedEntries(NamedTuple):
    """Rows of a pane dragged: the entries they are once they're dropped
    (the selection, or the row the drag started on). `every` as
    `DraggedTracks`'."""

    pane: PlaylistPane
    entries: Callable[[], list[int]]
    every: bool = True

    def tracks(self) -> DraggedTracks:
        """For another playlist: those in the library."""
        entries = [self.pane.entries[n] for n in self.entries()]
        there = [entry for entry in entries if entry.item.id > 0]
        ids = tuple(entry.item.id for entry in there)
        pinned = tuple(entry.pinned for entry in there)
        return DraggedTracks(ids, pinned, self.every)


def dragged_tracks(dragged: object) -> DraggedTracks | None:
    """The tracks of a drag's data, now that it's dropped; None if it's
    something else, or gone."""
    if isinstance(dragged, DraggedEntries | DraggedLater):
        return dragged.tracks()
    return dragged if isinstance(dragged, DraggedTracks) else None


class EntryView:
    """On the event loop. `view` is the global the list is bound to; the
    rows come with `set_texts`."""

    def __init__(
        self, window: Any, view: Any, inbox: Inbox, thumbnails: Path | None = None
    ) -> None:
        """`inbox` brings the covers from their worker."""
        self.window = window
        self.view: Any = view
        self.inbox = inbox
        self.thumbnails = thumbnails
        self.pane: PlaylistPane | None = None
        self.ratings: Ratings | None = None
        self.model = PlaylistModel()
        # Given to Slint empty, then filled (see LazyModel).
        view.rows = self.model
        # The recordings' versions the pane has.
        self._versions: Versions | None = None
        view.press = self._press
        view.release = self._release
        view.menu_opened = self._menu_opened
        view.rate_row = self._rate_row
        view.activate = self._activate
        view.navigate = self._navigate
        view.act = self._act
        view.toggle = self._toggle
        view.pick = self._pick
        view.drag_data = self._drag_data
        view.drop_row = self._drop_row
        view.dropped = self._dropped

    def set_ratings(self, ratings: Ratings) -> None:
        """What reads and sets the ratings: the library."""
        self.ratings = ratings
        self.view.can_rate = ratings.writable

    def set_texts(self, texts: Texts) -> None:
        """The library's reads of what the rows show."""
        self.pane = PlaylistPane(texts, self.model.rows_loaded)
        # Pillow is imported here, once the window is shown (and has its
        # scale).
        from roquette.ui.covers import ReleaseCovers

        scale = self.window.scale_factor
        self.model.covers = ReleaseCovers(
            round(self.window.Theme.playlist_cover_size * scale),
            self.thumbnails,
            self.inbox,
            round(COVER_CACHE_BYTES * max(1.0, scale) ** 2),
            self.pane.cover_loaded,
        )
        self.model.pane = self.pane

    def close(self) -> None:
        if self.pane is not None:
            self.pane.close()
        if self.model.covers is not None:
            self.model.covers.close()

    def drop_rows(self) -> None:
        """Let go of the rows' text and covers."""
        if self.pane is not None:
            self.pane.drop_text()
        if self.model.covers is not None:
            self.model.covers.drop()

    def measurements(self) -> str:
        pane, covers = self.pane, self.model.covers
        if pane is None or covers is None:
            return ""
        now = sum(t.reads_now for t in pane.texts)
        reads = sum(t.reads for t in pane.texts)
        count, size = covers.cached
        return (
            f"playlist rows read: {pane.reads} ({pane.empty} empty) of {len(pane)},"
            f" text reads: {now} right away, {reads} through the reader,"
            f" covers loaded: {covers.loaded}, cached: {count}"
            f" ({size / 2**20:.1f} MiB)"
        )

    # Changes

    def update(self, entries: Sequence[Entry], versions: Versions) -> None:
        """The entries now, and the recordings with several versions."""
        pane = self.pane
        if pane is None:
            return
        known, self._versions = self._versions, versions
        change = pane.update(entries, versions)
        if change is not None:
            self._rows_changed(change)
        if versions is not known:
            # A row has a triangle if its track has other versions.
            self._show_again(pane.around_shown())

    def show_focus(self) -> None:
        """Where the focus is, after `update`."""
        pane = self.pane
        if pane is not None:
            self.view.current_top = pane.focus_top
            self.view.current_last = pane.focus_last
            self.view.current = pane.focus_row

    def library_changed(self) -> None:
        """The rows show their text from before until it's read again."""
        if self.model.covers is not None:
            self.model.covers.retry()
        if self.pane is not None:
            self._show_again(self.pane.library_changed())

    def statistics_changed(self, ids: Sequence[int]) -> None:
        """The tracks `ids` were rated, or a play of them was counted."""
        if self.pane is not None:
            self._show_again(self.pane.statistics_changed(ids))

    def _show_again(self, rows: Sequence[int]) -> None:
        for row in rows:
            self.model.notify_row_changed(row)

    def _rows_changed(self, change: Change) -> None:
        self.model.rows_changed(change.start, -change.removed)
        self.model.rows_changed(change.start, change.inserted)

    # From the view

    def _selected(self) -> None:
        """The selection, or the focus, may have changed."""

    def _changed_rows(self, rows: list[int]) -> None:
        self._show_again(rows)
        self.show_focus()
        self._selected()

    def selected_entries(self) -> list[Entry]:
        pane = self.pane
        if pane is None:
            return []
        return [pane.entries[n] for n in pane.selected_indices()]

    def _press(self, row: int, ctrl: bool, shift: bool) -> None:
        if self.pane is not None:
            self._changed_rows(self.pane.press(row, ctrl=ctrl, shift=shift))

    def _release(self, row: int, ctrl: bool, shift: bool) -> None:
        if self.pane is not None:
            self._changed_rows(self.pane.release(row, ctrl=ctrl, shift=shift))

    def _menu_opened(self, row: int) -> None:
        """On a row, or below the last one (-1), which leaves the selection
        as it is."""
        pane = self.pane
        entry = pane.entry(row) if pane is not None else None
        self.view.menu_on_row = entry is not None
        if pane is not None and entry is not None:
            self._changed_rows(pane.select_for_menu(row))
            version = pane.version(row)
            self._menu_on(entry, version[1] if version is not None else None)
        else:
            self._menu_on(None, None)

    def _menu_on(self, entry: Entry | None, version: int | None) -> None:
        """The menu is opened on an entry, and a version of it (its track's
        id) if it's on a version's row; None below the last row."""
        raise NotImplementedError

    def _track(self, entry: Entry) -> int:
        """The id of the entry's track, as it's rated."""
        return entry.item.id

    def _rate_row(self, row: int, rating: int) -> None:
        """Rate the row's track, selected or not."""
        ratings = self.ratings
        entry = self.pane.entry(row) if self.pane is not None else None
        if ratings is not None and ratings.writable and entry is not None:
            ratings.rate([self._track(entry)], rating)

    def _toggle(self, row: int) -> None:
        """Show or hide the versions of the row's track, which is selected,
        and scroll to them."""
        pane = self.pane
        entry = pane.entry(row) if pane is not None else None
        if pane is None or entry is None:
            return
        change = pane.toggle(entry)
        if change is None:
            return
        self._rows_changed(change)
        self.model.notify_row_changed(row)
        self._changed_rows(pane.select_for_menu(row))
        self.view.reveal += 1

    def _navigate(self, key: str, page: int, shift: bool) -> None:
        pane = self.pane
        if pane is not None and key in ("left", "right"):
            if pane.is_expanded(pane.focus) == (key == "left"):
                self._toggle(pane.focus_row)
            return
        if pane is not None:
            self._changed_rows(pane.navigate(key, page, shift=shift))
            if key != "select-all":
                self.view.reveal += 1

    def _pick(self, row: int) -> None:
        """Have the entry play the version in the row."""

    def _activate(self, row: int) -> None:
        """A double-click, or Return."""
        raise NotImplementedError

    def _act(self, action: str) -> None:
        """The menu's and the keys' (`Playlist.act`, playlist_pane.slint)."""
        raise NotImplementedError

    # Dragging and dropping

    def _drag_data(self, row: int, key: int, title: str) -> slint.DataTransfer:
        """What dragging the row carries, made for every row shown: the
        rows it moves are worked out when it's dropped."""
        data = slint.DataTransfer()
        pane = self.pane
        entries = pane.row_entries(row) if pane is not None else []
        if pane is not None and entries:
            entry, header = entries[0], len(entries) > 1
            data.user_data = DraggedEntries(
                pane, lambda: pane.dragged(entry, header), self._every()
            )
            data.plain_text = pane.plain_text(row)
        return data

    def _every(self) -> bool:
        """Whether all the entries dragged are added, as they are, or each
        recording once."""
        return True

    def _drop_row(self, position: float) -> int:
        """The row something dropped at `position` (in rows) goes before."""
        return self.pane.drop_at(position)[1] if self.pane is not None else 0

    def _dropped(self, data: slint.DataTransfer, position: float, copy: bool) -> None:
        pane = self.pane
        if pane is None:
            return
        at, _ = pane.drop_at(position)
        dragged = data.user_data
        if isinstance(dragged, DraggedEntries) and dragged.pane is pane:
            entries = dragged.entries()
            if entries:
                self._move(entries, at, copy=copy)
            return
        tracks = dragged_tracks(dragged)
        if tracks is not None:
            before = pane.entries[at] if at < len(pane.entries) else None
            self._insert(tracks, before)

    def _move(self, entries: list[int], to: int, *, copy: bool) -> None:
        """The pane's `entries` were dropped before the one at `to`."""

    def _insert(self, tracks: DraggedTracks, before: Entry | None) -> None:
        """Others were; at the end for None."""


def count_of(entries: Sequence[Entry]) -> str:
    return counted(len(entries), "track") if entries else ""
