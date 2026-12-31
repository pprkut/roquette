# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Editing a saved playlist in the Playlists module, without a detour
through the live one (`roquette.playlists.editor`): each change is saved
right away, over what the file was before it. If another program wrote it
meanwhile, what it wrote is shown instead.
"""

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from typing import Any

from roquette.library import LibraryError
from roquette.library.service import LibraryService
from roquette.modules.rows import counted
from roquette.playlists import files
from roquette.playlists.contents import Contents
from roquette.playlists.editor import New, PlaylistEditor
from roquette.playlists.files import SavedPlaylist
from roquette.queue.actions import look_up
from roquette.queue.playlist import Entry
from roquette.queue.versions import Versions, choose, follow_best
from roquette.ui.modules import DraggedTracks


class PlaylistEditing:
    """On the event loop. `changed` is called after each change, `failed`
    with why one couldn't be made or saved, `outdated` when the playlist
    is to be read again: a change wasn't saved, or `read_again` was put
    off."""

    def __init__(
        self,
        library: LibraryService,
        playlist: SavedPlaylist,
        contents: Contents,
        versions: Callable[[], Versions],
    ) -> None:
        self.library = library
        self.playlist = playlist
        self.editor = PlaylistEditor(contents)
        self._versions = versions
        self.changed: Callable[[], None] = lambda: None
        self.failed: Callable[[str], None] = lambda message: None
        self.outdated: Callable[[], None] = lambda: None
        # Counts the writes, and how many are on their way.
        self.writes = self._writing = 0
        # Once they're through: whether the playlist is to be read again,
        # and one of them failed.
        self._read = self._failed = False
        # What the file has once they're through.
        self._data = self.editor.data
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def busy(self) -> bool:
        """Whether something is on its way (for the tests)."""
        return bool(self._tasks)

    def leave(self) -> None:
        """No longer shown; what's on its way is still saved."""
        self.changed = lambda: None

    def close(self) -> None:
        """What's being looked up isn't added any more; the writes on
        their way are the library's."""
        self.changed = self.outdated = lambda: None
        for task in self._tasks:
            task.cancel()

    def read_again(self, contents: Contents, writes: int) -> bool:
        """The playlist was read again, since there were `writes`. If
        there's been one meanwhile, that's from before it: it's to be read
        once more then, and nothing changes; whether it did."""
        if self._writing:
            self._read = True
            return False
        if writes != self.writes:
            self.outdated()
            return False
        self.editor.read_again(contents)
        self._data = self.editor.data
        return True

    # The edits

    def remove(self, indices: Sequence[int]) -> None:
        self._edited(self.editor.remove(indices))

    def move(self, indices: Sequence[int], to: int) -> None:
        self._edited(self.editor.move(indices, to))

    def copy(self, indices: Sequence[int], to: int) -> None:
        self._edited(self.editor.copy(indices, to))

    def undo(self) -> None:
        self._edited(self.editor.undo())

    def redo(self) -> None:
        self._edited(self.editor.redo())

    def insert(self, tracks: DraggedTracks, before: Entry | None) -> None:
        """Add tracks, as they'd be added to the live playlist, once their
        files are looked up."""
        versions = self._versions()
        chosen = choose(tracks.ids, tracks.pinned, versions, every=tracks.every)

        async def insert() -> None:
            found = await look_up(self.library, chosen, versions)
            config = self.library.settings.playlists
            new = [
                New(item, row)
                for place, item in found.items()
                if (row := files.new_row(config, item.path, chosen.pinned[place]))
            ]
            left_out = len(found) - len(new)
            if left_out:
                self.failed(
                    f"{counted(left_out, 'track')} can't be in an M3U file: there's"
                    " a line break in the name"
                )
            self._edited(self.editor.insert(new, before))

        self._spawn(insert())

    def pick(self, entry: Entry, version: int) -> None:
        """Pin the entry to a version of its recording."""

        async def pick() -> None:
            items = await self.library.playlist_items([version])
            config = self.library.settings.playlists
            row = files.new_row(config, items[0].path, True) if items else None
            if row is not None:
                self._edited(self.editor.pin(entry, New(items[0], row)))

        self._spawn(pick())

    def can_unpin(self, entry: Entry) -> bool:
        return entry.pinned and entry.item.id in self._versions()

    def unpin(self, entries: Sequence[Entry]) -> None:
        """The entries that can play the best version again."""
        unpinned = [entry for entry in entries if self.can_unpin(entry)]

        async def unpin() -> None:
            versions = self._versions()
            # As if they weren't pinned already.
            free = {Entry(entry.item): entry for entry in unpinned}
            better = await follow_best(self.library, list(free), versions)
            items = {
                entry: better.get(other, entry.item) for other, entry in free.items()
            }
            self._edited(self.editor.unpin(items))

        if unpinned:
            self._spawn(unpin())

    # Saving

    def _edited(self, changed: bool) -> None:
        if not changed:
            return
        before, self._data = self._data, self.editor.data
        self.changed()
        self.writes += 1
        try:
            # On its way from here on: closing waits for it.
            written = self.library.overwrite_playlist(
                self.playlist.path, self._data, before
            )
        except LibraryError as error:
            self.failed(str(error))
            self.outdated()
            return
        self._writing += 1
        self._spawn(self._write(written))

    async def _write(self, written: asyncio.Future[None]) -> None:
        try:
            # It isn't cancelled with this task.
            await asyncio.shield(written)
        except LibraryError as error:
            # Those after it fail too, as the file isn't what they expect.
            if not self._failed:
                changed = isinstance(error, files.PlaylistChanged)
                more = ": your change wasn't saved" if changed else ""
                self.failed(f"{error}{more}")
            self._read = self._failed = True
        finally:
            self._writing -= 1
        if self._read and not self._writing:
            self._read = self._failed = False
            self.outdated()

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
