# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the scrobbler needs of a service, and what can go wrong."""

import dataclasses
from collections.abc import Sequence
from typing import Any, NamedTuple, Protocol

from roquette.library.listens import ListenedTrack


@dataclasses.dataclass(frozen=True, slots=True, eq=False)
class Listen:
    """A track that was listened to. Compared by identity."""

    track: ListenedTrack
    # When it was started, in seconds since the epoch.
    at: int


class Answer(NamedTuple):
    """What a service did with the listens it was sent; it has taken
    those not named, by their number."""

    # Ignored for good, and why.
    ignored: dict[int, str] = {}  # noqa: RUF012
    # Not taken now (a daily limit): to be sent again.
    later: frozenset[int] = frozenset()


class ScrobbleError(Exception):
    """A request the service didn't take; the message is for the user."""


class Unavailable(ScrobbleError):
    """The service can't be reached, or doesn't work now: the same request
    may work later, not before `after` seconds if it says so."""

    def __init__(self, message: str, after: float | None = None) -> None:
        super().__init__(message)
        self.after = after


class Refused(ScrobbleError):
    """The user's account or Roquette's isn't accepted: nothing works until
    the settings change."""


class Rejected(ScrobbleError):
    """Something in this request isn't valid: it never works."""


class ScrobbleService(Protocol):
    """The methods raise the errors above. All but `connect` block, and
    run on the scrobbling thread."""

    @property
    def name(self) -> str: ...

    # How many listens are sent at once.
    @property
    def batch(self) -> int: ...

    async def connect(self) -> None:
        """Get what the service knows the user by, on the event loop,
        before the first request."""
        ...

    def wants(self, listen: Listen) -> bool:
        """Whether the service takes such a listen at all."""
        ...

    def now_playing(self, track: ListenedTrack) -> None: ...

    def submit(self, listens: Sequence[Listen]) -> Answer: ...


def fields(track: ListenedTrack) -> dict[str, Any]:
    """The track's fields that aren't empty."""
    return {name: value for name, value in track._asdict().items() if value}
