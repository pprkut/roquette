# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The scrobbler for the services the settings turn on."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from roquette.library.listens import ListenedTrack
from roquette.saving import StateThread
from roquette.scrobble.http import Http
from roquette.scrobble.outbox import Outbox
from roquette.scrobble.scrobbler import Scrobbler, Submitter
from roquette.scrobble.service import ScrobbleService
from roquette.settings import ScrobblingSettings
from roquette.threads import DaemonThread, Inbox


def services(settings: ScrobblingSettings) -> list[tuple[ScrobbleService, str]]:
    """The services turned on, each with the name of its outbox."""
    found: list[tuple[ScrobbleService, str]] = []
    # They run on one thread.
    http = Http()
    if settings.listenbrainz and settings.listenbrainz_token:
        from roquette.scrobble.listenbrainz import ListenBrainz

        found.append(
            (ListenBrainz(settings.listenbrainz_token, http), "listens-listenbrainz")
        )
    if settings.lastfm and settings.lastfm_api_key and settings.lastfm_api_secret:
        from roquette.scrobble.lastfm import Account, Client, LastFm
        from roquette.settings.secrets import SecretService

        account = Account(settings.lastfm_api_key, settings.lastfm_api_secret)
        found.append((LastFm(Client(account, http), SecretService()), "listens-lastfm"))
    return found


def scrobbler(
    settings: ScrobblingSettings,
    read: Callable[[int], Awaitable[ListenedTrack | None]],
    inbox: Inbox,
    directory: Path,
    state_thread: StateThread,
    on_problem: Callable[[], None],
) -> Scrobbler:
    """`read` gets a track from the library; the outboxes are in
    `directory`, and written on `state_thread`."""

    thread = DaemonThread("roquette scrobbling")
    call_later = asyncio.get_running_loop().call_later

    async def run[T](function: Callable[[], T], /) -> T:
        return await inbox.run(thread, function)

    submitters = [
        Submitter(
            service,
            Outbox(directory / f"{name}.jsonl", inbox, state_thread),
            run,
            call_later,
            on_problem,
        )
        for service, name in services(settings)
    ]
    return Scrobbler(read, submitters, thread.shutdown)
