# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""glibc's allocator, set up for a process that is mostly idle.

glibc gives threads arenas of their own, and keeps what a thread freed
in its arena: `malloc_trim` gives back little of a thread's arena, as
it can only shrink it from its end. Decoding the dev library's covers
on the cover worker left 56 MiB behind that way, after `malloc_trim`;
on the main thread, or with one arena for all threads, 6 MiB. roquette's
threads allocate little at a time, so they share the main arena.
"""

import ctypes

# mallopt's parameter for the most arenas glibc makes.
_M_ARENA_MAX = -8


def one_arena() -> bool:
    """Make every thread allocate from the main arena; before the first
    thread starts. False where it can't (not glibc)."""
    try:
        mallopt = ctypes.CDLL(None).mallopt
    except (OSError, AttributeError):
        return False
    return bool(mallopt(_M_ARENA_MAX, 1))
