# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The live playlist's pane (`playlist_pane.slint`, its global
`Playlist`): its entries (`roquette.ui.entry_view`), edited through the
live playlist.

- A double-click, Return or the menu's Play plays the entry ("jump to
  track"), on a header the group's first.
- Delete (or Backspace, or the menu) removes the selection; Alt+Up and
  Alt+Down move it an entry; dragging rows moves them where they're
  dropped, with Ctrl copies them there. Tracks dragged from a module are
  added where they're dropped.
- A click on a version pins the entry to it, the menu's Use Best Version
  undoes that. The playing entry keeps its version. A version's menu is its
  track's, but Play plays that version. Below the last row, the menu is
  only about the playlist.
- The entry playing is marked when the transport bar shows it, so a
  track that follows gapless is marked once it's heard; while nothing
  plays, the entry Play would play. The menu's Show Current Track
  scrolls to it.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from roquette.playback.source import State
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist
from roquette.queue.pane import Marker, Texts
from roquette.queue.playlist import Entry
from roquette.threads import Inbox
from roquette.ui.entry_view import EntryView, count_of
from roquette.ui.modules import DraggedTracks

_MARKERS = {State.PLAYING: Marker.PLAYING, State.PAUSED: Marker.PAUSED}


class PlaylistView(EntryView):
    """On the event loop; the live playlist comes later (`set_live`),
    with the library."""

    def __init__(
        self,
        window: Any,
        actions: PlaylistActions,
        inbox: Inbox,
        thumbnails: Path | None = None,
    ) -> None:
        super().__init__(window, window.Playlist, inbox, thumbnails)
        self.actions = actions
        self.live: LivePlaylist | None = None
        self.view.count = ""
        # The entry the transport bar shows, and the engine's state.
        self._shown: Entry | None = None
        self._state = State.STOPPED
        # Asks for a name to save the playlist under (the Playlists module).
        self.on_save: Callable[[], None] | None = None
        # Adds the files of entries, each pinned or not, to the saved
        # playlist chosen in the menu.
        self.on_add: Callable[[list[tuple[bytes, bool]]], None] | None = None
        # What the menu was opened on: an entry, and the version (its
        # track's id) if it was a version's row.
        self._menu: tuple[Entry, int | None] | None = None

    def set_live(self, live: LivePlaylist, texts: Texts) -> None:
        """The live playlist, and the library's reads of its text."""
        self.live = live
        self.set_texts(texts)
        self.changed()

    # From the window

    def changed(self) -> None:
        """The live playlist changed: its entries, the current one, or
        its modes."""
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        self.update(live.playlist.entries, live.versions)
        self.view.count = count_of(pane.entries)
        self._mark()
        self.show_focus()

    def library_changed(self) -> None:
        # The recordings' versions first: the rows shown have them.
        self.changed()
        super().library_changed()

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
        self.show_focus()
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
        self._show_again(pane.set_marker(entry, marker or Marker.STOPPED))

    # From the view

    def _menu_on(self, entry: Entry | None, version: int | None) -> None:
        live = self.live
        self._menu = None
        if live is None or entry is None:
            return
        self.view.can_unpin = bool(self._pinned())
        # The one it plays anyway isn't picked, which would pin it.
        other = version is not None and version != live.playlist.version(entry).id
        self._menu = entry, version if other else None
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

    def _track(self, entry: Entry) -> int:
        live = self.live
        return live.playlist.version(entry).id if live is not None else entry.item.id

    def _pick(self, row: int) -> None:
        live, pane = self.live, self.pane
        version = pane.version(row) if pane is not None else None
        if live is not None and version is not None:
            live.pick(*version)

    def _pinned(self) -> list[Entry]:
        """The entries selected that could play another version, and are
        pinned to theirs."""
        live = self.live
        if live is None:
            return []
        return [e for e in self.selected_entries() if live.can_unpin(e)]

    def _activate(self, row: int) -> None:
        """Play the row's entry; a header's, the first of its group."""
        live, pane = self.live, self.pane
        entry = pane.entry(row) if pane is not None else None
        if live is not None and entry is not None:
            live.play(entry)

    def _act(self, action: str) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        if action == "play":
            self._menu_play()
        elif action == "show-playing":
            self.reveal(self._marked)
        elif action == "use-best":
            live.unpin(self._pinned())
        elif action == "remove":
            entries = pane.removal()
            if entries:
                live.remove(entries)
        elif action == "clear":
            live.clear()
        elif action == "save":
            if self.on_save is not None:
                self.on_save()
        elif action == "add-to-playlist":
            if self.on_add is not None:
                selected = self.selected_entries()
                self.on_add([(e.item.path, e.pinned) for e in selected])
        elif action in ("move-up", "move-down"):
            moved = pane.moved(-1 if action == "move-up" else 1)
            if moved is not None:
                live.move(*moved)
                self.view.reveal += 1

    def _move(self, entries: list[int], to: int, *, copy: bool) -> None:
        live, pane = self.live, self.pane
        if live is None or pane is None:
            return
        if copy:
            copied = [pane.entries[n] for n in entries]
            live.insert(to, [e.item for e in copied], pinned=[e.pinned for e in copied])
        else:
            live.move(entries, to)

    def _insert(self, tracks: DraggedTracks, before: Entry | None) -> None:
        self.actions.insert(
            tracks.ids, before, pinned=tracks.pinned, every=tracks.every
        )
