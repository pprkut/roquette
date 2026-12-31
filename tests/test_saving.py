# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Files written a little after they change (the live playlist's
behaviour is tested in test_m3u.py)."""

import asyncio
import os
import stat
import threading
from pathlib import Path

from roquette.saving import LaterFile, StateThread, write_atomically
from roquette.threads import Inbox


def test_files_share_a_thread(tmp_path: Path) -> None:
    """Both are written on the one thread, and closing them writes what
    changed since."""
    threads: set[str] = set()

    def save(path: Path, text: str) -> None:
        threads.add(threading.current_thread().name)
        write_atomically(path, text)

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        thread = StateThread()
        a = LaterFile(tmp_path / "a", inbox, save, str.upper, what="a", thread=thread)
        b = LaterFile(tmp_path / "b", inbox, save, str.upper, what="b", thread=thread)
        a.delay = b.delay = 0.0
        a.changed("one")
        b.changed("two")
        async with asyncio.timeout(10):
            while not (a.path.exists() and b.path.exists()):
                await asyncio.sleep(0.005)
        a.delay = 10
        a.changed("three")
        a.close()
        b.close()
        # The thread is the caller's: still there.
        assert thread._executor is not None
        thread.close()
        inbox.close()

    asyncio.run(main())
    assert (tmp_path / "a").read_text() == "THREE"
    assert (tmp_path / "b").read_text() == "TWO"
    # The changes in the state thread, the last one as it closed.
    assert threads == {"roquette state_0", threading.main_thread().name}


def test_a_change_while_writing_waits_for_the_write(tmp_path: Path) -> None:
    """A change while a write is on its way is written after it, not
    alongside it; a file without a thread of its own's ends it."""
    written: list[str] = []
    writing, release = threading.Event(), threading.Event()

    def save(path: Path, text: str) -> None:
        writing.set()
        release.wait(10)
        written.append(text)

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        file = LaterFile(tmp_path / "f", inbox, save, str.upper, what="f", delay=0.0)
        file.changed("one")
        async with asyncio.timeout(10):
            while not writing.is_set():
                await asyncio.sleep(0.005)
        file.changed("two")
        # Its timer finds the write on its way, and waits.
        await asyncio.sleep(0.05)
        assert written == []
        release.set()
        async with asyncio.timeout(10):
            while written != ["ONE", "TWO"]:
                await asyncio.sleep(0.005)
        file.close()
        assert file.thread._executor is None
        inbox.close()

    asyncio.run(main())


def test_the_state_thread_runs_and_returns() -> None:
    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        thread = StateThread()
        assert await thread.run(inbox, threading.current_thread) is not (
            threading.current_thread()
        )
        thread.close()
        inbox.close()

    asyncio.run(main())


def test_who_can_read_a_file_written(tmp_path: Path) -> None:
    def mode(path: Path) -> int:
        return stat.S_IMODE(path.stat().st_mode)

    # As long as a name can be.
    path = tmp_path / ("é" * 127)
    before = os.umask(0o027)
    try:
        write_atomically(path, "one")
        assert mode(path) == 0o600
        path.unlink()
        write_atomically(path, "one", private=False)
        assert mode(path) == 0o640
        # As the one before was.
        path.chmod(0o664)
        write_atomically(path, "two", private=False)
        assert mode(path) == 0o664
    finally:
        os.umask(before)
    assert path.read_text() == "two"
    assert list(tmp_path.iterdir()) == [path]
