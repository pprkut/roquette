# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The search and the library service."""

import asyncio
import contextlib
import sqlite3
from array import array
from collections.abc import Awaitable, Callable, Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from roquette.library import LibraryError
from roquette.library.config import read_config
from roquette.library.grouping import ArtistGroups, Groups
from roquette.library.query import QueryError, Stopped
from roquette.library.search import Search
from roquette.library.service import Collection, LibraryService, ReadOnlyError
from roquette.threads import Inbox
from tests.conftest import Library
from tests.test_playlists import WRITABLE, add_config, enable


def run[T](main: Callable[[Inbox], Awaitable[T]]) -> T:
    async def with_inbox() -> T:
        inbox = Inbox(asyncio.get_running_loop())
        try:
            return await main(inbox)
        finally:
            inbox.close()

    return asyncio.run(with_inbox())


def writable(beets_dir: Path) -> None:
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as file:
        file.write("roquette:\n  library:\n    writable: yes\n")


# The search


def test_search_runs_the_latest_text() -> None:
    ran: list[str] = []
    found: list[tuple[str, int]] = []

    async def main(inbox: Inbox) -> None:
        release = asyncio.Event()

        async def query(text: str, stop: Callable[[], bool]) -> int:
            ran.append(text)
            if text == "p":
                await release.wait()
            return len(text)

        search = Search(query, lambda text, result: found.append((text, result)))
        search.set_text("p")
        await asyncio.sleep(0)
        for text in ["pi", "pin", " pink  floyd "]:
            search.set_text(text)
        release.set()
        await search.wait()
        # The same text again (whitespace aside) doesn't run again.
        search.set_text("pink floyd")
        await search.wait()

    run(main)
    assert ran == ["p", "pink floyd"]
    assert found == [("pink floyd", 10)]


def test_search_stops_slow_queries() -> None:
    found: list[str] = []

    async def main(inbox: Inbox) -> None:
        started = asyncio.Event()

        async def query(text: str, stop: Callable[[], bool]) -> str:
            if text == "slow":
                started.set()
                while not stop():
                    await asyncio.sleep(0.001)
                raise Stopped
            return text

        search = Search(query, lambda text, result: found.append(result))
        search.set_text("slow")
        await started.wait()
        search.set_text("fast")
        await search.wait()

    run(main)
    assert found == ["fast"]


def test_search_reports_invalid_queries() -> None:
    found: list[str] = []
    failed: list[tuple[str, str]] = []

    async def main(inbox: Inbox) -> None:
        async def query(text: str, stop: Callable[[], bool]) -> str:
            if text.endswith(":"):
                raise QueryError("incomplete")
            return text

        search = Search(
            query,
            lambda text, result: found.append(result),
            lambda text, message: failed.append((text, message)),
        )
        search.set_text("year:")
        await search.wait()
        search.set_text("year:1975")
        await search.wait()

    run(main)
    assert failed == [("year:", "incomplete")]
    assert found == ["year:1975"]


def test_search_after_cancel() -> None:
    """A search started as the cancelled one ends runs alone."""
    running: list[str] = []
    overlapped: list[set[str]] = []

    async def main(inbox: Inbox) -> None:
        release = asyncio.Event()

        async def query(text: str, stop: Callable[[], bool]) -> str:
            running.append(text)
            if len(running) > 1:
                overlapped.append(set(running))
            try:
                await release.wait()
            finally:
                running.remove(text)
            return text

        search = Search(query, lambda text, result: None)
        search.set_text("a")
        await asyncio.sleep(0)
        search.cancel()
        search.set_text("b")
        # The cancelled query ends.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        search.set_text("bc")
        await asyncio.sleep(0)
        release.set()
        await search.wait()

    run(main)
    assert overlapped == []


# The service


def test_service_reads(library: Library) -> None:
    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config())
        try:
            settings = await service.open()
            assert settings.writable is False
            assert not service.writable
            assert service.plugins == ["roquette"]
            collection = await service.collection()
            assert len(collection.index.tracks) == len(library.items)
            assert len(collection.groups) == 8
            assert len(collection.versions) == 3
            found = await service.query("pink year:1979")
            assert len(found) == 4
            text = await service.track_text(found[:1])
            assert text[found[0]].album == "The Wall"
            wall = library.albums[("The Wall", "album")]
            releases = await service.release_text([wall])
            assert releases[wall].title == "The Wall"
            media = await service.medium_text(found[:1])
            assert media[found[0]].disc == 1
            versions = await service.version_text(found[:1])
            assert versions == service.version_text_now(found[:1])
            assert versions[found[0]].album == "The Wall"
            playables = await service.playables(list(found))
            assert [p.id for p in playables] == list(found)
            with pytest.raises(QueryError):
                await service.query('"pink')
            with pytest.raises(ReadOnlyError):
                await service.store(found[0], lambda item: {"play_count": 1})
        finally:
            service.close()

    run(main)


@pytest.mark.usefixtures("beets_dir")
def test_service_without_a_library() -> None:
    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config())
        try:
            with pytest.raises(LibraryError, match="no beets library"):
                await service.open()
        finally:
            service.close()

    run(main)


def test_service_with_a_config_file(library: Library, tmp_path: Path) -> None:
    other = tmp_path / "other.yaml"
    other.write_text("library: /nowhere/library.db\n", encoding="utf-8")

    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config(other))
        try:
            with pytest.raises(LibraryError, match="/nowhere/library"):
                await service.open()
        finally:
            service.close()

    run(main)


def test_service_writes(library: Library, beets_dir: Path) -> None:
    writable(beets_dir)
    item_id = library.items["Hey You"]

    def add_play(item: Any) -> dict[str, int]:
        return {"play_count": int(item.get("play_count", 0)) + 1}

    async def main(inbox: Inbox) -> int:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            assert service.writable
            await service.store(item_id, add_play)
            await service.store(item_id, add_play)
            return len(await service.query("play_count:2"))
        finally:
            service.close()

    assert run(main) == 1


def test_service_writes_playlists_while_the_database_is_locked(
    library: Library, beets_dir: Path
) -> None:
    enable(beets_dir, "playlist")
    add_config(beets_dir, WRITABLE + "playlist:\n  playlist_dir: lists\n")
    (beets_dir / "lists").mkdir()
    other = sqlite3.connect(beets_dir / "library.db", isolation_level=None)

    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            other.execute("BEGIN EXCLUSIVE")
            service.rate([library.items["Xtal"]], 8)
            for name in ("One", "Two"):
                service.save_playlist(name, [(b"/a.flac", False)])
        finally:
            service.close()

    try:
        run(main)
    finally:
        other.close()
    assert {path.name for path in (beets_dir / "lists").iterdir()} == {
        "One.m3u",
        "Two.m3u",
    }


def test_service_reports_outside_changes(library: Library, beets_dir: Path) -> None:
    """Changes by other programs, not roquette's own writes."""
    writable(beets_dir)
    item_id = library.items["Hey You"]
    changes: list[int] = []

    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            service.watch(lambda: changes.append(1), delay=0.1)
            await service.store(item_id, lambda item: {"play_count": 1})
            await asyncio.sleep(0.4)
            assert changes == []
            other = sqlite3.connect(library.path)
            with other:
                other.execute("UPDATE items SET title = 'Hey' WHERE id = ?", (item_id,))
            other.close()
            await asyncio.sleep(0.4)
            assert changes == [1]
            text = await service.track_text([item_id])
            assert text[item_id].title == "Hey"
        finally:
            service.close()

    run(main)


def test_service_read_only_reports_outside_changes(library: Library) -> None:
    changes: list[int] = []

    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            service.watch(lambda: changes.append(1), delay=0.1)
            # Reading doesn't count.
            await service.collection()
            await asyncio.sleep(0.3)
            assert changes == []
            other = sqlite3.connect(library.path)
            with other:
                other.execute("UPDATE items SET title = 'Hey'")
            other.close()
            await asyncio.sleep(0.4)
            assert changes == [1]
        finally:
            service.close()

    run(main)


@pytest.mark.parametrize("write", [False, True])
def test_service_reads_a_replaced_database(
    library: Library, beets_dir: Path, write: bool
) -> None:
    """A database moved over the old one, as a restored backup is."""
    if write:
        writable(beets_dir)
    item_id = library.items["Hey You"]
    changes: list[int] = []
    database = Path(library.path)
    copy = database.with_name("copy.blb")

    async def main(inbox: Inbox) -> None:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            service.watch(lambda: changes.append(1), delay=0.1)
            await service.track_text([item_id])
            other = sqlite3.connect(copy)
            with other:
                sqlite3.connect(database).backup(other)
                other.execute("UPDATE items SET title = 'Hey' WHERE id = ?", (item_id,))
            other.close()
            copy.replace(database)
            await asyncio.sleep(0.4)
            assert changes == [1]
            text = await service.track_text([item_id])
            assert text[item_id].title == "Hey"
            if write:
                await service.store(item_id, lambda item: {"play_count": 4})
                assert list(await service.query("play_count:4")) == [item_id]
        finally:
            service.close()

    run(main)


def test_service_updates_a_writable_library_first(
    library: Library, beets_dir: Path
) -> None:
    """With writes allowed, the write library updates an outdated
    database, as `beet` would, before the read-only one opens it."""
    writable(beets_dir)
    connection = sqlite3.connect(library.path)
    with connection:
        connection.execute("DELETE FROM migrations WHERE name = 'relative_path'")
    connection.close()

    async def main(inbox: Inbox) -> int:
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            return len((await service.collection()).index.tracks)
        finally:
            service.close()

    assert run(main) == len(library.items)


def test_tracks_of_a_release() -> None:
    # A release of tracks 5 and 6, and a singleton, 7.
    groups = Groups(array("I", [0, 2, 3]), array("q", [9, 0]), array("I", [1, 1]))
    tracks = SimpleNamespace(ids=array("q", [5, 6, 7]), artists=array("I", [0, 0, 1]))
    index = SimpleNamespace(tracks=tracks, artists=["A", "B"])
    collection = Collection(cast(Any, index), groups, ArtistGroups(), {})
    assert collection.album_tracks(9) == [5, 6]
    assert collection.album_tracks(1) == []
    assert collection.position(7) == 2
    assert collection.position(8) is None


def test_rows_on_screen_read_right_away(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the event loop's thread, without waiting: None while another
    program holds a lock, then again once it's gone."""
    from roquette.library import screen

    monkeypatch.setattr(screen, "BACK_OFF", 0.0)
    reader = screen.ScreenReader(read_config(None))
    ids = [library.items["Come Together"], library.items["Xtal"]]
    texts = reader.track_text(ids)
    assert texts is not None
    assert [texts[i].title for i in ids] == ["Come Together", "Xtal"]
    album = library.albums[("Abbey Road", "album")]
    releases = reader.release_text([album, 9999])
    assert releases is not None
    assert list(releases) == [album]
    assert releases[album].cover == library.music / "Abbey Road" / "cover.jpg"
    media = reader.medium_text([library.items["Hey You"]])
    assert media is not None
    assert [m.disc for m in media.values()] == [2]
    single, xtal = library.items["Wish You Were Here (single)"], ids[1]
    versions = reader.version_text([single, xtal, 9999])
    assert versions is not None and list(versions) == [single, xtal]
    assert versions[single][:7] == (
        library.albums[("Wish You Were Here", "single")],
        "Wish You Were Here",
        "",
        "",
        "Wish You Were Here (single)",
        "Pink Floyd",
        "FLAC",
    )
    assert versions[single][7:10] == (24, 96000, 2_800_000)
    assert versions[xtal].album_id == 0
    locker = sqlite3.connect(library.path)
    locker.execute("BEGIN EXCLUSIVE")
    assert reader.track_text(ids) is None
    assert reader.busy == 1
    locker.rollback()
    locker.close()
    assert reader.track_text(ids) is not None
    reader.close()


def test_rows_on_screen_are_read_in_one_transaction(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A commit between the statements of a read (more ids than fit in
    one) isn't seen by the rest of it."""
    from roquette.library import index, screen

    ids = [library.items["Come Together"], library.items["Xtal"]]

    def one_by_one(wanted: Sequence[int], size: int = 1) -> Iterator[list[int]]:
        for i, item_id in enumerate(wanted):
            if i:
                # Doesn't get its lock while the read holds its own (a
                # rollback journal); else committed, but not seen.
                writer = sqlite3.connect(library.path, timeout=0)
                with contextlib.suppress(sqlite3.OperationalError), writer:
                    writer.execute("UPDATE items SET title = 'New'")
                writer.close()
            yield [item_id]

    monkeypatch.setattr(index, "chunks", one_by_one)
    reader = screen.ScreenReader(read_config(None))
    texts = reader.track_text(ids)
    assert texts is not None
    assert [texts[i].title for i in ids] == ["Come Together", "Xtal"]
    reader.close()


def test_rows_on_screen_that_cant_be_converted_go_to_the_reader(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read runs inside a view's model: an error of the conversion
    isn't raised there, the reader reads the rows and reports it."""
    from roquette.library import screen

    def broken(connection: sqlite3.Connection, ids: Sequence[int]) -> None:
        raise ValueError("can't convert")

    monkeypatch.setattr(screen, "read_track_text", broken)
    reader = screen.ScreenReader(read_config(None))
    assert reader.track_text([library.items["Xtal"]]) is None
    assert reader.busy == 1
    # Not tried again for a while: those go to the reader, too.
    monkeypatch.undo()
    assert reader.track_text([library.items["Xtal"]]) is None
    assert reader.busy == 2
    reader.close()
