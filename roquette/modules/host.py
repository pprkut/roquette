# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The module host: the modules of the main view, and what it gives them.

A module is a way of looking at the music (docs/PLAN.md, "Modules"): a
view model in plain Python and a Slint component, which the UI binds
together in a subclass of `Module`. The host knows the modules by their
`ModuleInfo` and gives each one, through its `Services`:

- the library (read-only, the service's reads) and its collection;
- the context: the track, release or album artist the user is looking
  at, the selection or the playing track as the module follows, or one
  pinned for the module;
- actions on the live playlist (append, play next, replace).

Modules are lazy: one is created (and its code imported, by its
`create`) when it's first shown. Only the module shown gets updates; a
hidden one gets what changed meanwhile (the collection, its context)
when it's shown again, and drops its caches once it has been hidden for
`DROP_AFTER` seconds. A module may show another one beside it
(`Services.show_beside`), which then counts as shown too. There's no
Slint here.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Protocol

from roquette.memory import trim

if TYPE_CHECKING:
    from roquette.library.service import Collection, LibraryService

log = logging.getLogger(__name__)

# How long a hidden module keeps its caches (covers, fetched articles).
DROP_AFTER = 60.0


@dataclass(frozen=True, slots=True)
class Context:
    """What the user is looking at: a track, a release (a beets album's
    id), an album artist (the name, as beets has it); any of them may be
    unknown. A track's context has its release and album artist too."""

    track: int | None = None
    release: int | None = None
    artist: str | None = None


class Follow(Enum):
    """What a module's context is, unless one is pinned."""

    # What's selected in the module that was used last.
    SELECTION = "selection"
    # The playing track (none while nothing plays).
    PLAYBACK = "playback"


class Actions(Protocol):
    """What modules can do to the live playlist. `ids` are tracks, in
    the order they're added; `pinned` keeps them to these versions (a
    whole release or medium, docs/PLAN.md, "Recording versions"): all
    of them, or each one whose flag (in the order of `ids`) is set.
    Of a recording there several times, unpinned, one track is added;
    with `every`, all are."""

    def append(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = None,
        if_stopped: bool = False,
        every: bool = False,
    ) -> None:
        """Add the tracks at the end; play the one at `play` (with
        `if_stopped`, only if nothing plays or is paused)."""

    def play_next(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None:
        """Add the tracks after the current one."""

    def replace(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = 0,
        every: bool = False,
    ) -> None:
        """Replace the live playlist with the tracks; play the one at
        `play`."""

    @property
    def stopped(self) -> bool:
        """Whether nothing plays or is paused."""

    def jump(
        self,
        ids: Sequence[int],
        play: int,
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> bool:
        """Play the track at `play` if the live playlist is just what
        `replace` with the tracks would make it; whether it is."""

    def files(self) -> list[tuple[bytes, bool]]:
        """The files of the live playlist's entries, and whether each is
        pinned to its version."""


class AddTracks(Protocol):
    def __call__(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None: ...


class Services:
    """What the host gives a module."""

    def __init__(self, host: "ModuleHost", module: str) -> None:
        self._host = host
        self._module = module

    @property
    def library(self) -> "LibraryService":
        return self._host.library

    @property
    def collection(self) -> "Collection":
        return self._host.collection

    @property
    def actions(self) -> Actions:
        return self._host.actions

    @property
    def add_to_playlist(self) -> AddTracks:
        """Adds tracks, as `Actions` has them, to the saved playlist
        chosen in the menu."""
        return self._host.add_to_playlist

    @property
    def context(self) -> Context | None:
        """The module's context now."""
        return self._host.context_of(self._module)

    def select(self, context: Context | None) -> None:
        """The module's selection changed: the context of the modules
        that follow the selection."""
        self._host.select(context)

    def follow(self, follow: Follow) -> None:
        self._host.follow(self._module, follow)

    def pin(self, context: Context | None) -> None:
        """Keep the module's context at `context` (None: follow again)."""
        self._host.pin(self._module, context)

    def show_beside(self, other: str | None) -> "Module | None":
        """Show the module `other`, made if need be, in the view of this
        one, whenever this one is shown; None: no longer."""
        return self._host.show_beside(self._module, other)


class Module:
    """A module of the main view; the UI's subclasses bind a view model
    to their Slint component. The host calls these on the event loop."""

    def __init__(self, services: Services) -> None:
        self.services = services

    def shown(self) -> None:
        """The module is shown (after its first `collection_changed`)."""

    def hidden(self) -> None:
        """Another module is shown: stop work that's only for the screen."""

    def drop_caches(self) -> None:
        """Hidden for a while: let go of what can be had again."""

    def collection_changed(self, collection: "Collection") -> None:
        """The library's collection, first or after an outside change."""

    def context_changed(self, context: Context | None) -> None:
        """The module's context (`Services.context`) changed."""

    def rated(self, ids: Sequence[int]) -> None:
        """The tracks `ids` were rated; hidden modules hear of it too."""

    def played(self, ids: Sequence[int]) -> None:
        """Plays of the tracks `ids` were counted; as `rated`."""

    def close(self) -> None:
        """roquette closes."""


@dataclass(frozen=True, slots=True)
class ModuleInfo:
    id: str
    title: str
    # Makes the module, importing its code; called when it's first shown.
    create: Callable[[Services], Module]
    # The context the module has, unless one is pinned.
    follows: Follow = Follow.SELECTION


class ModuleHost:
    def __init__(
        self,
        modules: Sequence[ModuleInfo],
        actions: Actions,
        add_to_playlist: AddTracks,
        *,
        drop_after: float = DROP_AFTER,
    ) -> None:
        if not modules:
            raise ValueError("there are no modules")
        self.infos = list(modules)
        self.actions = actions
        self.add_to_playlist = add_to_playlist
        self.drop_after = drop_after
        self._library: LibraryService | None = None
        self._collection: Collection | None = None
        self._current = self.infos[0].id
        self._modules: dict[str, Module] = {}
        # What a module was last told, to tell it only what changed.
        self._seen_collection: dict[str, Collection] = {}
        self._seen_context: dict[str, Context | None] = {}
        self._selection: Context | None = None
        self._playing: Context | None = None
        self._follows: dict[str, Follow] = {}
        self._pinned: dict[str, Context] = {}
        self._drops: dict[str, asyncio.TimerHandle] = {}
        # The module each one shows beside it.
        self._beside: dict[str, str] = {}

    @property
    def ids(self) -> list[str]:
        return [info.id for info in self.infos]

    @property
    def current(self) -> str:
        """The module shown (or to be shown once the library is open)."""
        return self._current

    @property
    def library(self) -> "LibraryService":
        if self._library is None:
            raise RuntimeError("the library isn't open yet")
        return self._library

    @property
    def collection(self) -> "Collection":
        if self._collection is None:
            raise RuntimeError("the library isn't loaded yet")
        return self._collection

    def module(self, module: str) -> Module | None:
        """The module, if it has been made."""
        return self._modules.get(module)

    @property
    def shown(self) -> Module | None:
        return self._modules.get(self._current)

    def open(self, library: "LibraryService", collection: "Collection") -> None:
        """The library is open: the module shown is made."""
        self._library = library
        self._collection = collection
        self._update_shown()

    def set_collection(self, collection: "Collection") -> None:
        """The library changed: the module shown hears of it now, the
        others when they're shown."""
        self._collection = collection
        self._update_shown()

    def show(self, module: str) -> None:
        if module not in self.ids:
            raise ValueError(f"no module {module!r}")
        if module == self._current:
            return
        before = self._visible
        self._current = module
        self._visible_changed(before)

    def show_beside(self, module: str, other: str | None) -> Module | None:
        if other is not None and (other not in self.ids or other == module):
            raise ValueError(f"no module {other!r} to show beside {module!r}")
        before = self._visible
        if other is None:
            self._beside.pop(module, None)
        else:
            self._beside[module] = other
        self._visible_changed(before)
        return self._modules.get(other) if other is not None else None

    def close(self) -> None:
        for drop in self._drops.values():
            drop.cancel()
        self._drops.clear()
        for module in self._modules.values():
            module.close()
        self._modules.clear()

    def rated(self, ids: Sequence[int]) -> None:
        """The ratings of the tracks `ids` changed."""
        for module in self._modules.values():
            module.rated(ids)

    def played(self, ids: Sequence[int]) -> None:
        """Plays of the tracks `ids` were counted."""
        for module in self._modules.values():
            module.played(ids)

    # The context

    def context_of(self, module: str) -> Context | None:
        pinned = self._pinned.get(module)
        if pinned is not None:
            return pinned
        if self._follow_of(module) is Follow.PLAYBACK:
            return self._playing
        return self._selection

    def select(self, context: Context | None) -> None:
        self._selection = context
        self._update_context()

    def playing(self, context: Context | None) -> None:
        """The playing track's context, or None when nothing plays."""
        self._playing = context
        self._update_context()

    def follow(self, module: str, follow: Follow) -> None:
        self._follows[module] = follow
        self._update_context()

    def pin(self, module: str, context: Context | None) -> None:
        if context is None:
            self._pinned.pop(module, None)
        else:
            self._pinned[module] = context
        self._update_context()

    # Internals

    def _follow_of(self, module: str) -> Follow:
        follow = self._follows.get(module)
        if follow is not None:
            return follow
        return next(i.follows for i in self.infos if i.id == module)

    @property
    def _visible(self) -> list[str]:
        """The module shown, and the one beside it."""
        beside = self._beside.get(self._current)
        return [self._current] if beside is None else [self._current, beside]

    def _visible_changed(self, before: list[str]) -> None:
        now = self._visible
        for name in before:
            module = self._modules.get(name)
            if name not in now and module is not None:
                module.hidden()
                self._schedule_drop(name, module)
        for name in now:
            if name not in before:
                drop = self._drops.pop(name, None)
                if drop is not None:
                    drop.cancel()
                self._update(name, shown=True)

    def _update_shown(self) -> None:
        for name in self._visible:
            self._update(name)

    def _update(self, name: str, *, shown: bool = False) -> None:
        """Make the module if it isn't yet, and tell it what changed since
        it was last told."""
        collection = self._collection
        if collection is None or self._library is None:
            return
        module = self._modules.get(name)
        if module is None:
            info = next(i for i in self.infos if i.id == name)
            module = info.create(Services(self, name))
            self._modules[name] = module
            shown = True
        if self._seen_collection.get(name) is not collection:
            self._seen_collection[name] = collection
            module.collection_changed(collection)
        self._update_context_of(name)
        if shown:
            module.shown()

    def _update_context(self) -> None:
        for name in self._visible:
            self._update_context_of(name)

    def _update_context_of(self, name: str) -> None:
        module = self._modules.get(name)
        if module is None:
            return
        context = self.context_of(name)
        if name in self._seen_context and self._seen_context[name] == context:
            return
        self._seen_context[name] = context
        module.context_changed(context)

    def _schedule_drop(self, name: str, module: Module) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def drop() -> None:
            self._drops.pop(name, None)
            if name not in self._visible:
                module.drop_caches()
                trim()

        self._drops[name] = loop.call_later(self.drop_after, drop)
