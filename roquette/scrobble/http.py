# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""HTTP for the scrobbling services, blocking, with the standard library.

`urllib` rather than aiohttp or httpx: a request every few minutes needs
no event loop of its own, and those cost 10 to 13 MiB
(docs/decisions/0019-scrobbling.md). Redirects aren't followed: the
request, with the user's token, would go where they point.
"""

import http.client
import json
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from email.message import Message
from typing import IO, Any, NamedTuple

from roquette import __version__
from roquette.scrobble.service import Unavailable

# Seconds without an answer.
TIMEOUT = 15.0
# No answer is that long.
MAX_ANSWER = 1 << 20
# How long to wait when a service says it's asked too often, but not for
# how long.
TOO_OFTEN = 60.0

USER_AGENT = f"Roquette/{__version__} (https://github.com/pprkut/roquette)"


class Response(NamedTuple):
    status: int
    # By their names in lower case.
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> dict[str, Any]:
        """The JSON object in the body; raises `Unavailable` if there's
        none: it's from something in between, such as a proxy."""
        try:
            value = json.loads(self.body)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise Unavailable(f"an answer that isn't the service's ({self.status})")
        return value


# Posts data with headers to a URL; raises `Unavailable` without an answer.
type Post = Callable[[str, bytes, Mapping[str, str]], Response]


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        return None


class Http:
    """`Post`, for one thread. The certificates are read by the first
    request."""

    def __init__(self, timeout: float = TIMEOUT) -> None:
        self._timeout = timeout
        self._opener: urllib.request.OpenerDirector | None = None

    def __call__(self, url: str, data: bytes, headers: Mapping[str, str]) -> Response:
        if self._opener is None:
            # Kept: urllib reads the certificates again for every request
            # otherwise.
            context = ssl.create_default_context()
            self._opener = urllib.request.build_opener(
                _NoRedirects, urllib.request.HTTPSHandler(context=context)
            )
        request = urllib.request.Request(
            url, data, {"User-Agent": USER_AGENT, **headers}, method="POST"
        )
        try:
            try:
                answer = self._opener.open(request, timeout=self._timeout)
            except urllib.error.HTTPError as error:
                # An answer too, of another status than 2xx.
                answer = error
            with answer:
                return Response(
                    answer.status or 0,
                    {name.lower(): value for name, value in answer.headers.items()},
                    answer.read(MAX_ANSWER),
                )
        except urllib.error.URLError as error:
            raise Unavailable(str(error.reason)) from error
        except (OSError, http.client.HTTPException) as error:
            raise Unavailable(str(error) or type(error).__name__) from error


def check_available(response: Response) -> None:
    """Raise `Unavailable` for an answer that says to try again later."""
    status = response.status
    if status == 429:
        after = TOO_OFTEN
        for name in ("retry-after", "x-ratelimit-reset-in"):
            text = response.headers.get(name, "")
            if text.isascii() and text.isdigit():
                after = min(float(text), 3600.0)
                break
        raise Unavailable("asked too often", max(1.0, after))
    if status >= 500 or status == 408:
        raise Unavailable(f"it doesn't work now ({status})")
