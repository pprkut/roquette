# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The live playlist's pane (`playlist_pane.slint`, its global
`Playlist`): the rows of `roquette.queue.pane`, edited through the live
playlist.

- Entries of a release after one another are grouped under a header with
  its cover; an entry on its own shows its release itself.
- A click selects a row, Ctrl+click adds it to the selection or takes
  it out, Shift+click selects the rows from the last one clicked; the
  arrow and page keys, Home and End too, with Shift; Ctrl+A all. A
  header stands for its group: clicked, dragged, or in the menu.
- A double-click, Return or the menu's Play plays the entry ("jump to
  track"), on a header the group's first.
- Delete (or Backspace, or the menu) removes the selection; Alt+Up and
  Alt+Down move it an entry; dragging rows moves them where they're
  dropped, with Ctrl copies them there. Tracks dragged from a module are
  added where they're dropped.
- The stars of a row rate its track, the menu's Rating the selection.
- An entry whose recording has several versions in the library has a
  triangle, which shows them below it (as Right and Left do); a click on
  one pins the entry to it, the menu's Use Best Version undoes that. The
  playing entry keeps its version. A version's menu is its track's, but
  Play plays that version. Below the last row, the menu is only about the
  playlist.
- The entry playing is marked when the transport bar shows it, so a
  track that follows gapless is marked once it's heard; while nothing
  plays, the entry Play would play. The menu's Show Current Track
  scrolls to it.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import slint

from roquette.library.ratings import Ratings
from roquette.playback.source import State
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist
from roquette.queue.pane import Change, Marker, PlaylistPane, Texts
from roquette.queue.playlist import Entry
from roquette.queue.versions import Versions
from roquette.threads import Inbox
from roquette.ui.models import PlaylistModel
from roquette.ui.modules import DraggedLater, DraggedTracks

# The menu's rating when the entries selected have different ones, or it
# can't be read now.
MIXED = -1

# The decoded covers kept, in bytes, at 1× (36 px): about 270. At 2×,
# four times as much, so that as many fit.
COVER_CACHE_BYTES = 1 << 20

_MARKERS = {State.PLAYING: Marker.PLAYING, State.PAUSED: Marker.PAUSED}


class DraggedEntries(NamedTuple):
    """Rows of the pane dragged: the entries they are once they're
    dropped (the selection, or the row the drag started on)."""

    entries: Callable[[], list[int]]


class PlaylistView:
    """On the event loop; the live playlist comes later (`set_live`),
    with the library."""

    def __init__(
        self,
        window: Any,
        actions: PlaylistActions,
        inbox: Inbox,
        thumbnails: Path | None = None,
    ) -> None:
        """`inbox` brings the covers from their worker."""
        self.window = window
        self.view: Any = window.Playlist
        self.inbox = inbox
        self.thumbnails = thumbnails
        self.actions = actions
        self.live: LivePlaylist | None = None
        self.pane: PlaylistPane | None = None
        self.ratings: Ratings | None = None
        self.model = PlaylistModel()
        # Given to Slint empty, then filled (see LazyModel).
        self.view.rows = self.model
        self.view.count = ""
        # The entry the transport bar shows, and the engine's state.
        self._shown: Entry | None = None
        self._state = State.STOPPED
        # The recordings' versions the pane has.
        self._versions: Versions | None = None
        # What the menu was opened on: an entry, and the version (its
        # track's id) if it was a version's row.
        self._menu: tuple[Entry, int | None] | None = None

        v = self.view
        v.press = self._press
        v.release = self._release
        v.menu_opened = self._menu_opened
        v.menu_play = self._menu_play
        v.rate = self._rate
        v.rate_row = self._rate_row
        v.activate = self._activate
        v.navigate = self._navigate
        v.edit = self._edit
        v.toggle = self._toggle
        v.pick = self._pick
        v.unpin = self._unpin
        v.drag_data = self._drag_data
        v.drop_row = self._drop_row
        v.dropped = self._dropped
        v.show_playing = lambda: self.reveal(self._marked)

    def set_ratings(self, ratings: Ratings) -> None:
        """What reads and sets the ratings: the library."""
        self.ratings = ratings
        self.view.can_rate = ratings.writable

    def set_live(self, live: LivePlaylist, texts: Texts) -> None:
        """The live playlist, and the library's reads of its text."""
        self.live = live
        self.pane = pane = PlaylistPane(texts, self.model.rows_loaded)
        # Pillow is imported here, once the window is shown (and has its
        # scale).
        from roquette.ui.covers import ReleaseCovers

        scale = self.window.scale_factor
        self.model.covers = ReleaseCovers(
            round(self.window.Theme.playlist_cover_size * scale),
            self.thumbnails,
            self.inbox,
            round(COVER_CACHE_BYTES * max(1.0, scale) ** 2),
            pane.cover_loaded,
        )
        self.model.pane = pane
        self.changed()

    def close(self) -> None:
        if self.pane is not None:
            self.pane.close()
        if self.model.covers is not None:
            self.model.covers.close()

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

    # From the window

    def changed(self) -> None:
        """The live playlist changed: its entries, the current one, or
        its modes."""
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        known, self._versions = self._versions, live.versions
        change = pane.update(live.playlist.entries, live.versions)
        if change is not None:
            self._rows_changed(change)
        if live.versions is not known:
            # A row has a triangle if its track has other versions.
            for row in pane.around_shown():
                self.model.notify_row_changed(row)
        count = len(pane.entries)
        self.view.count = f"{count:,} track{'' if count == 1 else 's'}" if count else ""
        self._mark()
        self._show_focus(pane)

    def _rows_changed(self, change: Change) -> None:
        self.model.rows_changed(change.start, -change.removed)
        self.model.rows_changed(change.start, change.inserted)

    def _show_focus(self, pane: PlaylistPane) -> None:
        self.view.current_top = pane.focus_top
        self.view.current_last = pane.focus_last
        self.view.current = pane.focus_row

    def library_changed(self) -> None:
        """The rows show their text from before until it's read again."""
        if self.model.covers is not None:
            self.model.covers.retry()
        # The recordings' versions first: the rows shown have them.
        self.changed()
        if self.pane is not None:
            for row in self.pane.library_changed():
                self.model.notify_row_changed(row)

    def statistics_changed(self, ids: Sequence[int]) -> None:
        """The tracks `ids` were rated, or a play of them was counted."""
        if self.pane is not None:
            for row in self.pane.statistics_changed(ids):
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
        """Scroll to `entry`, in the middle of the pane, and give it the
        focus."""
        pane = self.pane
        if pane is None or entry is None or pane.index(entry) < 0:
            return
        pane.focus, pane.anchor = entry, [entry]
        self._show_focus(pane)
        self.view.centre += 1

    @property
    def _marked(self) -> Entry | None:
        return self.pane.marked if self.pane is not None else None

    def _mark(self) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        marker = _MARKERS.get(self._state)
        entry = self._shown if marker is not None else None
        if entry is None:
            entry = live.current
        # A track removed while it plays isn't in the pane.
        self.view.can_show = pane.index(entry) >= 0
        for row in pane.set_marker(entry, marker or Marker.STOPPED):
            self.model.notify_row_changed(row)

    # From the view

    def _changed_rows(self, pane: PlaylistPane, rows: list[int]) -> None:
        for row in rows:
            self.model.notify_row_changed(row)
        self._show_focus(pane)

    def _press(self, row: int, ctrl: bool, shift: bool) -> None:
        pane = self.pane
        if pane is not None:
            self._changed_rows(pane, pane.press(row, ctrl=ctrl, shift=shift))

    def _release(self, row: int, ctrl: bool, shift: bool) -> None:
        pane = self.pane
        if pane is not None:
            self._changed_rows(pane, pane.release(row, ctrl=ctrl, shift=shift))

    def _menu_opened(self, row: int) -> None:
        """On a row, or below the last one (-1), which leaves the selection
        as it is."""
        live, pane = self.live, self.pane
        entry = pane.entry(row) if pane is not None else None
        self._menu = None
        self.view.menu_on_row = entry is not None
        if live is None or pane is None or entry is None:
            return
        self._changed_rows(pane, pane.select_for_menu(row))
        self._show_menu_rating()
        self.view.can_unpin = bool(self._pinned())
        version = pane.version(row)
        # The one it plays anyway isn't picked, which would pin it.
        other = version is not None and version[1] != live.playlist.version(entry).id
        self._menu = entry, version[1] if version is not None and other else None
        self.view.can_play = not other or live.changeable(entry)

    def _menu_play(self) -> None:
        """Play what the menu was opened on; the rows may have changed
        since."""
        live, pane = self.live, self.pane
        if live is None or pane is None or self._menu is None:
            return
        entry, version = self._menu
        if pane.index(entry) < 0:
            return
        if version is None:
            live.play(entry)
        else:
            live.pick(entry, version, play=True)

    def _selected_tracks(self) -> list[int]:
        """The tracks of the entries selected, each once."""
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return []
        entries = [pane.entries[n] for n in pane.selected_indices()]
        return list(dict.fromkeys(live.playlist.version(e).id for e in entries))

    def _show_menu_rating(self) -> None:
        """The rating the selection has, for the menu."""
        ratings = self.ratings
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

    def _rate_row(self, row: int, rating: int) -> None:
        """Rate the row's track, selected or not."""
        ratings, live = self.ratings, self.live
        entry = self.pane.entry(row) if self.pane is not None else None
        if (
            ratings is not None
            and ratings.writable
            and live is not None
            and entry is not None
        ):
            ratings.rate([live.playlist.version(entry).id], rating)

    # The versions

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
        self._changed_rows(pane, pane.select_for_menu(row))
        self.view.reveal += 1

    def _pick(self, row: int) -> None:
        """Have the entry play the version in the row."""
        live, pane = self.live, self.pane
        version = pane.version(row) if pane is not None else None
        if live is not None and version is not None:
            live.pick(*version)

    def _pinned(self) -> list[Entry]:
        """The entries selected that could play another version, and are
        pinned to theirs."""
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return []
        entries = [pane.entries[n] for n in pane.selected_indices()]
        return [e for e in entries if live.can_unpin(e)]

    def _unpin(self) -> None:
        if self.live is not None:
            self.live.unpin(self._pinned())

    def _navigate(self, key: str, page: int, shift: bool) -> None:
        pane = self.pane
        if pane is not None and key in ("left", "right"):
            if pane.is_expanded(pane.focus) == (key == "left"):
                self._toggle(pane.focus_row)
            return
        if pane is not None:
            self._changed_rows(pane, pane.navigate(key, page, shift=shift))
            if key != "select-all":
                self.view.reveal += 1

    def _activate(self, row: int) -> None:
        """Play the row's entry; a header's, the first of its group."""
        live, pane = self.live, self.pane
        entry = pane.entry(row) if pane is not None else None
        if live is not None and entry is not None:
            live.play(entry)

    def _edit(self, action: str) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        if action == "remove":
            entries = pane.removal()
            if entries:
                live.remove(entries)
        elif action == "clear":
            live.clear()
        else:
            # "move-up" or "move-down".
            moved = pane.moved(-1 if action == "move-up" else 1)
            if moved is not None:
                live.move(*moved)
                self.view.reveal += 1

    def _drag_data(self, row: int, key: int, title: str) -> slint.DataTransfer:
        """What dragging the row carries, made for every row shown: the
        rows it moves are worked out when it's dropped."""
        data = slint.DataTransfer()
        pane = self.pane
        entries = pane.row_entries(row) if pane is not None else []
        if pane is not None and entries:
            entry, header = entries[0], len(entries) > 1
            data.user_data = DraggedEntries(lambda: pane.dragged(entry, header))
            data.plain_text = pane.plain_text(row)
        return data

    def _drop_row(self, position: float) -> int:
        """The row something dropped at `position` (in rows) goes before."""
        return self.pane.drop_at(position)[1] if self.pane is not None else 0

    def _dropped(self, data: slint.DataTransfer, position: float, copy: bool) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        at, _ = pane.drop_at(position)
        dragged = data.user_data
        if isinstance(dragged, DraggedEntries):
            moved = dragged.entries()
            if not moved:
                return
            if copy:
                entries = [pane.entries[n] for n in moved]
                live.insert(
                    at, [e.item for e in entries], pinned=[e.pinned for e in entries]
                )
            else:
                live.move(moved, at)
            return
        if isinstance(dragged, DraggedLater):
            dragged = dragged.tracks()
        if isinstance(dragged, DraggedTracks):
            before = pane.entries[at] if at < len(pane.entries) else None
            self.actions.insert(dragged.ids, before, pinned=dragged.pinned)
