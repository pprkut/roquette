# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Handing results from worker threads to the event loop.

asyncio's `call_soon_threadsafe` (and with it `run_in_executor`) calls
into Slint's native module on the worker thread. That's where pyo3
releases the Python objects Slint dropped while it didn't hold the GIL,
and Slint's models may only be released on the thread that made them
(slint 1.18.1b1: "PyModelBase is unsendable, but is being dropped on
another thread"). Workers therefore never call Slint: they queue the
callback and wake the event loop through a pipe it watches.
"""

import asyncio
import contextlib
import os
import queue
import threading
from collections.abc import Callable
from concurrent.futures import Executor, Future
from typing import Any


class Inbox:
    """Callbacks posted from any thread, run on the event loop's."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._queue: queue.SimpleQueue[tuple[Callable[..., Any], tuple[Any, ...]]] = (
            queue.SimpleQueue()
        )
        self._read, self._write = os.pipe()
        os.set_blocking(self._read, False)
        os.set_blocking(self._write, False)
        loop.add_reader(self._read, self._drain)

    def post(self, callback: Callable[..., Any], *args: Any) -> None:
        self._queue.put((callback, args))
        # A full pipe already wakes the loop.
        with contextlib.suppress(BlockingIOError):
            os.write(self._write, b"\0")

    async def run[T](self, executor: Executor, function: Callable[[], T]) -> T:
        """`function` on the executor, like `loop.run_in_executor`."""
        return await self.submit(executor, function)

    def submit[T](
        self, executor: Executor, function: Callable[[], T]
    ) -> asyncio.Future[T]:
        """`run` that has queued `function` when it returns."""
        future: asyncio.Future[T] = self._loop.create_future()

        def job() -> None:
            try:
                result = function()
            except BaseException as error:
                self.post(_set_exception, future, error)
            else:
                self.post(_set_result, future, result)

        executor.submit(job)
        return future

    def close(self) -> None:
        self._loop.remove_reader(self._read)
        os.close(self._read)
        os.close(self._write)

    def _drain(self) -> None:
        with contextlib.suppress(BlockingIOError):
            while os.read(self._read, 4096):
                pass
        while True:
            try:
                callback, args = self._queue.get_nowait()
            except queue.Empty:
                return
            # One failing callback mustn't hold up the ones queued after it.
            try:
                callback(*args)
            except Exception as error:
                self._loop.call_exception_handler(
                    {"message": f"Exception in {callback!r}", "exception": error}
                )


class DaemonThread(Executor):
    """A thread that runs one job after the other, started by the first.
    Python doesn't wait for it when it exits, as it does for a
    `ThreadPoolExecutor`'s: for jobs that may take long and may be cut off,
    such as requests to a server that doesn't answer."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._jobs: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._closed = False

    def submit[**P, T](
        self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> Future[T]:
        if self._closed:
            raise RuntimeError(f"{self._name} is closed")
        future: Future[T] = Future()

        def job() -> None:
            if self._closed or not future.set_running_or_notify_cancel():
                return
            try:
                result = fn(*args, **kwargs)
            except BaseException as error:
                future.set_exception(error)
            else:
                future.set_result(result)

        self._jobs.put(job)
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name=self._name, daemon=True
            )
            self._thread.start()
        return future

    def shutdown(self, wait: bool = False, *, cancel_futures: bool = True) -> None:
        """End the thread after the job it's at; those after it are
        dropped."""
        self._closed = True
        self._jobs.put(None)
        if wait and self._thread is not None:
            self._thread.join()

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            job()


def _set_result[T](future: asyncio.Future[T], result: T) -> None:
    if not future.done():
        future.set_result(result)


def _set_exception(future: asyncio.Future[Any], error: BaseException) -> None:
    if not future.done():
        future.set_exception(error)
