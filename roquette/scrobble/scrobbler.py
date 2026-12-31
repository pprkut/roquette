# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Follows what plays, on the event loop, and tells the services.

What's playing now is told once, when it isn't just being skipped over
(`PlayTracker`'s `settled`), and never made up for. A listen goes into
each service's outbox when it counts as a play, and is sent right away;
if that fails, again with the next listen, and after a while: from a
minute, twice as long each time, up to an hour. Nothing is polled: with
an empty outbox no timer runs.

A service that refuses the account isn't asked again until the next
start; its listens are kept.
"""

import asyncio
import sqlite3
import sys
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from typing import Any, Protocol

from roquette.library import LibraryError
from roquette.library.listens import ListenedTrack
from roquette.scrobble.outbox import Outbox
from roquette.scrobble.service import (
    Answer,
    Listen,
    Refused,
    Rejected,
    ScrobbleService,
    Unavailable,
)

# Seconds until what failed is tried again: the first time, and at most.
RETRY_FIRST = 60.0
RETRY_MOST = 3600.0


class Timer(Protocol):
    def cancel(self) -> None: ...


class Run(Protocol):
    """Runs a blocking function on the scrobbling thread."""

    def __call__[T](self, function: Callable[[], T], /) -> Awaitable[T]: ...


type CallLater = Callable[[float, Callable[[], None]], Timer]


class Submitter:
    """Sends one service what's in its outbox."""

    def __init__(
        self,
        service: ScrobbleService,
        outbox: Outbox,
        run: Run,
        call_later: CallLater,
        on_problem: Callable[[], None] = lambda: None,
    ) -> None:
        self.service = service
        self.outbox = outbox
        self._run = run
        self._call_later = call_later
        self._on_problem = on_problem
        # Why the service refuses the account, if it does.
        self.problem: str | None = None
        self._connected = False
        self._closed = False
        # One request at a time.
        self._lock = asyncio.Lock()
        self._sending: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._playing: ListenedTrack | None = None
        # The timer to try again. `_held`: not before, as the service
        # asked for; else a new listen is a reason to try.
        self._retry: Timer | None = None
        self._held = False
        self._failures = 0

    @property
    def _idle(self) -> bool:
        """Nothing may be sent now."""
        return self._closed or self.problem is not None or self._held

    def add(self, listen: Listen) -> None:
        if self.service.wants(listen):
            self.outbox.add(listen)
            self.wake()

    def wake(self) -> None:
        """Send what's in the outbox, unless that's being done."""
        if self._idle or self._sending is not None or not len(self.outbox):
            return
        self._drop_retry()
        self._sending = self._spawn(self._send_all())

    def now_playing(self, track: ListenedTrack) -> None:
        self._playing = track
        if not self._idle:
            self._spawn(self._send_playing(track))

    def close(self) -> None:
        self._closed = True
        self._drop_retry()
        for task in self._tasks:
            task.cancel()

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _request[T](self, function: Callable[[], T]) -> T:
        """One request, with the errors of `service` only. An error in
        Roquette or an answer nobody thought of mustn't lose listens: they
        count as one to try again."""
        try:
            if not self._connected:
                await self.service.connect()
                self._connected = True
            return await self._run(function)
        except (Unavailable, Refused, Rejected):
            raise
        except Exception as error:
            raise Unavailable(f"{type(error).__name__}: {error}") from error

    async def _send_playing(self, track: ListenedTrack) -> None:
        async with self._lock:
            if self._idle or track is not self._playing:
                # Another one plays by now.
                return
            try:
                await self._request(lambda: self.service.now_playing(track))
            except Refused as error:
                self._refused(error)
            except Rejected:
                pass
            except Unavailable as error:
                if error.after is not None:
                    self._try_again(error)
            else:
                # The service is there (again).
                self.wake()

    async def _send_all(self) -> None:
        try:
            await self._send_batches()
        finally:
            # Here, not once the task is done: a listen added in between
            # would wait for the next one.
            self._sending = None

    async def _send_batches(self) -> None:
        # How many are left to be sent one by one.
        single = 0
        while len(self.outbox) and not self._idle:
            listens = self.outbox.first(1 if single else self.service.batch)
            async with self._lock:
                if self._idle:
                    return
                try:
                    answer = await self._request(
                        lambda listens=listens: self.service.submit(listens)  # type: ignore[misc]
                    )
                except Refused as error:
                    self._refused(error)
                    return
                except Unavailable as error:
                    self._try_again(error)
                    return
                except Rejected as error:
                    if len(listens) > 1:
                        # One of them, most likely: the others are fine.
                        single = len(listens)
                        continue
                    answer = Answer({0: str(error)})
            self._failures = 0
            single = max(0, single - len(listens))
            self._taken(listens, answer)
            if answer.later:
                self._try_again(
                    Unavailable("it takes no more listens today", RETRY_MOST)
                )

    def _taken(self, listens: Sequence[Listen], answer: Answer) -> None:
        for n, reason in answer.ignored.items():
            track = listens[n].track
            self._report(
                f"doesn't take the listen of {track.artist} – {track.title}: {reason}"
            )
        done = [listen for n, listen in enumerate(listens) if n not in answer.later]
        if done:
            self.outbox.remove(done)

    def _refused(self, error: Refused) -> None:
        self.problem = f"{self.service.name} {error}"
        self._report(f"{error}; the listens are kept until the next start")
        self._on_problem()

    def _try_again(self, error: Unavailable) -> None:
        self._drop_retry()
        delay = min(RETRY_FIRST * 2**self._failures, RETRY_MOST)
        if error.after is not None:
            delay = error.after
            self._held = True
        if not self._failures:
            # Once, not every time.
            self._report(f"{error}; the listens are sent later")
        self._failures = min(self._failures + 1, 10)

        def again() -> None:
            self._retry = None
            self._held = False
            self.wake()

        self._retry = self._call_later(delay, again)

    def _drop_retry(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def _report(self, message: str) -> None:
        print(f"roquette: scrobbling: {self.service.name}: {message}", file=sys.stderr)


class Scrobbler:
    def __init__(
        self,
        read: Callable[[int], Awaitable[ListenedTrack | None]],
        submitters: Sequence[Submitter],
        on_close: Callable[[], None] = lambda: None,
    ) -> None:
        """`read` gets what the library has of a track."""
        self._read = read
        self.submitters = submitters
        self._on_close = on_close
        # The track that plays, and what's read of it.
        self._track: tuple[int, asyncio.Task[ListenedTrack | None]] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def problems(self) -> list[str]:
        """What the user has to do something about."""
        return [s.problem for s in self.submitters if s.problem is not None]

    async def start(self) -> None:
        """Send what's left from the last time."""
        for submitter in self.submitters:
            await submitter.outbox.load()
            submitter.wake()

    def playing(self, item_id: int) -> None:
        """A track plays, and has for a few seconds."""
        reading = self._spawn(self._describe(item_id))
        self._track = (item_id, reading)

        async def tell() -> None:
            track = await reading
            if track is not None and self._track == (item_id, reading):
                for submitter in self.submitters:
                    submitter.now_playing(track)

        self._spawn(tell())

    def played(self, item_id: int, at: float) -> None:
        """A track started `at` was listened to."""
        known = self._track
        reading = known[1] if known is not None and known[0] == item_id else None

        async def add() -> None:
            track = await reading if reading is not None else None
            if track is None:
                track = await self._describe(item_id)
            if track is None:
                return
            for submitter in self.submitters:
                submitter.add(Listen(track, int(at)))

        self._spawn(add())

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        for submitter in self.submitters:
            submitter.close()
        self._on_close()

    async def _describe(self, item_id: int) -> ListenedTrack | None:
        """None for a track that's gone, or without a title or an artist:
        neither service takes that."""
        try:
            track = await self._read(item_id)
        except (LibraryError, sqlite3.Error) as error:
            print(f"roquette: scrobbling: reading the track: {error}", file=sys.stderr)
            return None
        return track if track is not None and track.title and track.artist else None

    def _spawn[T](self, coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task
