# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The entries of a playlist in the Playlists module
(`roquette.ui.entry_view`, its global `PlaylistTracks`): as the live
playlist's, but none is marked as playing.

What's done with them is the module's: a double-click, Return or the
menu's Play plays the playlist from the entry; the menu adds the selection
to the live playlist, or to a saved one. The versions of a recording are
shown, not picked.

While the playlist is edited (`roquette.ui.playlist_editing`) it's changed
as the live one is: Delete, Alt+Up and Alt+Down, dragging, dropping, the
menu's Remove and Use Best Version, and a click on a version.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from roquette.library.service import LibraryService
from roquette.playlists.contents import Contents, is_there, keep_entries
from roquette.queue.playlist import Entry
from roquette.queue.versions import Versions
from roquette.threads import Inbox
from roquette.ui.entry_view import EntryView
from roquette.ui.modules import DraggedTracks
from roquette.ui.playlist_editing import PlaylistEditing


class SavedPlaylistView(EntryView):
    def __init__(
        self,
        window: Any,
        library: LibraryService,
        inbox: Inbox,
        thumbnails: Path | None = None,
    ) -> None:
        super().__init__(window, window.PlaylistTracks, inbox, thumbnails)
        self.contents = Contents([])
        # The playlist is to be played from the entry; the entries, all in
        # the library, are to be added: "append", "play-next" or
        # "add-to-playlist"; one was selected.
        self.on_play: Callable[[Entry], None] | None = None
        self.on_add: Callable[[Sequence[Entry], str], None] | None = None
        self.on_selected: Callable[[Entry], None] | None = None
        self._menu: Entry | None = None
        self.editing: PlaylistEditing | None = None
        self.set_ratings(library)
        self.set_texts(library)
        assert self.pane is not None
        self.pane.fixed = True

    def show(self, contents: Contents, versions: Versions) -> None:
        """Another playlist, from its first entry."""
        # Rows of another height, or none: Slint has it at the top then.
        self.update([], versions)
        self.view.content_y = 0.0
        self.contents = contents
        self.update(contents.entries, versions)
        self.show_focus()

    def show_again(self, contents: Contents, versions: Versions) -> None:
        """The playlist was read again: its selection stays, and what's
        shown of it."""
        entries = keep_entries(self.contents.entries, contents.entries)
        self.changed(contents._replace(entries=entries), versions)

    def changed(self, contents: Contents, versions: Versions) -> None:
        """The playlist's entries now, those that were there the same
        ones, if maybe with another version."""
        self.contents = contents
        self.update(contents.entries, versions)
        self.show_focus()
        self._show_all_again()

    def edit(self, editing: PlaylistEditing | None) -> None:
        """Edit the playlist shown, or only show it."""
        self.editing = editing
        if self.pane is not None:
            self.pane.fixed = editing is None
        self._show_all_again()

    def _show_all_again(self) -> None:
        if self.pane is not None:
            self._show_again(self.pane.around_shown())

    def _every(self) -> bool:
        # Not a smart one's, which has no file.
        return self.contents.file is not None

    def _selected(self) -> None:
        focus = self.pane.focus if self.pane is not None else None
        if focus is not None and is_there(focus) and self.on_selected is not None:
            self.on_selected(focus)

    def _menu_on(self, entry: Entry | None, version: int | None) -> None:
        self._menu = entry
        self.view.can_play = entry is not None and is_there(entry)
        editing = self.editing
        self.view.can_unpin = editing is not None and any(
            map(editing.can_unpin, self.selected_entries())
        )

    def _activate(self, row: int) -> None:
        self._play(self.pane.entry(row) if self.pane is not None else None)

    def _play(self, entry: Entry | None) -> None:
        if entry is not None and is_there(entry) and self.on_play is not None:
            self.on_play(entry)

    def _act(self, action: str) -> None:
        if action == "play":
            # The entries may have changed since the menu was opened.
            if self._menu in self.contents.entries:
                self._play(self._menu)
        elif action in ("append", "play-next", "add-to-playlist"):
            entries = [entry for entry in self.selected_entries() if is_there(entry)]
            if entries and self.on_add is not None:
                self.on_add(entries, action)
        else:
            self._edit_act(action)

    # Editing

    def _edit_act(self, action: str) -> None:
        editing, pane = self.editing, self.pane
        if editing is None or pane is None:
            return
        if action == "remove":
            entries = pane.removal()
            if entries:
                editing.remove(entries)
        elif action == "use-best":
            editing.unpin(self.selected_entries())
        elif action in ("move-up", "move-down"):
            moved = pane.moved(-1 if action == "move-up" else 1)
            if moved is not None:
                editing.move(*moved)
                self.view.reveal += 1

    def _pick(self, row: int) -> None:
        version = self.pane.version(row) if self.pane is not None else None
        if self.editing is not None and version is not None:
            self.editing.pick(*version)

    def _move(self, entries: list[int], to: int, *, copy: bool) -> None:
        if self.editing is None:
            return
        if copy:
            self.editing.copy(entries, to)
        else:
            self.editing.move(entries, to)

    def _insert(self, tracks: DraggedTracks, before: Entry | None) -> None:
        if self.editing is not None:
            self.editing.insert(tracks, before)
