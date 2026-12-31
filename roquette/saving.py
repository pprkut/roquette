# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Files in roquette's state directory, written a little after they change.

The live playlist (`roquette.queue.m3u`) and the UI state
(`roquette.settings.state`) are written a little after each change, so
that changes in a row are written once, on a thread they share
(`StateThread`), and when roquette closes, right away. Files are
written atomically, so a crash leaves the previous one.
"""

import asyncio
import logging
import os
import stat
import tempfile
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from roquette.threads import Inbox

log = logging.getLogger(__name__)

# Seconds after a change until the file is written: changes in a row are
# written once.
SAVE_DELAY = 2.0


def write_atomically(
    path: Path, text: str, errors: str = "strict", *, private: bool = True
) -> None:
    """Write a file atomically, on disk before it replaces the one before;
    blocking. Only the user can read it, unless it isn't `private`: then
    it's as other programs make files, or as the one before was."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not all of a long name: the temporary file's would be too long.
    prefix = f".{path.name[:40]}."
    descriptor, temporary = tempfile.mkstemp(prefix=prefix, dir=path.parent)
    written = Path(temporary)
    try:
        if not private:
            try:
                os.fchmod(descriptor, _shared_mode(path))
            except BaseException:
                os.close(descriptor)
                raise
        try:
            file = os.fdopen(descriptor, "w", encoding="utf-8", errors=errors)
        except BaseException:
            os.close(descriptor)
            raise
        with file:
            file.write(text)
            file.flush()
            # Or after a crash the name may be the new file's, empty.
            os.fsync(file.fileno())
        written.replace(path)
    except BaseException:
        written.unlink()
        raise


def _shared_mode(path: Path) -> int:
    """The permissions of the file there is, or of a new one."""
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        # The umask can only be read by setting it, for all threads.
        status = Path("/proc/self/status").read_text(encoding="utf-8")
        umask = next(
            (
                int(line.split()[1], 8)
                for line in status.splitlines()
                if line.startswith("Umask:")
            ),
            0o077,
        )
        return 0o666 & ~umask


class StateThread:
    """The thread the state files are read and written on, started when
    first needed."""

    def __init__(self) -> None:
        self._executor: ThreadPoolExecutor | None = None

    def submit(self, function: Callable[[], None]) -> Future[None]:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(1, thread_name_prefix="roquette state")
        return self._executor.submit(function)

    async def run[T](self, inbox: Inbox, function: Callable[[], T]) -> T:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(1, thread_name_prefix="roquette state")
        return await inbox.run(self._executor, function)

    def close(self) -> None:
        """Wait for what was handed to the thread, and end it."""
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None


class LaterFile[S, T]:
    """A file written a little after it changed (`changed(value)`): what
    `snapshot(value)` returns on the event loop then is written by `save`
    on the state thread; what changed since is written when it closes."""

    def __init__(
        self,
        path: Path,
        inbox: Inbox,
        save: Callable[[Path, T], None],
        snapshot: Callable[[S], T],
        *,
        what: str,
        thread: StateThread | None = None,
        delay: float = SAVE_DELAY,
    ) -> None:
        self.path = path
        self.delay = delay
        # For messages: "couldn't save {what}".
        self.what = what
        self._inbox = inbox
        self._save_data = save
        self._take_snapshot = snapshot
        self._own_thread = thread is None
        self.thread = thread if thread is not None else StateThread()
        self._value: S | None = None
        self._timer: asyncio.TimerHandle | None = None
        # The write handed to the thread last.
        self._pending: Future[None] | None = None
        self._closed = False
        # Changed since it was last written (or since the write on its way
        # took its snapshot).
        self._dirty = False

    @property
    def _writing(self) -> bool:
        """A write was handed to the thread and hasn't finished."""
        return self._pending is not None and not self._pending.done()

    def changed(self, value: S) -> None:
        """Write `value` in a little while."""
        if self._closed:
            return
        self._value = value
        self._dirty = True
        if self._timer is None:
            loop = asyncio.get_running_loop()
            self._timer = loop.call_later(self.delay, self._save)

    def _save(self) -> None:
        self._timer = None
        if self._writing:
            # Once it's written, this change is.
            self._timer = asyncio.get_running_loop().call_later(self.delay, self._save)
            return
        if self._value is None or not self._dirty:
            return
        data = self._take_snapshot(self._value)
        self._dirty = False
        # Handed to the thread right away, so that `close` waits for it.
        self._pending = self.thread.submit(lambda: self._write(data))

    def _write(self, data: T) -> None:
        try:
            self._save_data(self.path, data)
        except OSError as error:
            log.warning("couldn't save %s: %s", self.what, error)

    def close(self, value: S | None = None) -> None:
        """Write what changed now, with `value` the last change if given;
        blocking. Needs no running event loop."""
        if value is not None and not self._closed:
            self._value = value
            self._dirty = True
        self._closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._pending is not None:
            # A write on its way finishes first.
            self._pending.result()
            self._pending = None
        if self._dirty and self._value is not None:
            self._dirty = False
            self._write(self._take_snapshot(self._value))
        if self._own_thread:
            self.thread.close()
