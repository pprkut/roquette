# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The covers of releases in a view's rows."""

import asyncio
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from roquette import covers
from roquette.covers import Pixels
from roquette.threads import Inbox
from roquette.ui.covers import ReleaseCovers

# The covers' files, by the width of their images; the others can't be read.
WIDTHS = {"/old.jpg": 1, "/new.jpg": 2}
OLD, NEW, GONE = Path("/old.jpg"), Path("/new.jpg"), Path("/gone.jpg")


class Loads:
    """Stands in for `load_cover`: each waits until it's let go."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.go = threading.Semaphore(0)

    def __call__(self, path: Path, size: int, thumbnails: Path | None) -> Pixels:
        self.started.append(str(path))
        assert self.go.acquire(timeout=10)
        width = WIDTHS[str(path)]
        return Pixels(width, 1, bytes(3 * width))


type Test = Callable[[ReleaseCovers, Loads, list[int]], Awaitable[None]]


async def until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.001)


def run(monkeypatch: pytest.MonkeyPatch, test: Test) -> None:
    async def main() -> None:
        loads, told = Loads(), list[int]()
        monkeypatch.setattr(covers, "load_cover", loads)
        inbox = Inbox(asyncio.get_running_loop())
        release_covers = ReleaseCovers(40, None, inbox, 1 << 20, told.append)
        try:
            await test(release_covers, loads, told)
        finally:
            loads.go.release(100)
            release_covers.close()

    asyncio.run(main())


def test_another_file_while_the_old_one_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    """The old one, once it's loaded, isn't taken for the new one."""

    async def test(covers: ReleaseCovers, loads: Loads, told: list[int]) -> None:
        assert covers.get(1, OLD).loading
        await until(lambda: loads.started == [str(OLD)])
        assert covers.get(1, NEW).loading
        loads.go.release()
        # The old one was delivered before the new one is begun.
        await until(lambda: loads.started == [str(OLD), str(NEW)])
        await asyncio.sleep(0.01)
        assert told == [] and covers.cached == (0, 0)
        assert covers.get(1, NEW).loading
        loads.go.release()
        await until(lambda: told == [1])
        cover = covers.get(1, NEW)
        assert (cover.image.width, cover.loading) == (2, False)

    run(monkeypatch, test)


def test_no_cover_any_more(monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(covers: ReleaseCovers, loads: Loads, told: list[int]) -> None:
        covers.get(1, OLD)
        await until(lambda: loads.started == [str(OLD)])
        # Removed while it's loaded, or once it was.
        assert not covers.get(1, None).has_cover
        loads.go.release()
        covers.get(2, OLD)
        loads.go.release()
        await until(lambda: told == [2])
        assert len(loads.started) == 2 and covers.cached[0] == 1
        assert not covers.get(2, None).has_cover
        assert covers.cached == (0, 0)
        # There again: the file may have changed.
        assert covers.get(2, OLD).loading

    run(monkeypatch, test)


def test_another_file_for_one_that_cant_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def test(covers: ReleaseCovers, loads: Loads, told: list[int]) -> None:
        loads.go.release(2)
        covers.get(1, GONE)
        await until(lambda: told == [1])
        assert not covers.get(1, GONE).has_cover
        assert covers.get(1, NEW).loading
        await until(lambda: told == [1, 1])
        assert covers.get(1, NEW).image.width == 2

    run(monkeypatch, test)
