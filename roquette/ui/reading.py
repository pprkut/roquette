# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Reading the library for a view that may have moved on meanwhile."""

import asyncio
import sqlite3
import sys
from collections.abc import Awaitable, Callable

# How long until the library is read again when it can't be.
RETRY_SECONDS = 2.0


async def read_until[T](
    read: Callable[[], Awaitable[T]], wanted: Callable[[], bool]
) -> T | None:
    """What `read` returns, or None once it isn't `wanted` any more. If
    the library can't be read, as while an import has it locked, it's
    tried again."""
    told = False
    while wanted():
        try:
            found = await read()
        except sqlite3.Error as error:
            if not told:
                print(
                    f"roquette: the library can't be read: {error}",
                    file=sys.stderr,
                )
            told = True
            await asyncio.sleep(RETRY_SECONDS)
        else:
            return found if wanted() else None
    return None
