# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Playlists module: beets' playlists (`roquette.playlists`), the
saved ones and the smart ones, each in a tab, and the tracks of the one
selected.

The tracks are a list as an artist's recordings
(`roquette.modules.tracklist`), but in the playlist's order, and a track
is there as often as the playlist has it. Each shows its artist, and is
added pinned to its version if the playlist has it so.
"""

from array import array
from collections import Counter
from collections.abc import Callable, Sequence
from enum import Enum

from roquette.library.service import Collection
from roquette.modules.host import Context
from roquette.modules.rows import counted, format_length
from roquette.modules.tracklist import Tracklist, TracklistTexts
from roquette.modules.tree import Key, Kind, Outline
from roquette.playlists.config import PlaylistsConfig, SmartPlaylist
from roquette.playlists.contents import Contents
from roquette.playlists.files import SavedPlaylist


class Tab(Enum):
    SAVED = "saved"
    SMART = "smart"


type Playlist = SavedPlaylist | SmartPlaylist


def _same(playlist: Playlist | None, other: Playlist | None) -> bool:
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
        return next((n for n, p in enumerate(self.shown) if _same(p, selected)), -1)

    def is_selected(self, playlist: Playlist | None) -> bool:
        return playlist is not None and _same(playlist, self.selected)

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
            (playlist for playlist in saved if _same(playlist, selected)), None
        )

    def show_saved(self, playlist: SavedPlaylist) -> None:
        """Select a playlist just saved, before it's listed (or not)."""
        self.tab = Tab.SAVED
        self._selected[Tab.SAVED] = playlist

    def message(self) -> str:
        """Why the tab has no playlists; "" if it has."""
        config = self.config
        if self.shown:
            return ""
        if self.tab is Tab.SMART:
            return config.smart_error or (
                "There are no smart playlists: they're set in"
                " smartplaylist.playlists in the beets config."
            )
        if config.directory is None:
            return config.error or (
                "beets has no directory for playlists: set playlist.playlist_dir"
                " in the beets config."
            )
        return f"There are no playlists in {config.directory}."


def playlist_outline(
    collection: Collection, contents: Contents, copies: int = 1
) -> tuple[Outline, list[bool]] | None:
    """The tracks of a playlist in its order, for `PlaylistTracks`, and
    whether each is pinned; None if none is in the collection."""
    wanted = set(contents.ids)
    ids = collection.index.tracks.ids
    places = {i: place for place, i in enumerate(ids) if i in wanted}
    # Without the tracks added since the collection was loaded.
    tracks = [
        (places[i], pin)
        for i, pin in zip(contents.ids, contents.pinned, strict=True)
        if i in places
    ]
    if not tracks:
        return None
    positions = array("I", (place for place, _ in tracks))
    # As singletons: they aren't one release's, nor one artist's.
    outline = Outline(
        collection,
        positions,
        array("I", [collection.groups.of_track(positions[0])]),
        array("q", [0]),
        array("I", [0, len(positions)]),
        array("I", [0]),
        array("I", [0, 1]),
        [None],
        max(map(len, collection.versions.values()), default=1),
        copies=max(1, copies),
    )
    return outline, [pin for _, pin in tracks]


def summary(outline: Outline | None, contents: Contents) -> str:
    """How much a playlist has."""
    parts = [counted(len(outline.positions) if outline is not None else 0, "track")]
    if outline is not None:
        lengths = outline.collection.index.tracks.lengths
        parts.append(format_length(sum(lengths[p] for p in outline.positions)))
    if contents.missing:
        files = counted(contents.missing, "file")
        parts.append(f"{files} not in the library")
    return " · ".join(parts)


class PlaylistTracks(Tracklist):
    def __init__(
        self,
        shown: Outline,
        pinned: Sequence[bool],
        texts: TracklistTexts,
        rows_loaded: Callable[[list[int]], None],
    ) -> None:
        self._set(shown, pinned)
        super().__init__(shown, texts, rows_loaded, "")

    def show_playlist_again(self, shown: Outline, pinned: Sequence[bool]) -> None:
        """The library or the playlist changed; as `show_again`."""
        selected = self._selected()
        self._set(shown, pinned)
        # The row selected is what it was before.
        self.current = -1
        self.show_again(shown, "")
        self.current = self.row_of(selected) if selected is not None else -1

    def tracks_of(self, row: int) -> tuple[list[int], bool | tuple[bool, ...]]:
        ids, pinned = super().tracks_of(row)
        if self.kind(row) is Kind.TRACK:
            pinned = self._pinned[self._refs[row] % self.outline.size]
        return ids, pinned

    def place(self, row: int) -> int:
        """The place in the playlist of the row's track, a version's too."""
        track = self.parent(row) if self.kind(row) is Kind.VERSION else row
        return self._refs[track] % self.outline.size

    def playlist(self) -> tuple[list[int], list[bool]]:
        """All the tracks, and whether each is pinned."""
        ids = self.outline.collection.index.tracks.ids
        return [ids[place] for place in self.outline.positions], list(self._pinned)

    def context(self, row: int) -> Context:
        """A track's, or a version's, own release and album artist."""
        track = super().context(row).track
        collection = self.outline.collection
        position = collection.position(track) if track is not None else None
        if position is None:
            return Context()
        groups = collection.groups
        artist = collection.index.artists[groups.artists[groups.of_track(position)]]
        release = collection.index.tracks.album_ids[position] or None
        return Context(track=track, release=release, artist=artist or None)

    def _all_rows(
        self, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        # One for each of the copies.
        for group in range(self.outline.group_count):
            self._release_children(group, kinds, refs, depths)

    def _set(self, shown: Outline, pinned: Sequence[bool]) -> None:
        self._pinned = pinned
        # How many times each track was there before.
        seen: Counter[int] = Counter()
        self._times = array("I")
        for position in shown.positions:
            self._times.append(seen[position])
            seen[position] += 1

    def _key(self, kind: Kind, ref: int) -> Key:
        """A track that's there several times is as many rows, each with
        its versions."""
        key = super()._key(kind, ref)
        if kind is Kind.TRACK or kind is Kind.VERSION:
            offset = ref // self.outline.stride if kind is Kind.VERSION else ref
            return (*key, self._times[offset % self.outline.size])
        return key
