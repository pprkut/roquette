# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""scripts/import-ratings.py, on generated files."""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import beets.library
import mutagen.flac
import pytest

from tests.audio import make_flac
from tests.conftest import Library

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "import-ratings.py"

# The files' tags, and beets' ratings before.
TAGS = {
    "Come Together": "0.7",
    "Something": "0.7",
    "Octopus's Garden": "0.0",
    "Hey You": "0.0",
    "The Thin Ice": "0.4",
}
BEFORE = {"Something": "0.9", "Hey You": "0.0", "The Thin Ice": "0.0", "Xtal": "0.0"}
AFTER = {"Come Together": "0.7", "Something": "0.9", "The Thin Ice": "0.4"}


@pytest.fixture
def rated(library: Library, tmp_path: Path) -> Library:
    plain = tmp_path / "plain.flac"
    make_flac(plain, 4410, seed=1)
    opened = beets.library.Library(str(library.path), str(library.music))
    for item in opened.items():
        path = Path(os.fsdecode(item.path))
        if item.title == "Windowlicker":
            # Its file is gone.
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(plain, path)
        if item.title in TAGS:
            tags = mutagen.flac.FLAC(path)  # type: ignore[no-untyped-call]
            tags["FMPS_RATING"] = TAGS[item.title]
            tags.save()
        if item.title in BEFORE:
            item["fmps_rating"] = BEFORE[item.title]
            item.store()
    opened._close()
    return library


def ratings(library: Library) -> dict[str, str]:
    connection = sqlite3.connect(library.path)
    try:
        return dict(
            connection.execute(
                "SELECT title, value FROM item_attributes"
                " JOIN items ON items.id = entity_id WHERE key = 'fmps_rating'"
            ).fetchall()
        )
    finally:
        connection.close()


def run(*args: str, answer: str = "") -> subprocess.CompletedProcess[str]:
    """On the library of $BEETSDIR (the fixture's)."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=answer,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_import(rated: Library) -> None:
    before = {
        path: (path.stat().st_mtime_ns, path.read_bytes())
        for path in rated.music.rglob("*.flac")
    }
    pretended = run("--pretend")
    assert pretended.returncode == 0, pretended.stderr
    assert f"beets library: {rated.path}" in pretended.stdout
    assert "ratings to import: 2\n  0.4: 1\n  0.7: 1\n" in pretended.stdout
    assert "0.0 in beets to remove: 2" in pretended.stdout
    assert "kept, the file's is another: 1" in pretended.stdout
    assert "unreadable: 1" in pretended.stdout
    assert ratings(rated) == BEFORE

    refused = run(answer="n\n")
    assert (refused.returncode, ratings(rated)) == (1, BEFORE)

    done = run(answer="y\n")
    assert done.returncode == 0, done.stderr
    assert "tracks changed: 4" in done.stdout
    assert ratings(rated) == AFTER

    again = run("--yes")
    assert "ratings to import: 0" in again.stdout
    assert ratings(rated) == AFTER
    # The files are only read.
    assert before == {
        path: (path.stat().st_mtime_ns, path.read_bytes())
        for path in rated.music.rglob("*.flac")
    }
