# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Which version of a recording an entry of the live playlist plays
(docs/PLAN.md, "Recording versions").

A track added on its own stands for its recording: the best version in
the library plays, as `roquette.library.recordings` ranks them, whichever
was added. A pinned one (of a whole release, or picked in the playlist's
pane) stays as it is.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple, Protocol

from roquette.library.index import PlaylistItem
from roquette.queue.playlist import Entry

# Each track of a recording with several versions to all of them, best
# first (`Collection.versions`).
type Versions = Mapping[int, tuple[int, ...]]


class Library(Protocol):
    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]: ...


def best(versions: Versions, item_id: int) -> int:
    """The best version of a track's recording; itself if it's the only
    one."""
    found = versions.get(item_id)
    return found[0] if found else item_id


class Chosen(NamedTuple):
    """The tracks to add, whether each is pinned, and the place among
    them of each of the tracks asked for."""

    ids: list[int]
    pinned: list[bool]
    places: list[int]


def choose(
    ids: Sequence[int],
    pinned: bool | Sequence[bool],
    versions: Versions,
    *,
    every: bool = False,
) -> Chosen:
    """What adding the tracks `ids` together adds. Several versions of a
    recording, unpinned (what a search found), would all play the best
    one: it's added once, and not at all next to a pinned one. With
    `every`, each is added, as often as it's there (a playlist that was
    saved)."""
    flags = [pinned] * len(ids) if isinstance(pinned, bool) else list(pinned)
    if every:
        chosen_ids = [
            i if pin else best(versions, i) for i, pin in zip(ids, flags, strict=True)
        ]
        return Chosen(chosen_ids, flags, list(range(len(flags))))
    asked = list(zip(ids, flags, strict=True))
    chosen = Chosen([], [], [])
    # By their best versions: the recordings with a pinned version, and
    # the first place of each one added.
    pins = {best(versions, i) for i, pin in asked if pin and i in versions}
    added: dict[int, int] = {}
    left_out: list[tuple[int, int]] = []
    for n, (item_id, pin) in enumerate(asked):
        recording = best(versions, item_id)
        chosen.places.append(len(chosen.ids))
        if item_id in versions:
            if not pin and (recording in pins or recording in added):
                left_out.append((n, recording))
                continue
            added.setdefault(recording, len(chosen.ids))
        chosen.ids.append(item_id if pin else recording)
        chosen.pinned.append(pin)
    for n, recording in left_out:
        chosen.places[n] = added[recording]
    return chosen


async def follow_best(
    library: Library, entries: Iterable[Entry], versions: Versions
) -> dict[Entry, PlaylistItem]:
    """The best versions of the unpinned `entries` that have another."""
    others = {
        entry: wanted
        for entry in entries
        if not entry.pinned
        and (wanted := best(versions, entry.item.id)) != entry.item.id
    }
    if not others:
        return {}
    ids = list(dict.fromkeys(others.values()))
    items = {item.id: item for item in await library.playlist_items(ids)}
    return {e: items[wanted] for e, wanted in others.items() if wanted in items}
