# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""A watch on the directory of the playlists: `beet` rewrites them as it
moves files, and other programs save them there."""

from collections.abc import Callable
from pathlib import Path

from roquette.library.watch import (
    IN_CLOSE_WRITE,
    IN_CREATE,
    IN_DELETE,
    IN_MOVED_FROM,
    IN_MOVED_TO,
    DirectoryWatch,
)
from roquette.playlists.config import SUFFIXES

_SUFFIXES = tuple(suffix.encode() for suffix in SUFFIXES)


class PlaylistsWatch(DirectoryWatch):
    """Calls `changed` on the event loop after a playlist was written,
    added or removed."""

    def __init__(
        self, directory: Path, changed: Callable[[], None], delay: float = 0.5
    ) -> None:
        self._changed = changed
        mask = IN_CLOSE_WRITE | IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO
        super().__init__(directory, mask, delay)

    def _relevant(self, name: bytes, mask: int) -> bool:
        return name.lower().endswith(_SUFFIXES)

    def _report(self) -> None:
        self._changed()
