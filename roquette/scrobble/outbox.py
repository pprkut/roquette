# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The listens a service hasn't taken yet: a file of JSON lines, one for
each, in roquette's state directory.

A listen is written, and on disk, as soon as it's counted, before it's
sent; it leaves the file once the service has taken it. If Roquette ends
in between, it's sent again at the next start, which both services
notice: a listen of the same track at the same time is one.
"""

import contextlib
import json
import os
import sys
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from roquette.library.listens import ListenedTrack
from roquette.saving import StateThread, write_atomically
from roquette.scrobble.service import Listen, fields
from roquette.threads import Inbox


def encode(listen: Listen) -> str:
    return json.dumps({"listened_at": listen.at, **fields(listen.track)}) + "\n"


def decode(line: str) -> Listen | None:
    """A listen, or None for anything else."""
    try:
        values = json.loads(line)
    except ValueError:
        return None
    if not isinstance(values, dict):
        return None
    at = values.pop("listened_at", None)
    if not _is(at, int) or not values.get("title") or not values.get("artist"):
        return None
    known: dict[str, Any] = {}
    for name, default in _DEFAULTS.items():
        value = values.get(name, default)
        if name == "artists":
            if not isinstance(value, list | tuple):
                return None
            if not all(isinstance(artist, str) for artist in value):
                return None
            value = tuple(value)
        elif name == "length":
            if not _is(value, int | float):
                return None
        elif not _is(value, type(default)):
            return None
        known[name] = value
    return Listen(ListenedTrack(**known), at)


_DEFAULTS = ListenedTrack("", "")._asdict()


def _is(value: Any, kind: Any) -> bool:
    # True and false are numbers to Python.
    return isinstance(value, kind) and not isinstance(value, bool)


class Outbox:
    """On the event loop; the file follows on the state thread. Oldest
    first."""

    def __init__(self, path: Path, inbox: Inbox, thread: StateThread) -> None:
        self.path = path
        self._inbox = inbox
        self._thread = thread
        self._listens: list[Listen] = []
        # Those added before the file was read, which mustn't be written
        # before; None once it was.
        self._early: list[Listen] | None = []
        # The file couldn't be read: nothing is written over it.
        self._unread = False

    def __len__(self) -> int:
        return len(self._listens)

    async def load(self) -> None:
        """Read the listens left from the last time; those added before
        come after them."""
        try:
            self._listens, broken = await self._thread.run(self._inbox, self._read)
        except OSError as error:
            self._unread = True
            _report(f"reading {self.path}: {error}")
        else:
            if broken:
                _report(f"{self.path}: {broken} lines that aren't listens left out")
                # A line cut off by a crash would spoil the next one.
                self._write_all()
        early, self._early = self._early or [], None
        for listen in early:
            self.add(listen)

    def _read(self) -> tuple[list[Listen], int]:
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return [], 0
        lines = text.splitlines()
        listens = [listen for line in lines if (listen := decode(line)) is not None]
        broken = len(lines) - len(listens)
        return listens, broken or (1 if text and not text.endswith("\n") else 0)

    def first(self, number: int) -> list[Listen]:
        return self._listens[:number]

    def add(self, listen: Listen) -> None:
        if self._early is not None:
            self._early.append(listen)
            return
        self._listens.append(listen)
        line = encode(listen)
        self._submit(lambda: self._append(line))

    def remove(self, listens: Collection[Listen]) -> None:
        gone = set(map(id, listens))
        self._listens = [kept for kept in self._listens if id(kept) not in gone]
        self._write_all()

    def _write_all(self) -> None:
        if self._unread:
            return
        text = "".join(map(encode, self._listens))
        self._submit(lambda: self._replace(text))

    def _submit(self, write: Callable[[], None]) -> None:
        def job() -> None:
            try:
                write()
            except OSError as error:
                _report(f"the listens to send couldn't be saved: {error}")

        self._thread.submit(job)

    def _append(self, line: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        # Only for the user, as the other state files.
        with os.fdopen(os.open(self.path, flags, 0o600), "a", encoding="utf-8") as file:
            file.write(line)
            file.flush()
            os.fsync(file.fileno())

    def _replace(self, text: str) -> None:
        if text:
            write_atomically(self.path, text)
        else:
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()


def _report(message: str) -> None:
    print(f"roquette: scrobbling: {message}", file=sys.stderr)
