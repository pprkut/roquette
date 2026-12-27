# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The MPRIS player as plain Python: its properties (`PlayerState`), the
changes to announce between two states, and the controls it calls.

The properties follow the MPRIS 2.2 specification
(https://specifications.freedesktop.org/mpris-spec/latest/). Each value
is given with its D-Bus signature, so that `roquette.mpris.service`
only wraps them; no D-Bus here.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

# The bus name, and the one of a second Roquette (a measured run), as the
# specification asks.
BUS_NAME = "org.mpris.MediaPlayer2.roquette"
OBJECT_PATH = "/org/mpris/MediaPlayer2"

# A track's id is an object path: its beets item's id.
TRACK_PATH = "/io/github/pprkut/roquette/track/"
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"

# MPRIS' LoopStatus by the live playlist's repeat mode, and back.
LOOP_STATUS = {"off": "None", "track": "Track", "playlist": "Playlist"}
REPEAT = {status: mode for mode, status in LOOP_STATUS.items()}

# A value with its D-Bus signature.
Typed = tuple[str, Any]


def instance_name(pid: int) -> str:
    """The bus name when another player has `BUS_NAME`."""
    return f"{BUS_NAME}.instance{pid}"


@dataclass(frozen=True, slots=True)
class Track:
    """The track shown as playing."""

    id: int
    title: str
    artist: str
    album: str
    albumartist: str
    disc: int
    track: int
    # Seconds.
    length: float
    path: Path
    cover: Path | None = None
    # Half stars, 1 to 10; 0 if it isn't rated.
    rating: int = 0

    @property
    def object_path(self) -> str:
        return f"{TRACK_PATH}{self.id}"

    def metadata(self) -> dict[str, Typed]:
        """MPRIS' Metadata: the values beets has (no empty ones)."""
        values: dict[str, Typed] = {
            "mpris:trackid": ("o", self.object_path),
            "xesam:url": ("s", self.path.as_uri()),
        }
        if self.length > 0:
            values["mpris:length"] = ("x", round(self.length * 1_000_000))
        if self.cover is not None:
            values["mpris:artUrl"] = ("s", self.cover.as_uri())
        texts = {
            "xesam:title": ("s", self.title),
            "xesam:album": ("s", self.album),
            "xesam:artist": ("as", [self.artist]),
            "xesam:albumArtist": ("as", [self.albumartist]),
        }
        values |= {
            key: (signature, value)
            for key, (signature, value) in texts.items()
            if value and value != [""]
        }
        for key, number in (
            ("xesam:discNumber", self.disc),
            ("xesam:trackNumber", self.track),
        ):
            if number > 0:
                values[key] = ("i", number)
        if self.rating > 0:
            values["xesam:userRating"] = ("d", self.rating / 10)
        return values


@dataclass(frozen=True, slots=True)
class PlayerState:
    """The properties of org.mpris.MediaPlayer2.Player that change,
    except the position, which is read when asked for."""

    # "Playing", "Paused" or "Stopped".
    status: str = "Stopped"
    # The live playlist's repeat and shuffle modes (`Repeat`, `Shuffle`).
    repeat: str = "off"
    shuffle: str = "off"
    # The volume control's percentage over 100: 1.0 is 100 %.
    volume: float = 1.0
    track: Track | None = None
    # Whether the live playlist has entries.
    entries: bool = False

    def properties(self) -> dict[str, Typed]:
        """The properties by their MPRIS names."""
        metadata = (
            self.track.metadata()
            if self.track is not None
            else {"mpris:trackid": ("o", NO_TRACK)}
        )
        return {
            "PlaybackStatus": ("s", self.status),
            "LoopStatus": ("s", LOOP_STATUS[self.repeat]),
            "Shuffle": ("b", self.shuffle != "off"),
            "Volume": ("d", self.volume),
            "Metadata": ("a{sv}", metadata),
            "CanGoNext": ("b", self.entries),
            "CanGoPrevious": ("b", self.entries),
            "CanPlay": ("b", self.entries),
            "CanPause": ("b", self.entries),
            "CanSeek": ("b", self.track is not None and self.track.length > 0),
        }

    def changes(self, before: "PlayerState") -> dict[str, Typed]:
        """The properties that differ from `before`'s."""
        if self == before:
            return {}
        old = before.properties()
        return {
            name: value
            for name, value in self.properties().items()
            if old.get(name) != value
        }

    def with_shuffle(self, on: bool) -> str:
        """The shuffle mode for MPRIS' Shuffle: a mode that shuffles
        stays as it is, else tracks are shuffled."""
        if not on:
            return "off"
        return self.shuffle if self.shuffle != "off" else "tracks"


# The state before anything is known.
STOPPED = PlayerState()


class Controls(Protocol):
    """What MPRIS clients ask the player to do (on the event loop)."""

    def play(self) -> None: ...
    def pause(self) -> None: ...
    def play_pause(self) -> None: ...
    def stop(self) -> None: ...
    def next(self) -> None: ...
    def previous(self) -> None: ...

    def position(self) -> float:
        """Seconds into the track shown, 0 without one."""
        ...

    def seek_to(self, position: float) -> None: ...
    def set_volume(self, volume: float) -> None: ...
    def set_repeat(self, mode: str) -> None: ...
    def set_shuffle(self, mode: str) -> None: ...

    def can_raise(self) -> bool: ...
    def raise_window(self) -> None: ...
    def quit(self) -> None: ...


def seek_target(state: PlayerState, position: float, offset: float) -> float | None:
    """Where MPRIS' Seek by `offset` seconds goes from `position`: not
    before the start; past the end, None, for the next track."""
    track = state.track
    if track is None:
        return 0.0
    target = max(0.0, position + offset)
    if track.length > 0 and target >= track.length:
        return None
    return target


def position_target(state: PlayerState, track_id: str, position: float) -> float | None:
    """Where MPRIS' SetPosition goes: only within the track shown, which
    it names, else nowhere (None), as the specification says."""
    track = state.track
    if track is None or track.object_path != track_id:
        return None
    if position < 0 or (track.length > 0 and position > track.length):
        return None
    return position
