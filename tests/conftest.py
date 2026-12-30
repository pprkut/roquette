# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""A small beets library with what the library layer has to handle
(docs/PLAN.md, "Designing for testability"), and a beets config for it."""

import gc
import os
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import beets
import beets.library
import pytest
from beets import config, plugins
from beets.util import cached_classproperty

# beets 2.14 compares the absolute paths of a playlist with those in the
# database, which are relative to the music directory: `playlist:name` finds
# nothing there, in `beet ls` neither.
PLAYLIST_QUERY = tuple(map(int, beets.__version__.split(".")[:2])) >= (2, 15)


@dataclass(frozen=True)
class Release:
    album: str
    albumartist: str
    albumartist_sort: str
    year: int
    albumtype: str
    # (name, disc, track, fields); the name is the file's and the title.
    tracks: list[tuple[str, int, int, dict[str, Any]]]
    comp: bool = False
    # The artists credited, (name, sort name), if not the album artist.
    credited: tuple[tuple[str, str], ...] = ()


FLAC = {"format": "FLAC", "bitdepth": 16, "samplerate": 44100, "bitrate": 900_000}
HIRES = {"format": "FLAC", "bitdepth": 24, "samplerate": 96000, "bitrate": 2_800_000}
MP3 = {"format": "MP3", "bitdepth": 0, "samplerate": 44100, "bitrate": 320_000}

# The artists' MusicBrainz ids, made up.
ARTIST_IDS = {
    "The Beatles": "b10bbbfc-cf9e-42e0-be17-e2c3e1d2600d",
    "Pink Floyd": "83d91898-7763-47d7-b03b-b92132375c47",
    "Aphex Twin": "f22942a1-6f70-4f48-866e-238cb2308fbd",
    "Various Artists": "89ad4ac3-39f7-470e-963a-56509c546377",
}

# "Wish You Were Here" is one recording in three versions: on the album
# (CD), on the single (hi-res) and on a compilation (MP3).
WYWH = "wywh-recording"

RELEASES = [
    Release(
        "Abbey Road",
        "The Beatles",
        "Beatles, The",
        1969,
        "album",
        [
            ("Come Together", 1, 1, FLAC),
            ("Something", 1, 2, FLAC),
            ("Octopus's Garden", 1, 5, FLAC),
        ],
    ),
    Release(
        "The Wall",
        "Pink Floyd",
        "",
        1979,
        "album",
        [
            ("In the Flesh?", 1, 1, FLAC),
            ("The Thin Ice", 1, 2, FLAC),
            ("Hey You", 2, 1, FLAC),
            ("Is There Anybody Out There?", 2, 2, FLAC),
        ],
    ),
    Release(
        "Wish You Were Here",
        "Pink Floyd",
        "",
        1975,
        "album",
        [
            ("Have a Cigar", 1, 3, FLAC),
            ("Wish You Were Here (album)", 1, 4, {**FLAC, "mb_trackid": WYWH}),
        ],
    ),
    # A single with the album's name: a release of its own.
    Release(
        "Wish You Were Here",
        "Pink Floyd",
        "",
        1975,
        "single",
        [("Wish You Were Here (single)", 1, 1, {**HIRES, "mb_trackid": WYWH})],
    ),
    Release(
        "Hits",
        "Various Artists",
        "",
        2001,
        "compilation",
        [
            (
                "Wish You Were Here (hits)",
                1,
                1,
                {**MP3, "mb_trackid": WYWH, "artist": "Pink Floyd"},
            ),
            ("Windowlicker", 1, 2, {**FLAC, "artist": "Aphex Twin"}),
        ],
        comp=True,
    ),
    # A release of two artists, under each of them in the tree.
    Release(
        "Ambient Floyd",
        "Pink Floyd & Aphex Twin",
        "Floyd, Pink & Aphex Twin",
        1994,
        "album",
        [("Interstellar Drift", 1, 1, FLAC)],
        credited=(("Pink Floyd", "Pink Floyd"), ("Aphex Twin", "Aphex Twin")),
    ),
]

# Singletons as `beet import -s` leaves them: with their files' album
# tags, and mostly without an album artist. "Xtal" has no MusicBrainz
# ids: its artist is unknown.
SINGLETONS: list[tuple[str, dict[str, Any]]] = [
    (
        "Avril 14th",
        {
            "artist": "Aphex Twin",
            "album": "Drukqs",
            "albumartist": "",
            "artists": ["Aphex Twin"],
            "mb_artistids": [ARTIST_IDS["Aphex Twin"]],
        },
    ),
    ("Xtal", {"artist": "Aphex Twin", "album": "", "albumartist": ""}),
    (
        "Echoes (live)",
        {
            "artist": "Pink Floyd",
            "album": "Pompeii",
            "albumartist": "Pink Floyd",
            # Its artist's ids only: the album artist is the artist.
            "artists": ["Pink Floyd"],
            "mb_artistids": [ARTIST_IDS["Pink Floyd"]],
        },
    ),
]


@dataclass(frozen=True)
class Library:
    path: Path
    music: Path
    # Item ids by name; album ids by (album, albumtype).
    items: dict[str, int]
    albums: dict[tuple[str, str], int]


def build_library(path: Path, music: Path) -> Library:
    backups = config["create_backup_before_migrations"].get()
    config["create_backup_before_migrations"] = False
    library = beets.library.Library(str(path), str(music))
    config["create_backup_before_migrations"] = backups
    items: dict[str, int] = {}
    albums: dict[tuple[str, str], int] = {}
    length = 100.0
    for release in RELEASES:
        made = []
        credited = release.credited or (
            (release.albumartist, release.albumartist_sort),
        )
        for name, disc, track, fields in release.tracks:
            length += 1
            values = {
                "artist": release.albumartist,
                **fields,
                "title": name,
                "album": release.album,
                "albumartist": release.albumartist,
                "albumartist_sort": release.albumartist_sort,
                "albumartists": [n for n, _ in credited],
                "albumartists_sort": [s for _, s in credited],
                "mb_albumartistid": ARTIST_IDS[credited[0][0]],
                "mb_albumartistids": [ARTIST_IDS[n] for n, _ in credited],
                "artist_sort": release.albumartist_sort,
                "year": release.year,
                "albumtype": release.albumtype,
                "comp": release.comp,
                "disc": disc,
                "disctotal": max(d for _, d, _, _ in release.tracks),
                "track": track,
                "length": length,
            }
            made.append(item(music, name, **values))
        album = library.add_album(made)
        album.artpath = os.fsencode(music / release.album / "cover.jpg")
        album.store()
        assert album.id is not None
        albums[(release.album, release.albumtype)] = album.id
        for added in made:
            assert added.id is not None
            items[added.title] = added.id
    for name, fields in SINGLETONS:
        length += 1
        added = item(music, name, title=name, length=length, **FLAC, **fields)
        library.add(added)
        assert added.id is not None
        items[name] = added.id
    library._close()
    return Library(path, music, items, albums)


def item(music: Path, name: str, **fields: Any) -> beets.library.Item:
    return beets.library.Item(path=os.fsencode(music / f"{name}.flac"), **fields)


@pytest.fixture(autouse=True)
def collected() -> Iterator[None]:
    """What a test leaves in reference cycles is collected on the main
    thread when it ends. Slint's objects must be freed on the thread that
    made them (pyo3 panics otherwise, and with slint 1.18.1b1 that aborts
    the process), and Python's cyclic garbage collector runs on whichever
    thread allocates: a worker thread of a later test (see
    docs/decisions/0001-ui-toolkit.md)."""
    yield
    gc.collect()


@pytest.fixture(autouse=True)
def runtime_dir(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A runtime directory of the test's own (beside `tmp_path`, which
    tests expect empty): a Roquette started in a test doesn't hand over
    to the one the user runs."""
    directory = tmp_path_factory.mktemp("run")
    directory.chmod(0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(directory))
    return directory


@pytest.fixture
def beets_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No plugins loaded, and beets' global state reset afterwards."""
    monkeypatch.setattr(plugins, "_instances", [])
    cached_classproperty.cache.clear()
    yield
    config.clear()
    config.read(user=False)
    cached_classproperty.cache.clear()


@pytest.fixture
def beets_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, beets_state: None
) -> Path:
    """A beets config directory in `$BEETSDIR` for the test library, with
    the roquette plugin; the library isn't made (see `library`)."""
    directory = tmp_path / "beets"
    directory.mkdir()
    repository = Path(__file__).resolve().parent.parent
    (directory / "config.yaml").write_text(
        f"directory: {tmp_path / 'music'}\n"
        "library: library.db\n"
        f"pluginpath: [{repository / 'beetsplug'}]\n"
        "plugins: [roquette, info]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("BEETSDIR", str(directory))
    return directory


@pytest.fixture
def library(beets_dir: Path, tmp_path: Path) -> Library:
    """The test library, in the config of `beets_dir`."""
    return build_library(beets_dir / "library.db", tmp_path / "music")


@pytest.fixture
def bus_address() -> Iterator[str]:
    """A session bus of its own."""
    daemon = shutil.which("dbus-daemon")
    if daemon is None:
        pytest.skip("no dbus-daemon")
    process = subprocess.Popen(
        [daemon, "--session", "--nofork", "--print-address=1"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert process.stdout is not None
        yield process.stdout.readline().strip()
    finally:
        process.terminate()
        process.wait()
