# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Playlists module: beets' playlists (`roquette.playlists`), the
saved ones and the smart ones, each in a tab, and how much the one
selected has.
"""

from collections.abc import Sequence
from enum import Enum

from roquette.library.service import Collection
from roquette.modules.host import Context
from roquette.modules.rows import counted, format_length
from roquette.playlists.config import PlaylistsConfig, SmartPlaylist
from roquette.playlists.contents import Contents
from roquette.playlists.files import SavedPlaylist


class Tab(Enum):
    SAVED = "saved"
    SMART = "smart"


type Playlist = SavedPlaylist | SmartPlaylist


def same(playlist: Playlist | None, other: Playlist | None) -> bool:
    """Whether they're the same playlist: a file's title may change, as
    another one with its name comes."""
    if isinstance(playlist, SavedPlaylist) and isinstance(other, SavedPlaylist):
        return playlist.path == other.path
    return playlist == other


class Playlists:
    """The playlists of each tab, and the one selected there."""

    def __init__(self, config: PlaylistsConfig) -> None:
        self.config = config
        self.tab = Tab.SAVED
        self._lists: dict[Tab, Sequence[Playlist]] = {
            Tab.SAVED: (),
            Tab.SMART: config.smart,
        }
        self._selected: dict[Tab, Playlist | None] = dict.fromkeys(Tab)

    @property
    def shown(self) -> Sequence[Playlist]:
        """The playlists of the tab shown."""
        return self._lists[self.tab]

    @property
    def selected(self) -> Playlist | None:
        return self._selected[self.tab]

    @property
    def current(self) -> int:
        """The place of the one selected, -1 for none."""
        selected = self.selected
        return next((n for n, p in enumerate(self.shown) if same(p, selected)), -1)

    def is_selected(self, playlist: Playlist | None) -> bool:
        return playlist is not None and same(playlist, self.selected)

    def select(self, place: int) -> None:
        if 0 <= place < len(self.shown):
            self._selected[self.tab] = self.shown[place]

    def navigate(self, key: str, page: int) -> None:
        """Move the selection: "up", "down", "page-up", "page-down",
        "home", "end"; to the first one if there's none."""
        last, current = len(self.shown) - 1, self.current
        moves = {
            "up": current - 1,
            "down": current + 1,
            "page-up": current - max(1, page),
            "page-down": current + max(1, page),
            "end": last,
        }
        target = moves.get(key, 0) if current >= 0 else 0
        self.select(max(0, min(last, target)))

    def set_saved(self, saved: Sequence[SavedPlaylist]) -> None:
        """The saved playlists there are now. The one selected stays so
        while it's there."""
        self._lists[Tab.SAVED] = saved
        selected = self._selected[Tab.SAVED]
        self._selected[Tab.SAVED] = next(
            (playlist for playlist in saved if same(playlist, selected)), None
        )

    def show_saved(self, playlist: SavedPlaylist) -> None:
        """Select a playlist just saved, before it's listed (or not)."""
        self.tab = Tab.SAVED
        self._selected[Tab.SAVED] = playlist

    def message(self) -> str:
        """What's wrong with the tab's playlists, or why there are none; ""
        if all is well."""
        config = self.config
        problem = config.smart_error if self.tab is Tab.SMART else config.locked
        if problem or self.shown:
            return problem
        if self.tab is Tab.SMART:
            return (
                "There are no smart playlists: they're set in"
                " smartplaylist.playlists in the beets config."
            )
        if config.directory is None:
            return config.error or (
                "beets has no directory for playlists: set playlist.playlist_dir"
                " in the beets config."
            )
        return f"There are no playlists in {config.directory}."


def summary(collection: Collection, contents: Contents) -> str:
    """How much a playlist has."""
    there = [entry.item.id for entry in contents.there]
    parts = [counted(len(there), "track")]
    if there:
        wanted, tracks = set(there), collection.index.tracks
        lengths = {
            item_id: tracks.lengths[position]
            for position, item_id in enumerate(tracks.ids)
            if item_id in wanted
        }
        # Without those added since the collection was loaded.
        parts.append(format_length(sum(lengths.get(i, 0.0) for i in there)))
    missing = len(contents.entries) - len(there)
    if missing:
        parts.append(f"{counted(missing, 'file')} not in the library")
    return " · ".join(parts)


def context_of(collection: Collection, track: int) -> Context:
    """A track, its release and its album artist."""
    position = collection.position(track)
    if position is None:
        return Context()
    groups = collection.groups
    artist = collection.index.artists[groups.artists[groups.of_track(position)]]
    release = collection.index.tracks.album_ids[position] or None
    return Context(track=track, release=release, artist=artist or None)
