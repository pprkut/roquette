# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Ratings and play statistics in the library."""

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from roquette.library import service as services
from roquette.library.config import read_config
from roquette.library.ratings import field_value, half_stars
from roquette.library.service import LibraryService, ReadOnlyError
from roquette.library.statistics import TrackStatistics
from roquette.queue.pane import PlaylistPane
from roquette.queue.playlist import Entry
from tests.conftest import Library
from tests.test_library_service import run, writable


@pytest.mark.parametrize(
    ("value", "rating"),
    [
        ("0.5", 5),
        (0.9, 9),
        ("1.0", 10),
        # What Amarok writes for a track that isn't rated.
        ("0.0", 0),
        (None, 0),
        ("", 0),
        ("0.30", 3),
        ("7", 10),
        ("-1", 0),
        ("NULL", 0),
        ("nan", 0),
        ("inf", 0),
    ],
)
def test_half_stars(value: Any, rating: int) -> None:
    assert half_stars(value) == rating


def test_field_value() -> None:
    assert [field_value(n) for n in (0, 1, 10)] == [None, 0.1, 1.0]
    for wrong in (-1, 11):
        with pytest.raises(ValueError):
            field_value(wrong)


def fields(library: Library, name: str) -> dict[str, str]:
    connection = sqlite3.connect(library.path)
    try:
        return dict(
            connection.execute(
                "SELECT key, value FROM item_attributes WHERE entity_id = ?",
                (library.items[name],),
            ).fetchall()
        )
    finally:
        connection.close()


def with_service(main: Callable[[LibraryService], Awaitable[None]]) -> None:
    async def opened(inbox: Any) -> None:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            await main(service)
        finally:
            service.close()

    run(opened)


async def written(service: LibraryService) -> None:
    async with asyncio.timeout(5):
        while service._rating:
            await asyncio.sleep(0.001)


def test_rating(library: Library, beets_dir: Path) -> None:
    writable(beets_dir)
    hey, thin = library.items["Hey You"], library.items["The Thin Ice"]
    told: list[Sequence[int]] = []

    async def main(service: LibraryService) -> None:
        service.on_rated = told.append
        assert await service.ratings([hey, thin]) == {hey: 0, thin: 0}
        service.rate([hey, thin], 7)
        # Before it's in the database, too.
        assert told == [[hey, thin]]
        assert service.ratings_now([hey]) == {hey: 7}
        await written(service)
        assert service.ratings_now([hey, thin]) == {hey: 7, thin: 7}
        assert await service.ratings([thin]) == {thin: 7}
        assert sorted(await service.query("fmps_rating:0.7")) == sorted([hey, thin])
        # The latest one counts.
        service.rate([hey], 3)
        service.rate([hey], 0)
        assert await service.ratings([hey]) == {hey: 0}
        await written(service)
        assert service.ratings_now([hey]) == {hey: 0}
        assert list(await service.query("fmps_rating:..1")) == [thin]
        # Clearing one that isn't there.
        service.rate([hey], 0)
        await written(service)

    with_service(main)
    assert "fmps_rating" not in fields(library, "Hey You")
    assert fields(library, "The Thin Ice")["fmps_rating"] == "0.7"


def test_the_versions_of_a_recording_are_rated_together(
    library: Library, beets_dir: Path
) -> None:
    writable(beets_dir)
    names = [f"Wish You Were Here ({name})" for name in ("album", "single", "hits")]
    album, single, hits = (library.items[name] for name in names)
    hey = library.items["Hey You"]
    connection = sqlite3.connect(library.path)
    with connection:
        connection.execute(
            "INSERT INTO item_attributes (entity_id, key, value)"
            " VALUES (?, 'fmps_rating', '0.4')",
            (hits,),
        )
    connection.close()
    told: list[Sequence[int]] = []

    async def main(service: LibraryService) -> None:
        service.on_rated = told.append
        await service.collection()
        # Until then each has its own.
        assert service.ratings_now([album, hits]) == {album: 0, hits: 4}
        service.rate([album, hey], 7)
        assert told[0][:2] == [album, hey]
        assert sorted(told[0]) == sorted([album, hey, single, hits])
        everything = dict.fromkeys([album, single, hits, hey], 7)
        assert service.ratings_now(everything) == everything
        await written(service)
        assert service.ratings_now(everything) == everything
        # Cleared together, too, whichever is.
        service.rate([hits], 0)
        await written(service)

    with_service(main)
    assert not any("fmps_rating" in fields(library, name) for name in names)
    assert fields(library, "Hey You")["fmps_rating"] == "0.7"


def test_a_rating_that_cant_be_saved(
    library: Library,
    beets_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The views are told again, and show what's in the database."""
    writable(beets_dir)
    hey = library.items["Hey You"]
    shown: list[dict[int, int] | None] = []

    def fail(*_: Any) -> None:
        raise sqlite3.OperationalError("disk full")

    async def main(service: LibraryService) -> None:
        service.on_rated = lambda ids: shown.append(service.ratings_now(ids))
        monkeypatch.setattr(services, "store_fields", fail)
        service.rate([hey], 5)
        await written(service)

    with_service(main)
    assert shown == [{hey: 5}, {hey: 0}]
    assert "the rating couldn't be saved: disk full" in capsys.readouterr().err


def test_counting(library: Library, beets_dir: Path) -> None:
    writable(beets_dir)
    hey = library.items["Hey You"]

    async def main(service: LibraryService) -> None:
        service.count_play(hey, 1_700_000_000.7)
        service.count_play(hey, 1_800_000_000.2)
        service.count_skip(hey)
        # Not waited for: closing does.

    with_service(main)
    found = fields(library, "Hey You")
    assert (found["play_count"], found["skip_count"]) == ("2", "1")
    assert float(found["last_played"]) == 1_800_000_000


def test_a_play_that_cant_be_counted(
    library: Library,
    beets_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The views aren't told of it: they show what's in the database."""
    writable(beets_dir)
    told: list[Sequence[int]] = []

    def fail(*_: Any) -> None:
        raise sqlite3.OperationalError("disk full")

    async def main(service: LibraryService) -> None:
        service.on_played = told.append
        with monkeypatch.context() as patched:
            patched.setattr(services, "store_fields", fail)
            service.count_play(library.items["The Thin Ice"], 0)
            # Writes are made one after another: this one's failed, too.
            with pytest.raises(sqlite3.OperationalError):
                await service.store(library.items["The Thin Ice"], lambda item: {})
        service.count_play(library.items["Hey You"], 0)
        async with asyncio.timeout(5):
            while not told:
                await asyncio.sleep(0.001)

    with_service(main)
    assert told == [[library.items["Hey You"]]]
    assert "the play count couldn't be saved: disk full" in capsys.readouterr().err


def test_statistics(library: Library, beets_dir: Path) -> None:
    """The rating and the plays of a track, read together; the views are
    told of a play once it's in the database."""
    writable(beets_dir)
    hey, thin = library.items["Hey You"], library.items["The Thin Ice"]
    connection = sqlite3.connect(library.path)
    with connection:
        connection.executemany(
            "INSERT INTO item_attributes (entity_id, key, value) VALUES (?, ?, ?)",
            [
                (thin, "play_count", "often"),
                (thin, "last_played", "nan"),
                (thin, "fmps_rating", "0.4"),
            ],
        )
    connection.close()
    told: list[dict[int, TrackStatistics] | None] = []

    async def main(service: LibraryService) -> None:
        service.on_played = lambda ids: told.append(service.statistics_now(ids))
        service.count_play(hey, 1_700_000_000.7)
        async with asyncio.timeout(5):
            while not told:
                await asyncio.sleep(0.001)
        played = TrackStatistics(0, 1, 1_700_000_000)
        assert told == [{hey: played}]
        # Values that aren't numbers are none.
        found = {hey: played, thin: TrackStatistics(4)}
        assert service.statistics_now([hey, thin]) == found
        assert await service.statistics([hey, thin]) == found
        # A rating counts before it's in the database.
        service.rate([hey], 7)
        assert service.statistics_now([hey]) == {hey: played._replace(rating=7)}
        assert await service.statistics([hey]) == {hey: played._replace(rating=7)}

    with_service(main)


def test_a_rating_shows_while_beet_holds_the_lock(
    library: Library, beets_dir: Path
) -> None:
    """In the playlist's row, whose statistics can't be read then."""
    writable(beets_dir)
    hey = library.items["Hey You"]

    async def main(service: LibraryService) -> None:
        rows: list[int] = []
        pane = PlaylistPane(service, lambda rows: None)
        service.on_rated = lambda ids: rows.extend(pane.statistics_changed(ids))
        pane.update([Entry(i) for i in await service.playlist_items([hey])])
        assert pane.row(0).rating == 0
        other = sqlite3.connect(library.path, isolation_level=None)
        other.execute("BEGIN EXCLUSIVE")
        try:
            service.rate([hey], 7)
            assert service.statistics_now([hey]) is None
            assert rows == [0] and pane.row(0).rating == 7
        finally:
            other.close()
        await written(service)
        async with asyncio.timeout(5):
            while pane.statistics.is_stale(hey):
                await asyncio.sleep(0.001)
        assert pane.row(0).rating == 7
        pane.close()

    with_service(main)


def test_a_count_that_isnt_a_number_starts_over(
    library: Library, beets_dir: Path
) -> None:
    writable(beets_dir)
    hey = library.items["Hey You"]
    connection = sqlite3.connect(library.path)
    with connection:
        connection.execute(
            "INSERT INTO item_attributes (entity_id, key, value)"
            " VALUES (?, 'skip_count', 'often')",
            (hey,),
        )
    connection.close()

    async def main(service: LibraryService) -> None:
        service.count_skip(hey)

    with_service(main)
    assert fields(library, "Hey You")["skip_count"] == "1"
    # Without the plugin, beets doesn't know the field's type and gives
    # the text.
    assert services._count({"skip_count": "often"}, "skip_count") == 1
    assert services._count({"skip_count": "2"}, "skip_count") == 3


def test_rating_a_track_that_is_gone(
    library: Library, beets_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The others are rated; nothing needs to listen."""
    writable(beets_dir)

    async def main(service: LibraryService) -> None:
        service.rate([999_999, library.items["Hey You"]], 5)
        await written(service)

    with_service(main)
    assert fields(library, "Hey You")["fmps_rating"] == "0.5"
    assert "couldn't be saved" not in capsys.readouterr().err


def test_closing_doesnt_wait_forever(
    library: Library,
    beets_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    writable(beets_dir)
    monkeypatch.setattr(services, "FINISH_WRITES", 0.1)
    other = sqlite3.connect(library.path, isolation_level=None)

    async def main(service: LibraryService) -> None:
        other.execute("BEGIN IMMEDIATE")
        service.count_play(library.items["Hey You"], 0)

    with_service(main)
    other.close()
    assert "stayed locked" in capsys.readouterr().err


@pytest.mark.usefixtures("library")
def test_read_only() -> None:
    async def main(service: LibraryService) -> None:
        with pytest.raises(ReadOnlyError):
            service.rate([1], 5)
        assert service.ratings_now([1]) == {1: 0}

    with_service(main)
