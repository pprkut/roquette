# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Where beets' playlists are, from the beets config.

The M3U files are in the `playlist` plugin's `playlist_dir`, their
relative paths relative to its `relative_to` (the music directory by
default). Without a `playlist_dir` the plugin uses the directory `beet`
runs in, which says nothing about where playlists are: there are none
then. The smart playlists are the `smartplaylist` plugin's `playlists`.
The settings count whether the plugins are enabled or not.

A setting that can't be used is told where the playlists would be
(`error`, `smart_error`), and doesn't keep roquette from starting.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import confuse
from beets.util import sanitize_path
from beets.util.functemplate import Template

SUFFIXES = (".m3u", ".m3u8")

# In a file's name, for what a field is replaced with: something beets has
# no replacement for.
_FIELD = "RoquetteField"


def without_suffix(name: str) -> str:
    """A playlist's name without `.m3u` or `.m3u8`."""
    for suffix in SUFFIXES:
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return name


@dataclass(frozen=True, slots=True)
class SmartPlaylist:
    # As configured: usually a file's name, which may have fields
    # (`$artist.m3u`: beets makes a file for each artist then, roquette
    # shows one playlist).
    name: str
    queries: tuple[str, ...] = ()
    album_queries: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        return without_suffix(self.name)


@dataclass(frozen=True, slots=True)
class PlaylistsConfig:
    # Where the M3U files are; None if it isn't configured.
    directory: Path | None = None
    # What their relative paths are relative to.
    base: Path | None = None
    smart: tuple[SmartPlaylist, ...] = ()
    # The files beets makes of the smart playlists: not to be written.
    generated: frozenset[Path] = frozenset()
    # Those of names with fields: what their paths look like. Others may
    # look the same (`roquette.playlists.files`).
    generated_like: tuple[re.Pattern[str], ...] = ()
    error: str = ""
    smart_error: str = ""
    # Why no playlist may be saved; "" if they may.
    locked: str = ""


def read_playlists_config(config: confuse.LazyConfig) -> PlaylistsConfig:
    """From the beets config, before its plugins are loaded (and add their
    defaults)."""
    directory = base = made_in = None
    smart: tuple[SmartPlaylist, ...] = ()
    generated: frozenset[Path] = frozenset()
    generated_like: tuple[re.Pattern[str], ...] = ()
    error = smart_error = locked = ""
    try:
        directory, base = _directories(config)
    except confuse.ConfigError as problem:
        error = f"the playlists' settings can't be used: {problem}"
    try:
        made_in = _made_in(config)
        smart = _smart_playlists(config["smartplaylist"]["playlists"])
        if made_in is not None and smart:
            generated, generated_like = _generated(
                made_in, smart, _replacements(config["replace"])
            )
    except confuse.ConfigError as problem:
        smart_error = f"the smart playlists' settings can't be used: {problem}"
        if directory and made_in and directory.is_relative_to(made_in):
            # Any of the files there may be one that beets makes.
            locked = (
                "playlists can't be saved: beets makes the smart ones in the same"
                f" directory, and which files those are isn't known ({problem})"
            )
    return PlaylistsConfig(
        directory, base, smart, generated, generated_like, error, smart_error, locked
    )


def _made_in(config: confuse.LazyConfig) -> str | None:
    """The directory beets makes the smart playlists in."""
    view = config["smartplaylist"]["playlist_dir"]
    return str(view.as_filename()) if view.exists() else None


def _replacements(view: confuse.Subview) -> list[tuple[re.Pattern[str], str]]:
    """What beets replaces in the names of files."""
    found = []
    for pattern, replacement in view.get(dict).items():
        what = f"{view.name}: {pattern!r}: {replacement!r}"
        by = replacement or ""
        if not isinstance(pattern, str) or not isinstance(by, str):
            raise confuse.ConfigTypeError(f"{what}: both must be text")
        try:
            compiled = re.compile(pattern)
            # Its groups are only looked at when it's used.
            compiled.sub(by, "")
        # Also names of groups there aren't, and too many repetitions.
        except (re.error, IndexError, OverflowError) as error:
            raise confuse.ConfigValueError(f"{what}: {error}") from error
        found.append((compiled, by))
    return found


def _generated(
    directory: str,
    smart: tuple[SmartPlaylist, ...],
    replacements: list[tuple[re.Pattern[str], str]],
) -> tuple[frozenset[Path], tuple[re.Pattern[str], ...]]:
    """The files beets makes of the smart playlists, named as it does; and
    what those are like whose names have fields."""
    paths, like = set(), []
    for playlist in smart:
        parts = Template(playlist.name).expr.parts
        name = "".join(p if isinstance(p, str) else _FIELD for p in parts)
        name = sanitize_path(name, replacements)
        path = os.path.normpath(os.path.join(directory, name))  # noqa: PTH118
        if _FIELD in name:
            like.append(re.compile(re.escape(path).replace(_FIELD, "[^/]*")))
        else:
            paths.add(Path(path))
    return frozenset(paths), tuple(like)


def _directories(config: confuse.LazyConfig) -> tuple[Path | None, Path | None]:
    settings = config["playlist"]
    if not settings["playlist_dir"].exists():
        return None, None
    directory = Path(settings["playlist_dir"].as_filename())
    relative_to = settings["relative_to"]
    if not relative_to.exists() or relative_to.get() == "library":
        return directory, Path(config["directory"].as_filename())
    if relative_to.get() == "playlist":
        return directory, directory
    return directory, Path(relative_to.as_filename())


def _smart_playlists(view: confuse.Subview) -> tuple[SmartPlaylist, ...]:
    if not view.exists():
        return ()
    found = []
    for playlist in view.get(list):
        if not isinstance(playlist, dict) or not playlist.get("name"):
            raise confuse.ConfigValueError(f"{view.name}: a playlist without a name")
        name = str(playlist["name"])
        queries = [
            _queries(view, name, playlist, key) for key in ("query", "album_query")
        ]
        found.append(SmartPlaylist(name, *queries))
    return tuple(found)


def _queries(
    view: confuse.Subview, name: str, playlist: dict[str, Any], key: str
) -> tuple[str, ...]:
    """A query, or several; none isn't an empty one, which finds all."""
    value = playlist.get(key)
    if value is None:
        return ()
    values = value if isinstance(value, list) else [value]
    if not all(isinstance(query, str) for query in values):
        raise confuse.ConfigTypeError(f"{view.name}: the {key} of {name} isn't text")
    return tuple(values)
