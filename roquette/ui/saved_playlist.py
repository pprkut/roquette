# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The entries of a playlist in the Playlists module
(`roquette.ui.entry_view`, its global `PlaylistTracks`): as the live
playlist's, but none is marked as playing.

What's done with them is the module's: a double-click, Return or the
menu's Play plays the playlist from the entry; the menu adds the selection
to the live playlist, or to a saved one. The versions of a recording are
shown, not picked.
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
        self.contents = contents._replace(entries=entries)
        self.update(entries, versions)
        self.show_focus()

    def _selected(self) -> None:
        focus = self.pane.focus if self.pane is not None else None
        if focus is not None and is_there(focus) and self.on_selected is not None:
            self.on_selected(focus)

    def _menu_on(self, entry: Entry | None, version: int | None) -> None:
        self._menu = entry
        self.view.can_play = entry is not None and is_there(entry)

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
