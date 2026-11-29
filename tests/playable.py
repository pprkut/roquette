# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The test library (`tests.conftest`) with its files: generated FLAC
files, covers and ReplayGain values, for running roquette on it.

    python3 -m tests.playable DIRECTORY

makes one in DIRECTORY, for `BEETSDIR=DIRECTORY/beets`.
"""

import os
import sys
from pathlib import Path

import beets.library
from PIL import Image

from tests.audio import RATE, make_flac
from tests.conftest import build_library

# Colours of the covers, one per release.
COLOURS = ["#b5523b", "#3b6db5", "#4f9a5a", "#9a4f8f", "#c9a227", "#5a5a5a"]


def playable_library(directory: Path, seconds: float = 6.0) -> Path:
    """Make the library in `directory`; returns its beets directory."""
    beets_dir = directory / "beets"
    music = directory / "music"
    beets_dir.mkdir(parents=True)
    music.mkdir(parents=True)
    repository = Path(__file__).resolve().parent.parent
    (beets_dir / "config.yaml").write_text(
        f"directory: {music}\n"
        "library: library.db\n"
        f"pluginpath: [{repository / 'beetsplug'}]\n"
        "plugins: [roquette]\n",
        encoding="utf-8",
    )
    built = build_library(beets_dir / "library.db", music)
    library = beets.library.Library(str(built.path), str(music))
    for n, album in enumerate(library.albums()):
        if album.artpath:
            cover = Path(os.fsdecode(album.artpath))
            cover.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (300, 300), COLOURS[n % len(COLOURS)]).save(cover)
    for n, item in enumerate(library.items()):
        path = Path(os.fsdecode(item.path))
        path.parent.mkdir(parents=True, exist_ok=True)
        make_flac(path, round(seconds * RATE), seed=n)
        # The samples peak at a quarter of full scale (tests.audio).
        item.length = seconds
        item.rg_track_gain = -6.0 + n % 5
        item.rg_track_peak = 0.25
        if item.album_id:
            item.rg_album_gain = -7.0
            item.rg_album_peak = 0.25
        item.store()
    library._close()
    return beets_dir


if __name__ == "__main__":
    print(playable_library(Path(sys.argv[1])))
