# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Adding tracks to a saved playlist from the menus of tracks and
releases (`add_to_playlist.slint`), without a detour through the live
playlist.

A menu has the playlists changed last, which are the ones added to last
(so there's nothing to keep), a new one, and any other, chosen in a
dialog with a filter. The list is read when a menu is opened, and after
each addition. What came of it is shown for a few seconds.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from typing import Any, NamedTuple

import slint

from roquette.library import LibraryError
from roquette.library.grouping import fold
from roquette.library.service import LibraryService
from roquette.modules.rows import counted
from roquette.playlists.files import SavedPlaylist, Written, title_of
from roquette.queue.versions import Versions, choose

log = logging.getLogger(__name__)

# The playlists in the menus: they stay short.
RECENT = 8


class _Added(NamedTuple):
    """What's to be added."""

    tracks: int
    # The files, and whether each is pinned to its version.
    files: Callable[[], Awaitable[Sequence[tuple[bytes, bool]]]]


class AddToPlaylist:
    def __init__(self, window: Any, versions: Callable[[], Versions]) -> None:
        self.view: Any = window.AddToPlaylist
        self._versions = versions
        self.library: LibraryService | None = None
        # As read last, the one changed last first; and those in the menus
        # (since one was last opened), and the dialog's.
        self._playlists: list[SavedPlaylist] = []
        self._recent: list[SavedPlaylist] = []
        self._found: list[SavedPlaylist] = []
        self._filter = ""
        self._added: _Added | None = None
        # What's on its way to a new playlist.
        self._saving: set[_Added] = set()
        self._reads = 0
        self._tasks: set[asyncio.Task[None]] = set()
        v = self.view
        v.opened = self._opened
        v.edited = self._edited
        v.navigate = self._navigate
        v.select = self._select
        v.accept = self._accept
        v.cancel = self._close_dialog

    def set_library(self, library: LibraryService) -> None:
        self.library = library
        directory = library.settings.playlists.directory
        self.view.possible = library.writable and directory is not None
        library.on_playlist_written.append(self._refresh)
        self._refresh()

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()

    # What's added, to the target chosen in the menu

    def add_tracks(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None:
        """The tracks, as they'd be added to the live playlist
        (`roquette.modules.host.Actions`)."""
        chosen = choose(ids, pinned, self._versions(), every=every)

        async def files() -> list[tuple[bytes, bool]]:
            assert self.library is not None
            items = await self.library.playlist_items(chosen.ids)
            paths = {item.id: item.path for item in items}
            return [
                (paths[i], pin)
                for i, pin in zip(chosen.ids, chosen.pinned, strict=True)
                if i in paths
            ]

        self._add(_Added(len(chosen.ids), files))

    def add_files(self, files: Sequence[tuple[bytes, bool]]) -> None:
        """The files, each pinned to its version or not: entries of the
        live playlist."""

        async def there() -> Sequence[tuple[bytes, bool]]:
            return files

        self._add(_Added(len(files), there))

    def _add(self, added: _Added) -> None:
        v = self.view
        if not added.tracks or self.library is None:
            return
        target = v.target
        if target == v.new or target == v.other:
            self._open_dialog("new" if target == v.new else "other", added)
        elif 0 <= target < len(self._recent):
            self._spawn(self._add_to(self._recent[target], added))

    async def _add_to(self, playlist: SavedPlaylist, added: _Added) -> None:
        try:
            files = await added.files()
            library = self.library
            assert library is not None
            edited = library.playlist_edited
            if edited is not None and edited.path == playlist.path:
                written = await edited.add(files)
            else:
                written = await library.add_to_playlist(playlist.path, files)
        except (LibraryError, OSError) as error:
            self._notice(str(error), failed=True)
        else:
            self._added_to(playlist.title, len(files), written)

    def _added_to(self, title: str, count: int, written: Written) -> None:
        left_out = written.left_out
        message = f"Added {counted(count - left_out, 'track')} to “{title}”"
        if left_out:
            message += (
                f"; {counted(left_out, 'track')} left out: the file's name can't be"
                " written in a playlist"
            )
        self._notice(message, failed=bool(left_out))

    def _notice(self, message: str, *, failed: bool = False) -> None:
        self.view.failed = failed
        self.view.notice = message[:1].upper() + message[1:]

    # The playlists

    def _opened(self) -> None:
        """A menu is about to be shown, with the playlists read last.

        They only change here: an open menu shows the titles from when it
        was opened, but a click on one does what the entry in its place
        would do now. What's read meanwhile is for the next menu."""
        recent = self._playlists[:RECENT]
        if recent != self._recent:
            self._recent = recent
            self.view.recent = slint.ListModel([p.title for p in recent])
        self._refresh()

    def _refresh(self) -> None:
        if self.library is not None and self.view.possible:
            self._spawn(self._read())

    async def _read(self) -> None:
        self._reads += 1
        read = self._reads
        assert self.library is not None
        try:
            playlists = await self.library.playlists_changed_last()
        except (LibraryError, OSError) as error:
            log.warning("%s", error)
            playlists = []
        if read != self._reads:
            return
        self._playlists = playlists
        if self.view.dialog == "other":
            self._find()

    # The dialog

    def _open_dialog(self, dialog: str, added: _Added) -> None:
        v = self.view
        self._added = added
        self._filter = ""
        v.what = counted(added.tracks, "track")
        v.error = ""
        v.current = -1
        v.dialog = dialog
        if dialog == "other":
            self._find()

    def _close_dialog(self) -> None:
        self._added = None
        self.view.dialog = ""

    def _edited(self, text: str) -> None:
        self.view.error = ""
        if self.view.dialog == "other":
            self._filter = text
            self._find()

    def _find(self) -> None:
        """The playlists with the filter's text in their titles; the one
        selected stays so while it's among them."""
        v = self.view
        current = v.current
        selected = self._found[current] if 0 <= current < len(self._found) else None
        text = fold(self._filter.strip())
        self._found = sorted(
            (p for p in self._playlists if text in fold(p.title)),
            key=lambda playlist: fold(playlist.title),
        )
        v.found = slint.ListModel([playlist.title for playlist in self._found])
        if selected in self._found:
            v.current = self._found.index(selected)
        else:
            v.current = 0 if self._found else -1

    def _navigate(self, key: str) -> None:
        self._select(self.view.current + (-1 if key == "up" else 1))

    def _select(self, index: int) -> None:
        if 0 <= index < len(self._found):
            self.view.current = index

    def _accept(self, text: str) -> None:
        v, added = self.view, self._added
        if added is None or added in self._saving:
            return
        if v.dialog == "new":
            if text.strip():
                # It may take a while: another dialog may be open by then.
                self._saving.add(added)
                self._spawn(self._add_to_new(text, added))
        elif 0 <= v.current < len(self._found):
            playlist = self._found[v.current]
            self._close_dialog()
            self._spawn(self._add_to(playlist, added))

    async def _add_to_new(self, name: str, added: _Added) -> None:
        try:
            files = await added.files()
            library = self.library
            assert library is not None
            written = await library.save_playlist(name, files)
        except (LibraryError, OSError) as error:
            if self._added is added:
                message = str(error)
                self.view.error = message[:1].upper() + message[1:]
            else:
                self._notice(str(error), failed=True)
        else:
            if self._added is added:
                self._close_dialog()
            self._added_to(title_of(written.path), len(files), written)
        finally:
            self._saving.discard(added)

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
