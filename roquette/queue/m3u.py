# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The live playlist saved as an M3U8 file, in `$XDG_STATE_HOME/roquette/`.

The paths are the files' absolute paths, so other players read it.
What only roquette needs goes in a comment line before the path, which
other players ignore:

    #EXTM3U
    #ROQUETTE:item=1234 pinned current
    /mnt/media/Music/Pink Floyd/Wish You Were Here/04 Wish You Were Here.flac

`item` is the id of the beets item, the version that plays: a file that
has moved since (`beet mv` while roquette didn't run) is found by it.
`pinned` pins the entry to that version, `current` is the current entry.
Paths are bytes in beets; ones that aren't UTF-8 are kept as they are
(surrogate escapes).

The file is written a little after each change, on the thread of the
state files, and when roquette closes; atomically, so a crash leaves the
previous one (`roquette.saving`).
"""

import contextlib
import logging
import os
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple, Protocol

from roquette.library.index import PlaylistItem
from roquette.playlists.files import HEADER, TAG
from roquette.queue.playlist import Entry, Playlist
from roquette.queue.versions import Versions, follow_best
from roquette.saving import SAVE_DELAY, LaterFile, StateThread, write_atomically
from roquette.threads import Inbox

log = logging.getLogger(__name__)


class Saved(NamedTuple):
    """An entry as it's saved."""

    path: bytes
    item: int | None = None
    pinned: bool = False
    current: bool = False


def dumps(rows: Iterable[Saved]) -> str:
    lines = [HEADER]
    for row in rows:
        path = os.fsdecode(row.path)
        if "\n" in path or "\r" in path:
            # Can't be written as a line.
            log.warning("not saving %r in the live playlist", path)
            continue
        words = [f"item={row.item}"] if row.item is not None else []
        words += ["pinned"] * row.pinned + ["current"] * row.current
        if words:
            lines.append(TAG + " ".join(words))
        lines.append(path)
    return "\n".join(lines) + "\n"


def parse(text: str, directory: Path) -> list[Saved]:
    """The entries of an M3U file; relative paths are relative to
    `directory`, as M3U has them."""
    rows = []
    words: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(TAG):
            words = stripped[len(TAG) :].split()
            continue
        if stripped.startswith("#"):
            continue
        # As it is: a file's name may start or end with a space.
        path = Path(line)
        if not path.is_absolute():
            path = directory / path
        item = None
        for word in words:
            if word.startswith("item="):
                with contextlib.suppress(ValueError):
                    item = int(word[5:])
        rows.append(
            Saved(os.fsencode(path), item, "pinned" in words, "current" in words)
        )
        words = []
    return rows


def write(path: Path, rows: Iterable[Saved]) -> None:
    """Write the file atomically; blocking."""
    write_atomically(path, dumps(rows), errors="surrogateescape")


def read(path: Path) -> list[Saved]:
    """The entries saved; none if there's no file. Blocking."""
    try:
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return []
    return parse(text, path.parent)


def rows(playlist: Playlist) -> list[Saved]:
    """The playlist's entries to save. A current entry that was removed
    isn't in it: what follows it is current then."""
    current = playlist.current
    if current is not None and playlist.detached:
        current = playlist.following(current, manual=True)
    return [Saved(e.item.path, e.item.id, e.pinned, e is current) for e in playlist]


class Library(Protocol):
    async def playlist_items_by_path(
        self, paths: Sequence[bytes]
    ) -> dict[bytes, PlaylistItem]: ...

    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]: ...


async def entries(
    library: Library, saved: Sequence[Saved], versions: Versions | None = None
) -> tuple[list[Entry], int | None]:
    """The entries of a saved playlist in the library, and the position
    of the current one. An entry is its item if that's still the file,
    else the file's item; else its item, the file moved; files beets
    doesn't know are left out. One that isn't pinned becomes the best of
    its recording's `versions`."""
    by_path = await library.playlist_items_by_path([s.path for s in saved])
    ids = [s.item for s in saved if s.item is not None]
    by_id = {i.id: i for i in await library.playlist_items(ids)} if ids else {}
    found: list[Entry] = []
    current = None
    for row in saved:
        item = by_id.get(row.item) if row.item is not None else None
        if item is None or item.path != row.path:
            item = by_path.get(row.path, item)
        if item is None:
            continue
        if row.current:
            current = len(found)
        found.append(Entry(item, row.pinned))
    if len(found) < len(saved):
        log.warning(
            "%d tracks of the live playlist aren't in the library",
            len(saved) - len(found),
        )
    for entry, better in (await follow_best(library, found, versions or {})).items():
        entry.item = better
    return found, current


class PlaylistFile(LaterFile[Playlist, list[Saved]]):
    """The live playlist's file: written a little after it changed."""

    def __init__(
        self,
        path: Path,
        inbox: Inbox,
        delay: float = SAVE_DELAY,
        *,
        thread: StateThread | None = None,
    ) -> None:
        super().__init__(
            path,
            inbox,
            write,
            rows,
            what="the live playlist",
            thread=thread,
            delay=delay,
        )

    async def load(
        self, library: Library, versions: Versions | None = None
    ) -> tuple[list[Entry], int | None]:
        saved = await self.thread.run(self._inbox, lambda: read(self.path))
        return await entries(library, saved, versions)
