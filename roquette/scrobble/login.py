# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Letting Roquette scrobble to a Last.fm account, from the command line
(https://www.last.fm/api/desktopauth): the user allows it in the
browser, and Last.fm gives it a session key, which is good until the
user takes it back on last.fm."""

import asyncio
import sys
import webbrowser

from roquette.scrobble.http import Http
from roquette.scrobble.lastfm import (
    NOT_AUTHORISED,
    Account,
    ApiError,
    Client,
    Session,
)
from roquette.scrobble.service import Unavailable
from roquette.settings import ScrobblingSettings
from roquette.settings.secrets import SecretError, SecretService, SecretStore


def run(settings: ScrobblingSettings, *, remove: bool) -> int:
    key, secret = settings.lastfm_api_key, settings.lastfm_api_secret
    if key is None or secret is None:
        return _failed(
            "lastfm.api_key and lastfm.api_secret aren't in the beets config; an API"
            " account at https://www.last.fm/api/account/create has them"
        )
    client = Client(Account(key, secret), Http())
    secrets = SecretService()
    if remove:
        return logout(client, secrets)
    status = login(client, secrets)
    if status == 0 and not settings.lastfm:
        print("Set roquette.scrobbling.lastfm in the beets config to scrobble.")
    return status


def login(client: Client, secrets: SecretStore) -> int:
    try:
        token = client.token()
        url = client.auth_url(token)
        print(
            f"Allow Roquette to use your Last.fm account in the browser:\n\n  {url}\n"
        )
        webbrowser.open(url)
        session = _wait(client, token)
    except (EOFError, KeyboardInterrupt):
        return _failed("not connected to Last.fm")
    except Unavailable as error:
        return _failed(f"Last.fm: {error}")
    try:
        asyncio.run(
            secrets.set(
                client.account.attributes, "Roquette: Last.fm session", session.key
            )
        )
    except SecretError as error:
        return _failed(f"the session key can't be kept: {error}")
    print(f"Connected to Last.fm as {session.user}.")
    return 0


def _wait(client: Client, token: str) -> Session:
    while True:
        input("Then press Enter here. ")
        try:
            return client.session(token)
        except ApiError as error:
            if error.code != NOT_AUTHORISED:
                raise
            print("Last.fm says it isn't allowed yet.")


def logout(client: Client, secrets: SecretStore) -> int:
    try:
        found = asyncio.run(secrets.delete(client.account.attributes))
    except SecretError as error:
        return _failed(f"the session key can't be removed: {error}")
    if not found:
        print("Roquette isn't connected to Last.fm.")
        return 0
    print(
        "Removed the session key. Last.fm lists Roquette until you remove it at"
        " https://www.last.fm/settings/applications"
    )
    return 0


def _failed(message: str) -> int:
    print(f"roquette: {message}", file=sys.stderr)
    return 1
