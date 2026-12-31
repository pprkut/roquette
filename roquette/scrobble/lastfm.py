# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Last.fm (https://www.last.fm/api/scrobbling): requests signed with an
API account's key and secret (`lastfm.api_key`, where beets' plugins have
it, and `lastfm.api_secret`), and with the session key the user gave
Roquette in the browser (`roquette --lastfm-login`), which is in the
Secret Service."""

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple
from urllib.parse import urlencode

from roquette.library.listens import ListenedTrack
from roquette.scrobble.http import TOO_OFTEN, Post, check_available
from roquette.scrobble.service import (
    Answer,
    Listen,
    Refused,
    Rejected,
    Unavailable,
)
from roquette.settings.secrets import SecretError, SecretStore

URL = "https://ws.audioscrobbler.com/2.0/"
AUTH_URL = "https://www.last.fm/api/auth/"

# Last.fm takes no shorter tracks, in seconds.
SHORTEST = 30.0

# Its error codes.
INVALID_PARAMETERS = 6
NOT_AUTHORISED = 14
_USER_REFUSED = {4, 9, 17}
_ACCOUNT_REFUSED = {10, 13, 26}
_TOO_OFTEN = 29

# Why it ignored a listen.
_IGNORED = {
    1: "it ignores the artist",
    2: "it ignores the track",
    3: "it's too long ago",
    4: "its time is in the future",
}
_DAILY_LIMIT = 5


class Account(NamedTuple):
    """An application's at Last.fm, not the user's."""

    key: str
    secret: str

    @property
    def attributes(self) -> dict[str, str]:
        """What the session key is found by in the Secret Service. It's of
        the API account it was made with."""
        return {
            "application": "roquette",
            "service": "last.fm",
            "api-key": self.key,
        }


class Session(NamedTuple):
    user: str
    key: str


class ApiError(Unavailable):
    """An error Last.fm names by a number; the ones that aren't worth
    another try are told apart by `_checked`."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{message or 'an error'} ({code})")
        self.code = code


def signature(parameters: Mapping[str, str], secret: str) -> str:
    text = "".join(f"{name}{parameters[name]}" for name in sorted(parameters))
    signed = (text + secret).encode(errors="replace")
    return hashlib.md5(signed, usedforsecurity=False).hexdigest()


class Client:
    """The API's calls that Roquette needs."""

    def __init__(self, account: Account, post: Post, url: str = URL) -> None:
        self.account = account
        self._post = post
        self._url = url

    def call(self, method: str, parameters: Mapping[str, str]) -> dict[str, Any]:
        """A signed call; raises `Unavailable`, `ApiError` among them."""
        signed = {**parameters, "method": method, "api_key": self.account.key}
        signed["api_sig"] = signature(signed, self.account.secret)
        # Not part of the signature.
        signed["format"] = "json"
        response = self._post(
            self._url,
            urlencode(signed, errors="replace").encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        # An error has its number in the body, whatever the status is.
        try:
            answer = response.json()
        except Unavailable:
            check_available(response)
            raise
        if "error" in answer:
            raise ApiError(_number(answer["error"]), str(answer.get("message", "")))
        check_available(response)
        if response.status != 200:
            raise Unavailable(f"an unexpected answer ({response.status})")
        return answer

    def token(self) -> str:
        """A token for the user to allow in the browser (`auth_url`)."""
        token = self.call("auth.getToken", {}).get("token")
        if not isinstance(token, str) or not token:
            raise Unavailable("it sent no token")
        return token

    def auth_url(self, token: str) -> str:
        return AUTH_URL + "?" + urlencode({"api_key": self.account.key, "token": token})

    def session(self, token: str) -> Session:
        """The session for a token the user allowed; an `ApiError` with
        `NOT_AUTHORISED` until then."""
        session = self.call("auth.getSession", {"token": token}).get("session")
        if not isinstance(session, dict) or not session.get("key"):
            raise Unavailable("it sent no session")
        return Session(str(session.get("name", "")), str(session["key"]))


class LastFm:
    name = "Last.fm"
    # As many as are allowed.
    batch = 50

    def __init__(self, client: Client, secrets: SecretStore) -> None:
        self._client = client
        self._secrets = secrets
        self._session_key = ""

    async def connect(self) -> None:
        try:
            key = await self._secrets.get(self._client.account.attributes)
        except SecretError as error:
            raise Unavailable(f"the session key can't be read: {error}") from error
        if not key:
            raise Refused("needs `roquette --lastfm-login`")
        self._session_key = key

    def wants(self, listen: Listen) -> bool:
        # Without a length, it's up to Last.fm.
        return not 0 < listen.track.length <= SHORTEST

    def now_playing(self, track: ListenedTrack) -> None:
        self._checked("track.updateNowPlaying", _parameters(track))

    def submit(self, listens: Sequence[Listen]) -> Answer:
        parameters: dict[str, str] = {}
        for n, listen in enumerate(listens):
            parameters[f"timestamp[{n}]"] = str(listen.at)
            for name, value in _parameters(listen.track).items():
                parameters[f"{name}[{n}]"] = value
        return _answer(self._checked("track.scrobble", parameters), len(listens))

    def _checked(self, method: str, parameters: dict[str, str]) -> dict[str, Any]:
        try:
            return self._client.call(method, {**parameters, "sk": self._session_key})
        except ApiError as error:
            if error.code in _USER_REFUSED:
                raise Refused("needs `roquette --lastfm-login` again") from error
            if error.code in _ACCOUNT_REFUSED:
                raise Refused(
                    "doesn't accept lastfm.api_key and lastfm.api_secret of"
                    " the beets config"
                ) from error
            if error.code == INVALID_PARAMETERS:
                raise Rejected(str(error)) from error
            if error.code == _TOO_OFTEN:
                raise Unavailable("asked too often", TOO_OFTEN) from error
            raise


def _parameters(track: ListenedTrack) -> dict[str, str]:
    values = {
        "artist": track.artist,
        "track": track.title,
        "album": track.album,
        # Only where it's another one.
        "albumArtist": track.albumartist if track.albumartist != track.artist else "",
        "trackNumber": str(track.track or ""),
        "duration": str(round(track.length) or ""),
        "mbid": track.recording,
    }
    return {name: value for name, value in values.items() if value}


def _answer(answer: Mapping[str, Any], sent: int) -> Answer:
    """What became of each of the listens sent, in their order."""
    scrobbles = answer.get("scrobbles")
    if not isinstance(scrobbles, dict):
        raise Unavailable("an unexpected answer")
    each = scrobbles.get("scrobble")
    if isinstance(each, dict):
        # One isn't in a list.
        each = [each]
    if not isinstance(each, list) or len(each) != sent:
        # They were taken; what became of which can't be told.
        return Answer()
    ignored: dict[int, str] = {}
    later: set[int] = set()
    for n, scrobble in enumerate(each):
        message = scrobble.get("ignoredMessage") if isinstance(scrobble, dict) else None
        code = _number(message.get("code")) if isinstance(message, dict) else 0
        if code == _DAILY_LIMIT:
            later.add(n)
        elif code:
            ignored[n] = _IGNORED.get(code, f"it ignores it ({code})")
    return Answer(ignored, frozenset(later))


def _number(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
