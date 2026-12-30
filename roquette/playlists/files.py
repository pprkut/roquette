# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The M3U playlists in beets' `playlist_dir`, as its `playlist` plugin
has them, so that `beet ls playlist:name` finds what roquette saved and
the plugin (`auto: yes`) keeps the paths right when beets moves files:

    #EXTM3U
    #ROQUETTE:pinned
    Pink Floyd/Wish You Were Here/04 Wish You Were Here.flac

The paths are relative to the plugin's `relative_to`, the music
directory by default; a file that isn't below it has its absolute path.
What only roquette needs is in a comment line before the path, which
others ignore: whether the entry is `pinned` to that version of its
recording, or `unpinned`. Each entry has one: when beets takes out a
file that was deleted it leaves the comment, which then can't be taken
for the next entry's. An entry without one, as in files others made, is
pinned if all of its release is in the playlist.

Reading and writing are blocking.
"""

import os
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple

from beets.util import normpath

from roquette.library import LibraryError
from roquette.playlists.config import SUFFIXES, PlaylistsConfig, without_suffix
from roquette.saving import write_atomically

HEADER = "#EXTM3U"
TAG = "#ROQUETTE:"


class PlaylistError(LibraryError):
    """A playlist that can't be read or saved; the message is for the
    user."""


class PlaylistExists(PlaylistError):
    """There is a playlist with the name, not to be replaced unasked."""


class SavedPlaylist(NamedTuple):
    # The file's name without its suffix; with it if another one has the
    # same without.
    title: str
    path: Path


class Row(NamedTuple):
    """An entry of a playlist's file."""

    path: bytes
    # None if the file doesn't say.
    pinned: bool | None = None


class Written(NamedTuple):
    path: Path
    # How many entries can't be written in an M3U file.
    left_out: int


def list_playlists(config: PlaylistsConfig) -> list[SavedPlaylist]:
    """The playlists by title; not the files beets makes of the smart
    ones, which are those."""
    if config.directory is None:
        return []
    try:
        with os.scandir(config.directory) as entries:
            paths = [
                Path(entry.path)
                for entry in entries
                if entry.name.lower().endswith(SUFFIXES) and entry.is_file()
            ]
    except FileNotFoundError:
        return []
    except OSError as error:
        raise PlaylistError(
            f"the playlists can't be read: {error.strerror} ({config.directory})"
        ) from error
    paths = [path for path in paths if path not in config.generated]
    stems = [without_suffix(path.name) for path in paths]
    found = [
        SavedPlaylist(_shown(path.name if stems.count(stem) > 1 else stem), path)
        for path, stem in zip(paths, stems, strict=True)
    ]
    return sorted(found, key=lambda playlist: (playlist.title.casefold(), playlist))


def _shown(name: str) -> str:
    """A file's name as text: one that isn't UTF-8 can't be shown as it is."""
    return os.fsencode(name).decode(errors="replace")


def read(config: PlaylistsConfig, path: Path) -> list[Row]:
    """The entries of a playlist's file, their paths absolute, read as the
    `playlist` plugin reads them."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise PlaylistError(
            f"{_shown(path.name)} can't be read: {error.strerror}"
        ) from error
    below = _below(config.base or path.parent)
    rows = []
    pinned: bool | None = None
    tag = TAG.encode()
    for line in data.removeprefix(b"\xef\xbb\xbf").split(b"\n"):
        text = line.rstrip()
        if text.startswith(tag):
            pinned = b"pinned" in text[len(tag) :].split()
        elif text and not text.startswith(b"#"):
            full = text if text.startswith(b"/") else below + text
            rows.append(Row(normpath(full), pinned))
            pinned = None
    return rows


def _below(directory: Path) -> bytes:
    """What the paths below a directory begin with."""
    return os.fsencode(directory).rstrip(b"/") + b"/"


def _line(config: PlaylistsConfig, path: bytes) -> str | None:
    """The line of a file; None if there's none that's read as its path."""
    if b"\n" in path or path != path.rstrip():
        return None
    line = path
    if config.base is not None:
        below = _below(config.base)
        # Playlists beside the music may be moved with it.
        if config.base == config.directory or path.startswith(below):
            line = os.path.relpath(path, below)
    if line.startswith(b"#"):
        line = b"./" + line
    return os.fsdecode(line)


def dumps(
    config: PlaylistsConfig, files: Iterable[tuple[bytes, bool]]
) -> tuple[str, int]:
    """The text of a playlist of the files (absolute), each pinned or not,
    and how many had to be left out."""
    lines = [HEADER]
    left_out = 0
    for path, pinned in files:
        line = _line(config, path)
        if line is None:
            left_out += 1
            continue
        lines += [f"{TAG}{'pinned' if pinned else 'unpinned'}", line]
    return "\n".join(lines) + "\n", left_out


def file_of(config: PlaylistsConfig, name: str) -> Path:
    """The file for a playlist's name as the user has it: the one there
    is, or a new `.m3u` (which `playlist:name` finds)."""
    if config.directory is None:
        raise PlaylistError("beets has no playlist_dir to save playlists in")
    stem = without_suffix(name.strip()).strip()
    if not stem:
        raise PlaylistError("the playlist needs a name")
    if "/" in stem or stem.startswith(".") or min(stem) < " ":
        raise PlaylistError(f"“{stem}” can't be a file's name")
    # The name with its suffix first, if it was given with one.
    names = dict.fromkeys([name.strip(), *(stem + suffix for suffix in SUFFIXES)])
    paths = [config.directory / n for n in names if n != stem]
    path = next((p for p in paths if p.exists()), config.directory / f"{stem}.m3u")
    if path in config.generated:
        raise PlaylistError(f"“{stem}” is a smart playlist's file")
    return path


def write(
    config: PlaylistsConfig,
    name: str,
    files: Sequence[tuple[bytes, bool]],
    *,
    replace: bool = False,
) -> Written:
    """Save a playlist of the files (absolute), each pinned or not, under
    a name; over the one there is only with `replace`."""
    text, left_out = dumps(config, files)
    try:
        path = file_of(config, name)
        if path.exists() and not replace:
            raise PlaylistExists(f"there is a playlist “{without_suffix(path.name)}”")
        # Into the file a link is to.
        write_atomically(path.resolve(), text, errors="surrogateescape", private=False)
    except OSError as error:
        raise PlaylistError(
            f"“{name.strip()}” can't be saved: {error.strerror}"
        ) from error
    return Written(path, left_out)
