# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Files written a little after they change (the live playlist's
behaviour is tested in test_m3u.py)."""

import asyncio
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
