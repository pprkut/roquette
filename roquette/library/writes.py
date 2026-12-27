# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Writing to the beets database while `beet` may be writing too.

S3's write strategy (docs/decisions/0003-library.md):

- Writes go through a `Library` of their own (`WriteLibrary`): beets
  lets one transaction run at a time per `Library`, and a write waiting
  for another process' lock would otherwise hold up every read.
- Its transactions always release beets' lock and roll back what failed.
  beets 2.14's `Transaction.__exit__` leaves its lock taken when the
  commit fails ("database is locked"), and the `Library` then hangs at
  its next query.
- They take SQLite's write lock when they begin (`BEGIN IMMEDIATE`).
  Python's `sqlite3` only begins a transaction at the first write, so an
  item read before it could be changed by another process before
  roquette writes it back, and that change would be lost.
- The SQLite timeout is short, and a write that found the database
  locked is tried again later, with the lock released in between, so
  other threads aren't blocked while it waits.
"""

import contextlib
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping
from types import TracebackType
from typing import Any, Self

import beets.library
from beets.dbcore.db import Transaction


class SafeTransaction(Transaction):
    # Takes the write lock before the transaction reads.
    begin = "BEGIN IMMEDIATE"

    def __enter__(self) -> Self:
        with self.db._tx_stack() as stack:
            root = not stack
        super().__enter__()
        if root:
            try:
                self.db._connection().execute(self.begin)
            except BaseException:
                with self.db._tx_stack() as stack:
                    stack.pop()
                self.db._db_lock.release()
                raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None:
        self.db.revision += self._mutated
        with self.db._tx_stack() as stack:
            assert stack.pop() is self
            root = not stack
        if not root:
            return None
        try:
            if exc_value is None:
                self.db._connection().commit()
            else:
                self.db._connection().rollback()
        except BaseException:
            self.db._connection().rollback()
            raise
        finally:
            self._mutated = False
            self.db._db_lock.release()
        return None


class WriteLibrary(beets.library.Library):
    """The beets library for roquette's writes."""

    def __init__(self, path: str, directory: str, timeout: float = 0.2) -> None:
        # While beets opens it, its own transactions: updating the
        # database to its schema, beets backs it up from within one, and
        # SQLite's backup can't read a database its connection holds the
        # write lock of (Python's `backup()` then retries for ever).
        self._opened = False
        super().__init__(path, directory, set_music_dir=False)
        self._opened = True
        # Connections are made per thread when first used; the writer
        # thread's gets this timeout.
        self.timeout = timeout
        self._close()

    def transaction(self) -> Transaction:
        if not self._opened:
            return super().transaction()
        return SafeTransaction(self)


def is_locked(error: BaseException) -> bool:
    return isinstance(error, sqlite3.OperationalError) and "locked" in str(error)


def retrying[T](
    job: Callable[[], T],
    give_up_after: float = 300,
    sleep: Callable[[float], None] = time.sleep,
    retried: Callable[[], None] = lambda: None,
    stop: Callable[[], bool] = lambda: False,
) -> T:
    """Run `job` (one transaction) until the database isn't locked.

    Between tries, it waits with growing pauses (up to 1 s), with beets'
    lock released, and calls `retried`. Raises the last error when the
    database stayed locked for `give_up_after` seconds, or as soon as
    `stop` returns true. For reads too: in the rollback journal, `beet`
    can hold the exclusive lock for longer than SQLite's timeout.
    """
    start = time.monotonic()
    delay = 0.01
    while True:
        try:
            return job()
        except sqlite3.OperationalError as error:
            if (
                not is_locked(error)
                or time.monotonic() - start > give_up_after
                or stop()
            ):
                raise
            retried()
            sleep(delay)
            delay = min(delay * 2, 1.0)


def write_retrying(
    write: Callable[[], None],
    give_up_after: float = 300,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """`retrying` for a write; returns the number of retries."""
    retries = 0

    def count() -> None:
        nonlocal retries
        retries += 1

    retrying(write, give_up_after, sleep, count)
    return retries


def store_fields(
    library: WriteLibrary,
    item_ids: int | Iterable[int],
    update: Callable[[Any], Mapping[str, Any]],
) -> None:
    """Set fields of an item, or of several, in one transaction: `update`
    gets each item as it is in the database and returns the new values;
    None removes a flexible attribute, and no values leave the item as
    it is. Items not in the library are left out."""
    with library.transaction():
        for item_id in [item_ids] if isinstance(item_ids, int) else item_ids:
            item = library.get_item(item_id)
            if item is None:
                continue
            values = update(item)
            for name, value in values.items():
                if value is not None:
                    item[name] = value
                else:
                    # Not there: nothing to remove.
                    with contextlib.suppress(KeyError):
                        del item[name]
            if values:
                item.store(fields=list(values))
