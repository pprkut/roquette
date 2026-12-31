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
BOM = b"\xef\xbb\xbf"


class PlaylistError(LibraryError):
    """A playlist that can't be read or saved; the message is for the
    user."""


class PlaylistExists(PlaylistError):
    """There is a playlist with the name, not to be replaced unasked: the
    one at `path`."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"there is a playlist “{title_of(path)}”")
        self.path = path


class PlaylistChanged(PlaylistError):
    """The file isn't what it was when it was read: another program wrote
    it, and what's to be saved is from before."""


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
    # What's in the file for it, but the `TAG`: comments and what other
    # programs have there (`#EXTINF`), and its own line.
    lines: tuple[bytes, ...] = ()


class Document(NamedTuple):
    """A playlist's file."""

    rows: list[Row]
    # The `HEADER`, if it has one, and comments after the last entry.
    head: tuple[bytes, ...]
    tail: tuple[bytes, ...]
    # All of it.
    data: bytes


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
                if entry.name.lower().endswith(SUFFIXES) and _is_file(entry)
            ]
    except FileNotFoundError:
        return []
    except OSError as error:
        raise PlaylistError(
            f"the playlists can't be read: {error.strerror} ({config.directory})"
        ) from error
    paths = [path for path in paths if not _is_generated(config, path)]
    stems = [without_suffix(path.name) for path in paths]
    found = [
        SavedPlaylist(_shown(path.name if stems.count(stem) > 1 else stem), path)
        for path, stem in zip(paths, stems, strict=True)
    ]
    return sorted(found, key=lambda playlist: (playlist.title.casefold(), playlist))


def _is_file(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_file()
    except OSError:
        # A link to itself, say: that one can't be read, the others can.
        return False


def _is_generated(config: PlaylistsConfig, path: Path) -> bool:
    """Whether beets makes the file, of a smart playlist, and will replace
    it. If the smart one's name has fields, the user's own may look the
    same: beets' has entries, and none has a `TAG`."""
    if path in config.generated:
        return True
    if not any(like.fullmatch(str(path)) for like in config.generated_like):
        return False
    try:
        lines = path.read_bytes().removeprefix(BOM).splitlines()
    except OSError:
        return False
    if any(line.startswith(TAG.encode()) for line in lines):
        return False
    return any(line.strip() and not line.startswith(b"#") for line in lines)


def last_changed(config: PlaylistsConfig) -> list[SavedPlaylist]:
    """The playlists, the one changed last first."""

    def changed(playlist: SavedPlaylist) -> int:
        try:
            return playlist.path.stat().st_mtime_ns
        except OSError:
            return 0

    # Of those changed at the same time, by title.
    return sorted(list_playlists(config), key=changed, reverse=True)


def _shown(name: str) -> str:
    """A file's name as text: one that isn't UTF-8 can't be shown as it is."""
    return os.fsencode(name).decode(errors="replace")


def title_of(path: Path) -> str:
    """A playlist's title, if no other has the same without its suffix."""
    return _shown(without_suffix(path.name))


def _bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise PlaylistError(
            f"{_shown(path.name)} can't be read: {error.strerror}"
        ) from error


def read(config: PlaylistsConfig, path: Path) -> Document:
    """A playlist's file, its entries' paths absolute, read as the
    `playlist` plugin reads them."""
    data = _bytes(path)
    below = _below(config.base or path.parent)
    rows: list[Row] = []
    pinned: bool | None = None
    tag = TAG.encode()
    head: list[bytes] = []
    above: list[bytes] = []
    for number, line in enumerate(data.removeprefix(BOM).split(b"\n")):
        text = line.rstrip()
        if text.startswith(tag):
            pinned = b"pinned" in text[len(tag) :].split()
        elif text and not text.startswith(b"#"):
            full = text if text.startswith(b"/") else below + text
            rows.append(Row(normpath(full), pinned, (*above, line)))
            pinned = None
            above = []
        elif not number and text.upper() == HEADER.encode():
            head.append(line)
        elif text:
            above.append(line)
    if data.startswith(BOM):
        head = [BOM + (head[0] if head else HEADER.encode())]
    return Document(rows, tuple(head), tuple(above), data)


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


def new_row(config: PlaylistsConfig, path: bytes, pinned: bool) -> Row | None:
    """The row for a file (absolute); None if it can't be written in an
    M3U file."""
    line = _line(config, path)
    return Row(path, pinned, (os.fsencode(line),)) if line is not None else None


def _new_rows(
    config: PlaylistsConfig, files: Iterable[tuple[bytes, bool]]
) -> tuple[list[Row], int]:
    """The rows for the files (absolute), each pinned or not, and how many
    had to be left out."""
    found = [new_row(config, path, pinned) for path, pinned in files]
    rows = [row for row in found if row is not None]
    return rows, len(found) - len(rows)


def data_of(rows: Iterable[Row], head: Sequence[bytes], tail: Sequence[bytes]) -> bytes:
    """What a file with the rows has."""
    lines = [*(head or [HEADER.encode()])]
    for _, pinned, (*above, line) in rows:
        lines += above
        if pinned is not None:
            lines.append(f"{TAG}{'pinned' if pinned else 'unpinned'}".encode())
        lines.append(line)
    return b"\n".join([*lines, *tail]) + b"\n"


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
    if _is_generated(config, path):
        raise PlaylistError(f"“{stem}” is a smart playlist's file")
    return path


def write(
    config: PlaylistsConfig, name: str, files: Sequence[tuple[bytes, bool]]
) -> Written:
    """Save a new playlist of the files (absolute), each pinned or not,
    under a name; raises `PlaylistExists` if there is one."""
    rows, left_out = _new_rows(config, files)
    try:
        path = file_of(config, name)
        exists = path.exists()
    except OSError as error:
        # The name is too long.
        raise _not_saved(name.strip(), error) from error
    if exists:
        raise PlaylistExists(path)
    _save(path, data_of(rows, (), ()))
    return Written(path, left_out)


def replace(
    config: PlaylistsConfig, path: Path, files: Sequence[tuple[bytes, bool]]
) -> Written:
    """As `write`, over the playlist at `path`: a name may be another
    one's too (`file_of`)."""
    if _is_generated(config, path):
        raise PlaylistError(f"“{title_of(path)}” is a smart playlist's file")
    rows, left_out = _new_rows(config, files)
    _save(path, data_of(rows, (), ()))
    return Written(path, left_out)


def add(
    config: PlaylistsConfig, path: Path, files: Sequence[tuple[bytes, bool]]
) -> Written:
    """Add the files (absolute), each pinned or not, to the end of a
    playlist; the rest of its file stays as it is."""
    there = read(config, path)
    rows, left_out = _new_rows(config, files)
    if rows:
        _save(path, data_of([*there.rows, *rows], there.head, there.tail))
    return Written(path, left_out)


def overwrite(path: Path, data: bytes, before: bytes) -> None:
    """Save a playlist that was edited, if its file still is what it was
    `before`; raises `PlaylistChanged`."""
    if _bytes(path) != before:
        raise PlaylistChanged(f"“{title_of(path)}” was changed by another program")
    _save(path, data)


def _save(path: Path, data: bytes) -> None:
    text = data.decode(errors="surrogateescape")
    try:
        # Into the file a link is to.
        write_atomically(path.resolve(), text, errors="surrogateescape", private=False)
    except OSError as error:
        raise _not_saved(title_of(path), error) from error


def _not_saved(name: str, error: OSError) -> PlaylistError:
    return PlaylistError(f"“{name}” can't be saved: {error.strerror}")
