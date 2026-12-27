# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The live playlist's pane (`playlist_pane.slint`, its global
`Playlist`): the rows of `roquette.queue.pane`, edited through the live
playlist.

- A click selects a row, Ctrl+click adds it to the selection or takes
  it out, Shift+click selects the rows from the last one clicked; the
  arrow and page keys, Home and End too, with Shift; Ctrl+A all.
- A double-click, Return or the menu's Play plays the entry ("jump to
  track").
- Delete (or Backspace, or the menu) removes the selection; Alt+Up and
  Alt+Down move it a row; dragging rows moves them where they're
  dropped, with Ctrl copies them there. Tracks dragged from a module are
  added where they're dropped.
- The menu's Rating rates the selection, and shows the rating it has; the
  rows don't show it yet (M10).
- The entry playing is marked when the transport bar shows it, so a
  track that follows gapless is marked once it's heard; while nothing
  plays, the entry Play would play.
"""

from collections.abc import Callable
from typing import Any, NamedTuple

import slint

from roquette.library.ratings import Ratings
from roquette.playback.source import State
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist
from roquette.queue.pane import Marker, PlaylistPane, Texts
from roquette.queue.playlist import Entry
from roquette.ui.models import PlaylistModel
from roquette.ui.modules import DraggedLater, DraggedTracks

# The menu's rating when the entries selected have different ones, or it
# can't be read now.
MIXED = -1

_MARKERS = {State.PLAYING: Marker.PLAYING, State.PAUSED: Marker.PAUSED}


class DraggedEntries(NamedTuple):
    """Rows of the pane dragged: the rows they are once they're dropped
    (the selection, or the row the drag started on)."""

    rows: Callable[[], list[int]]


class PlaylistView:
    """On the event loop; the live playlist comes later (`set_live`),
    with the library."""

    def __init__(self, window: Any, actions: PlaylistActions) -> None:
        self.view: Any = window.Playlist
        self.actions = actions
        self.live: LivePlaylist | None = None
        self.pane: PlaylistPane | None = None
        # Reads and sets the ratings (the library).
        self.ratings: Ratings | None = None
        self.model = PlaylistModel()
        # Given to Slint empty, then filled (see LazyModel).
        self.view.rows = self.model
        self.view.count = ""
        # The entry the transport bar shows, and the engine's state.
        self._shown: Entry | None = None
        self._state = State.STOPPED

        v = self.view
        v.press = self._press
        v.release = self._release
        v.menu_opened = self._menu_opened
        v.rate = self._rate
        v.activate = self._activate
        v.navigate = self._navigate
        v.edit = self._edit
        v.drag_data = self._drag_data
        v.dropped = self._dropped

    def set_live(self, live: LivePlaylist, texts: Texts) -> None:
        """The live playlist, and the library's reads of its text."""
        self.live = live
        self.pane = PlaylistPane(texts, self.model.rows_loaded)
        self.model.pane = self.pane
        self.changed()

    def close(self) -> None:
        if self.pane is not None:
            self.pane.close()

    def measurements(self) -> str:
        pane = self.pane
        if pane is None:
            return ""
        text = pane.text
        return (
            f"playlist rows read: {pane.reads} ({pane.empty} empty) of {len(pane)},"
            f" text reads: {text.reads_now} right away, {text.reads} through"
            f" the reader"
        )

    # From the window

    def changed(self) -> None:
        """The live playlist changed: its entries, the current one, or
        its modes."""
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        change = pane.update(live.playlist.entries)
        if change is not None:
            self.model.rows_changed(change.start, -change.removed)
            self.model.rows_changed(change.start, change.inserted)
            count = len(pane)
            self.view.count = (
                f"{count:,} track{'' if count == 1 else 's'}" if count else ""
            )
        self._mark()
        self.view.current = pane.focus_row

    def library_changed(self) -> None:
        """The rows show their text from before until it's read again."""
        if self.pane is not None:
            for row in self.pane.library_changed():
                self.model.notify_row_changed(row)

    def shown(self, entry: Entry | None) -> None:
        """The transport bar shows the track of `entry`."""
        self._shown = entry
        self._mark()

    def state_changed(self, state: State) -> None:
        self._state = state
        if state is State.STOPPED:
            self._shown = None
        self._mark()

    def reveal(self, entry: Entry | None) -> None:
        """Scroll to `entry`, and give it the focus."""
        pane = self.pane
        if pane is None or entry is None or pane.index(entry) < 0:
            return
        pane.focus = pane.anchor = entry
        self.view.current = pane.focus_row
        self.view.reveal += 1

    def _mark(self) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        marker = _MARKERS.get(self._state)
        entry = self._shown if marker is not None else None
        if entry is None:
            entry = live.current
        for row in pane.set_marker(entry, marker or Marker.STOPPED):
            self.model.notify_row_changed(row)

    # From the view

    def _changed_rows(self, pane: PlaylistPane, rows: list[int]) -> None:
        for row in rows:
            self.model.notify_row_changed(row)
        self.view.current = pane.focus_row

    def _press(self, row: int, ctrl: bool, shift: bool) -> None:
        pane = self.pane
        if pane is not None:
            self._changed_rows(pane, pane.press(row, ctrl=ctrl, shift=shift))

    def _release(self, row: int, ctrl: bool, shift: bool) -> None:
        pane = self.pane
        if pane is not None:
            self._changed_rows(pane, pane.release(row, ctrl=ctrl, shift=shift))

    def _menu_opened(self, row: int) -> None:
        pane = self.pane
        if pane is not None:
            self._changed_rows(pane, pane.select_for_menu(row))
            self._show_menu_rating()

    def _selected_tracks(self) -> list[int]:
        """The tracks of the entries selected, each once."""
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return []
        entries = [pane.entries[row] for row in pane.selected_rows()]
        return list(dict.fromkeys(live.playlist.version(e).id for e in entries))

    def _show_menu_rating(self) -> None:
        """The rating the selection has, for the menu."""
        ratings = self.ratings
        self.view.can_rate = ratings is not None and ratings.writable
        self.view.menu_rating = MIXED
        tracks = self._selected_tracks()
        if ratings is None or not tracks:
            return
        found = ratings.ratings_now(tracks)
        different = set(found.values()) if found is not None else set()
        if len(different) == 1:
            self.view.menu_rating = different.pop()

    def _rate(self, rating: int) -> None:
        ratings = self.ratings
        tracks = self._selected_tracks()
        if ratings is not None and ratings.writable and tracks:
            ratings.rate(tracks, rating)

    def _navigate(self, key: str, page: int, shift: bool) -> None:
        pane = self.pane
        if pane is not None:
            self._changed_rows(pane, pane.navigate(key, page, shift=shift))
            if key != "select-all":
                self.view.reveal += 1

    def _activate(self, row: int) -> None:
        """Play the row's entry."""
        live, pane = self.live, self.pane
        entry = pane.entry(row) if pane is not None else None
        if live is not None and entry is not None:
            live.play(entry)

    def _edit(self, action: str) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        if action == "remove":
            rows = pane.removal()
            if rows:
                live.remove(rows)
        elif action == "clear":
            live.clear()
        else:
            # "move-up" or "move-down".
            moved = pane.moved(-1 if action == "move-up" else 1)
            if moved is not None:
                live.move(*moved)
                self.view.reveal += 1

    def _drag_data(
        self, row: int, key: int, title: str, artist: str
    ) -> slint.DataTransfer:
        """What dragging the row carries, made for every row shown: the
        rows it moves are worked out when it's dropped."""
        data = slint.DataTransfer()
        pane = self.pane
        entry = pane.entry(row) if pane is not None else None
        if pane is not None and entry is not None:
            data.user_data = DraggedEntries(lambda: pane.dragged(entry))
            data.plain_text = f"{artist} – {title}" if artist else title
        return data

    def _dropped(self, data: slint.DataTransfer, row: int, copy: bool) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        dragged = data.user_data
        if isinstance(dragged, DraggedEntries):
            rows = dragged.rows()
            if not rows:
                return
            if copy:
                entries = [pane.entries[r] for r in rows]
                live.insert(
                    row, [e.item for e in entries], pinned=[e.pinned for e in entries]
                )
            else:
                live.move(rows, row)
            return
        if isinstance(dragged, DraggedLater):
            dragged = dragged.tracks()
        if isinstance(dragged, DraggedTracks):
            self.actions.insert(dragged.ids, pane.entry(row), pinned=dragged.pinned)
