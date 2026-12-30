# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The UI state: what the window was left with, for the next start.

Kept in `$XDG_STATE_HOME/roquette/state.json` (docs/PLAN.md, "What lives
where"): the volume, repeat and shuffle, the module shown, the sizes of
the window and its panes. It isn't a setting: nobody edits it, and
losing it loses nothing but those. It's read at the start, before the
window is made, and written a little after a change (`roquette.saving`).

A value that's missing or can't be used (an edited file, one from
another version) is the default; the rest of the file still counts.
"""

import dataclasses
import json
import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from roquette.saving import SAVE_DELAY, LaterFile, StateThread, write_atomically
from roquette.threads import Inbox

log = logging.getLogger(__name__)

FILE_NAME = "state.json"

REPEATS = ("off", "track", "playlist")
SHUFFLES = ("off", "tracks", "releases")
MODULES = ("tree", "browse", "playlists")

# What a state saved by an earlier version has, and what it is now.
_REPLACED = {"module": {"covers": "browse"}}


@dataclass(frozen=True, slots=True)
class UiState:
    # The volume as a linear factor: 1.0 is 100 %, the stream's level
    # (docs/PLAN.md, M4: not S2's 80 % on a cubic curve, another -5.8 dB).
    volume: float = 1.0
    repeat: str = "off"
    shuffle: str = "off"
    # The module shown.
    module: str = "tree"
    # In logical pixels; the window's size is the toolkit's default
    # without one.
    window_width: float | None = None
    window_height: float | None = None
    navigation_width: float = 160.0
    playlist_width: float = 340.0


def _choice(choices: tuple[str, ...]) -> Callable[[Any], bool]:
    return lambda value: value in choices


def _size(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 < value < 100_000
    )


def _volume(value: Any) -> bool:
    return _size(value) or (value == 0 and not isinstance(value, bool))


_CHECKS: dict[str, Callable[[Any], bool]] = {
    "volume": _volume,
    "repeat": _choice(REPEATS),
    "shuffle": _choice(SHUFFLES),
    "module": _choice(MODULES),
    "window_width": _size,
    "window_height": _size,
    "navigation_width": _size,
    "playlist_width": _size,
}


# The sizes the window and its panes can have, in logical pixels: the
# panes' are their splitters' (`roquette/ui/main_window.slint`), which
# only hold them in when they're dragged.
_LIMITS: dict[str, tuple[float, float]] = {
    "window_width": (200.0, 20_000.0),
    "window_height": (150.0, 20_000.0),
    "navigation_width": (100.0, 400.0),
    "playlist_width": (200.0, 700.0),
}


def from_json(data: Any) -> UiState:
    """The state of a parsed file; what can't be used is the default."""
    if not isinstance(data, Mapping):
        log.warning("the UI state isn't a JSON object; using the defaults")
        return UiState()
    values: dict[str, Any] = {}
    for field in fields(UiState):
        if field.name not in data:
            continue
        value = data[field.name]
        if isinstance(value, str):
            value = _REPLACED.get(field.name, {}).get(value, value)
        if _CHECKS[field.name](value):
            if isinstance(value, int):
                value = float(value)
            if field.name in _LIMITS:
                low, high = _LIMITS[field.name]
                value = min(max(value, low), high)
            values[field.name] = value
        else:
            log.warning("the UI state's %s isn't usable: %r", field.name, value)
    return UiState(**values)


def to_json(state: UiState) -> str:
    data = {
        name: value
        for name, value in dataclasses.asdict(state).items()
        if value is not None
    }
    return json.dumps(data, indent=2) + "\n"


def read(path: Path) -> UiState:
    """The state saved, or the defaults if there's none or it can't be
    read; blocking (a small file, read at the start)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return UiState()
    except (OSError, UnicodeDecodeError) as error:
        log.warning("couldn't read the UI state %s: %s", path, error)
        return UiState()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        log.warning("couldn't read the UI state %s: %s", path, error)
        return UiState()
    return from_json(data)


def write(path: Path, state: UiState) -> None:
    write_atomically(path, to_json(state))


class StateFile(LaterFile[UiState, UiState]):
    """The UI state's file: written a little after it changed, unless
    it's what was handed on last; as it closes, unless it's what was read
    or written last (a write that failed is tried again)."""

    def __init__(
        self,
        path: Path,
        inbox: Inbox,
        saved: UiState,
        *,
        thread: StateThread | None = None,
        delay: float = SAVE_DELAY,
    ) -> None:
        super().__init__(
            path,
            inbox,
            self._write_state,
            lambda state: state,
            what="the UI state",
            thread=thread,
            delay=delay,
        )
        # The last handed on to be written, and the last on disk.
        self._last = saved
        self._written = saved

    def _write_state(self, path: Path, state: UiState) -> None:
        # On the state thread; raises if it isn't written.
        write(path, state)
        self._written = state

    def changed(self, value: UiState) -> None:
        if value == self._last:
            return
        self._last = value
        super().changed(value)

    def close(self, value: UiState | None = None) -> None:
        if value is not None and not self._closed:
            if self._pending is not None:
                # What's on disk once the write on its way finished.
                self._pending.result()
                self._pending = None
            if value == self._written:
                # The last state is on disk: what changed in between is
                # no longer.
                value = None
                self._dirty = False
        super().close(value)
