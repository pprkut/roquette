# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The modules of the main view: each binds a view model to its Slint
component, through the component's global (`TreeModule` in
`tree_module.slint`, …).

A module's Python code is imported when it's first shown
(`roquette.modules.host`); its Slint component is compiled with the
window's, and made only while it's shown (`main_window.slint`). Adding
a module is a file here, its `.slint` file, an entry in `MODULES` and a
line in `main_window.slint`.
"""

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from roquette.modules.host import Follow, Module, ModuleInfo, Services
from roquette.threads import Inbox

if TYPE_CHECKING:
    from roquette.measure import Stopwatch


class DraggedTracks(NamedTuple):
    """What a drag from a module to the live playlist carries."""

    ids: tuple[int, ...]
    # A whole release, pinned to its versions; or a flag for each track.
    pinned: bool | tuple[bool, ...] = False
    # All of them, those of a recording that's there several times too.
    every: bool = False


class DraggedLater(NamedTuple):
    """A drag whose tracks are looked up when it's dropped: a view's
    drag data is made for every row shown, and a row can have many
    tracks (an album artist's); None if they're gone by then."""

    tracks: Callable[[], DraggedTracks | None]


@dataclass(frozen=True, slots=True)
class ModuleUi:
    """What the modules' UI code gets from the window."""

    # The Slint window, for the module's global.
    window: Any
    inbox: Inbox
    stopwatch: "Stopwatch"
    # Repeats the library this many times in the views.
    scale: int = 1
    # The shared thumbnail cache, or None to decode every cover itself.
    thumbnails: Path | None = None
    cover_cache_bytes: int = 32 << 20


class Entry(NamedTuple):
    id: str
    title: str
    # The Python module with `create(services, ui)`.
    code: str
    follows: Follow = Follow.SELECTION


MODULES = (
    Entry("tree", "Tree", "roquette.ui.modules.tree"),
    Entry("browse", "Browse", "roquette.ui.modules.browse"),
    Entry("playlists", "Playlists", "roquette.ui.modules.playlists"),
)


def infos(ui: ModuleUi) -> list[ModuleInfo]:
    """The modules for the host, each imported when it's made."""

    def creator(code: str) -> Callable[[Services], Module]:
        def create(services: Services) -> Module:
            module: Module = importlib.import_module(code).create(services, ui)
            return module

        return create

    return [
        ModuleInfo(entry.id, entry.title, creator(entry.code), entry.follows)
        for entry in MODULES
    ]
