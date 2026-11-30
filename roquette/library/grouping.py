# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The collection's grouping: album artist, release, medium, track.

The index's tracks are in the collection's order (album artist,
release, disc, track), so a release is a run of tracks, and so is each
of its media. A group is therefore a range of the track list, kept as
columns too: where each group starts, its `album_id` and album artist.
Releases are beets albums (`album_id`), so a same-named album and
single stay apart; an album artist's singletons are a group of their
own (`album_id` 0), after the artist's releases, whatever their `album`
tag (the index's order, `roquette.library.index`). Media are found when
asked for, from the tracks' discs.

The tree shows the groups by the artists credited with them
(`ArtistGroups`), by MusicBrainz id: a release of two artists is under
each of them. An artist's releases are by date, the newest first, then
title, whether they're its own or shared; its singletons, from all
their groups, follow by title. Various Artists come first, without a
letter, as in Amarok 1.4; then artists are by the letter of their sort
name (`letter`: "#" for a digit or a sign, first), then their sort name
and name, both without accents or case; the releases and singletons
without ids (`UNKNOWN`) come last.
"""

import unicodedata
from array import array
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import NamedTuple

from roquette.library.index import UNKNOWN, Credits, Releases, Tracks


class Medium(NamedTuple):
    """Tracks `start` to `stop` (exclusive) of the index."""

    disc: int
    start: int
    stop: int


@dataclass(frozen=True, slots=True)
class Groups:
    """Group `n` is tracks `starts[n]` to `starts[n + 1]` of the index."""

    starts: array[int] = field(default_factory=lambda: array("I", [0]))
    album_ids: array[int] = field(default_factory=lambda: array("q"))
    artists: array[int] = field(default_factory=lambda: array("I"))

    def __len__(self) -> int:
        return len(self.album_ids)

    def tracks(self, group: int) -> range:
        return range(self.starts[group], self.starts[group + 1])

    def of_track(self, position: int) -> int:
        """The group of the track at `position` in the index."""
        return bisect_right(self.starts, position, hi=len(self)) - 1

    def of_album(self, album_id: int) -> int | None:
        """The group of a release, or None if it has no tracks."""
        if not album_id:
            return None
        try:
            return self.album_ids.index(album_id)
        except ValueError:
            return None


def group(tracks: Tracks) -> Groups:
    groups = Groups()
    album_ids, artists = tracks.album_ids, tracks.artists
    for position in range(len(tracks)):
        album_id, artist = album_ids[position], artists[position]
        # The same release, or singletons of the same album artist.
        if (
            position
            and album_id == album_ids[position - 1]
            and (album_id or artist == artists[position - 1])
        ):
            continue
        if position:
            groups.starts.append(position)
        groups.album_ids.append(album_id)
        groups.artists.append(artist)
    if len(tracks):
        groups.starts.append(len(tracks))
    return groups


def media(tracks: Tracks, groups: Groups, group: int) -> list[Medium]:
    """A release's media; none for singletons."""
    if not groups.album_ids[group]:
        return []
    found: list[Medium] = []
    span = groups.tracks(group)
    begin = span.start
    discs = tracks.discs
    for position in range(span.start + 1, span.stop + 1):
        if position == span.stop or discs[position] != discs[begin]:
            found.append(Medium(discs[begin], begin, position))
            begin = position
    return found


@dataclass(frozen=True, slots=True)
class ArtistGroups:
    """The credited artists (`Credits` numbers) in the tree's order, and
    what's theirs: artist `n`'s releases are the groups `releases[
    release_starts[n] : release_starts[n + 1]]`, its singletons the
    index positions `singletons[singleton_starts[n] : …]`."""

    artists: array[int] = field(default_factory=lambda: array("I"))
    # Each one's letter, for the tree's separators: "" for `UNKNOWN`,
    # None for Various Artists, which have none.
    letters: list[str | None] = field(default_factory=list)
    release_starts: array[int] = field(default_factory=lambda: array("I", [0]))
    releases: array[int] = field(default_factory=lambda: array("I"))
    singleton_starts: array[int] = field(default_factory=lambda: array("I", [0]))
    singletons: array[int] = field(default_factory=lambda: array("I"))

    def __len__(self) -> int:
        return len(self.artists)

    def of_artist(self, n: int) -> tuple[array[int], array[int]]:
        """Artist `n`'s release groups and singleton positions."""
        releases = self.releases[self.release_starts[n] : self.release_starts[n + 1]]
        start, stop = self.singleton_starts[n], self.singleton_starts[n + 1]
        return releases, self.singletons[start:stop]


# MusicBrainz' artist of compilations.
VARIOUS_ARTISTS = "89ad4ac3-39f7-470e-963a-56509c546377"


def fold(text: str) -> str:
    """Text without accents or case, to sort and find letters by."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def letter(sort: str) -> str:
    """The letter an artist's sort name is under: its first, without its
    accent ("É" is "E"), or "#" for a digit or a sign."""
    folded = fold(sort).lstrip()
    if folded and folded[0].isalpha():
        return folded[0].upper()[0]
    return "#"


def by_artist(
    tracks: Tracks, releases: Releases, credits: Credits, groups: Groups
) -> ArtistGroups:
    group_of = {
        groups.album_ids[g]: g for g in range(len(groups)) if groups.album_ids[g]
    }
    theirs: dict[int, list[tuple[int, int]]] = {}
    for n, album_id in enumerate(releases.ids):
        group = group_of.get(album_id)
        if group is None:
            continue
        for artist in credits.of_release(n):
            theirs.setdefault(artist, []).append((credits.ranks[n], group))
    position_of = {
        tracks.ids[p]: p for p in range(len(tracks)) if not tracks.album_ids[p]
    }
    singles: dict[int, list[int]] = {}
    for n, item_id in enumerate(credits.singletons):
        position = position_of.get(item_id)
        if position is None:
            continue
        for artist in credits.of_singleton(n):
            singles.setdefault(artist, []).append(position)

    def letter_of(artist: int) -> str | None:
        if credits.mbids[artist] == VARIOUS_ARTISTS:
            return None
        return "" if artist == UNKNOWN else letter(credits.sorts[artist])

    def order(artist: int) -> tuple[int, str, str, str, str, str]:
        name = credits.names[artist]
        # Various Artists first, the unknown artist last.
        place = 0 if credits.mbids[artist] == VARIOUS_ARTISTS else 1
        place = 2 if artist == UNKNOWN else place
        # "#" first: "" sorts before the letters.
        group = (letter_of(artist) or "").replace("#", "")
        sort = fold(credits.sorts[artist])
        return place, group, sort, fold(name), name, credits.mbids[artist]

    result = ArtistGroups()
    for artist in sorted(theirs.keys() | singles.keys(), key=order):
        result.artists.append(artist)
        result.letters.append(letter_of(artist))
        result.releases.extend(g for _, g in sorted(theirs.get(artist, ())))
        result.release_starts.append(len(result.releases))
        result.singletons.extend(singles.get(artist, ()))
        result.singleton_starts.append(len(result.singletons))
    return result
