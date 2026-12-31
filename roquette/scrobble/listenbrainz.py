# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""ListenBrainz (https://listenbrainz.readthedocs.io/): the user's token
is `listenbrainz.token` of the beets config, as beets' `listenbrainz`
plugin has it."""

import json
from collections.abc import Sequence
from typing import Any

from roquette import __version__
from roquette.library.listens import ListenedTrack
from roquette.scrobble.http import Post, check_available
from roquette.scrobble.service import (
    Answer,
    Listen,
    Refused,
    Rejected,
    Unavailable,
)

URL = "https://api.listenbrainz.org/1/submit-listens"


class ListenBrainz:
    name = "ListenBrainz"
    # Up to 1000 are allowed.
    batch = 100

    def __init__(self, token: str, post: Post, url: str = URL) -> None:
        self._token = token
        self._post = post
        self._url = url

    async def connect(self) -> None:
        pass

    def wants(self, listen: Listen) -> bool:
        return True

    def now_playing(self, track: ListenedTrack) -> None:
        self._send("playing_now", [{"track_metadata": metadata(track)}])

    def submit(self, listens: Sequence[Listen]) -> Answer:
        payload = [
            {"listened_at": listen.at, "track_metadata": metadata(listen.track)}
            for listen in listens
        ]
        # A `single` has exactly one.
        self._send("single" if len(payload) == 1 else "import", payload)
        return Answer()

    def _send(self, kind: str, payload: list[dict[str, Any]]) -> None:
        response = self._post(
            self._url,
            json.dumps({"listen_type": kind, "payload": payload}).encode(),
            {
                "Authorization": f"Token {self._token}",
                "Content-Type": "application/json",
            },
        )
        check_available(response)
        if response.status in (401, 403):
            raise Refused("doesn't accept listenbrainz.token of the beets config")
        answer = response.json()
        if response.status in (400, 413):
            raise Rejected(str(answer.get("error", response.status)))
        if response.status != 200 or answer.get("status") != "ok":
            raise Unavailable(f"an unexpected answer ({response.status})")


def metadata(track: ListenedTrack) -> dict[str, Any]:
    """`track_metadata` of a track; what isn't known is left out."""
    info: dict[str, Any] = {
        "media_player": "Roquette",
        "media_player_version": __version__,
        "submission_client": "Roquette",
        "submission_client_version": __version__,
        "artist_mbids": list(track.artists),
        "recording_mbid": track.recording,
        "track_mbid": track.release_track,
        "release_mbid": track.release,
        "release_group_mbid": track.release_group,
        "work_mbids": [track.work] if track.work else [],
        "isrc": track.isrc,
        "tracknumber": track.track,
        "duration_ms": round(track.length * 1000),
    }
    known: dict[str, Any] = {
        "artist_name": track.artist,
        "track_name": track.title,
        "release_name": track.album,
        "additional_info": {name: value for name, value in info.items() if value},
    }
    return {name: value for name, value in known.items() if value}
