# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The clients of ListenBrainz and Last.fm, on answers as the services
give them, and the HTTP under them, on a server of the tests' own.
Nothing here reaches the network."""

import asyncio
import dataclasses
import hashlib
import json
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import parse_qsl

import pytest

from roquette import __version__
from roquette.__main__ import main
from roquette.library.listens import ListenedTrack
from roquette.scrobble import lastfm, login, setup
from roquette.scrobble.http import Http, Response
from roquette.scrobble.lastfm import Account, ApiError, Client, LastFm
from roquette.scrobble.listenbrainz import ListenBrainz
from roquette.scrobble.service import (
    Answer,
    Listen,
    Refused,
    Rejected,
    ScrobbleError,
    Unavailable,
)
from roquette.settings import ScrobblingSettings
from roquette.settings.secrets import SecretError

TRACK = ListenedTrack(
    title="Hey You",
    artist="Pink Floyd",
    album="The Wall",
    albumartist="Pink Floyd",
    track=1,
    length=280.4,
    isrc="GBN9Y1100095",
    recording="11111111-1111-1111-1111-111111111111",
    release_track="22222222-2222-2222-2222-222222222222",
    release="33333333-3333-3333-3333-333333333333",
    release_group="44444444-4444-4444-4444-444444444444",
    work="55555555-5555-5555-5555-555555555555",
    artists=("83d91898-7763-47d7-b03b-b92132375c47",),
)
BARE = ListenedTrack("Xtal", "Aphex Twin")


@dataclasses.dataclass
class FakeSite:
    """`Post`: answers each request with the next of `answers`."""

    answers: list[tuple[int, Any]]
    headers: dict[str, str] = dataclasses.field(default_factory=dict)
    requests: list[tuple[str, bytes, Mapping[str, str]]] = dataclasses.field(
        default_factory=list
    )

    def __call__(self, url: str, data: bytes, headers: Mapping[str, str]) -> Response:
        self.requests.append((url, data, headers))
        status, answer = self.answers.pop(0)
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        return Response(status, self.headers, body)

    @property
    def forms(self) -> list[dict[str, str]]:
        return [dict(parse_qsl(data.decode())) for _, data, _ in self.requests]


# ListenBrainz


def test_listenbrainz_listen() -> None:
    site = FakeSite([(200, {"status": "ok"})] * 3)
    service = ListenBrainz("the-token", site)
    assert service.submit([Listen(TRACK, 1000)]) == Answer()
    url, data, headers = site.requests[0]
    assert url == "https://api.listenbrainz.org/1/submit-listens"
    assert headers["Authorization"] == "Token the-token"
    assert json.loads(data) == {
        "listen_type": "single",
        "payload": [
            {
                "listened_at": 1000,
                "track_metadata": {
                    "artist_name": "Pink Floyd",
                    "track_name": "Hey You",
                    "release_name": "The Wall",
                    "additional_info": {
                        "media_player": "Roquette",
                        "media_player_version": __version__,
                        "submission_client": "Roquette",
                        "submission_client_version": __version__,
                        "artist_mbids": list(TRACK.artists),
                        "recording_mbid": TRACK.recording,
                        "track_mbid": TRACK.release_track,
                        "release_mbid": TRACK.release,
                        "release_group_mbid": TRACK.release_group,
                        "work_mbids": [TRACK.work],
                        "isrc": "GBN9Y1100095",
                        "tracknumber": 1,
                        "duration_ms": 280400,
                    },
                },
            }
        ],
    }
    # Several at once.
    service.submit([Listen(TRACK, 1000), Listen(BARE, 2000)])
    sent = json.loads(site.requests[1][1])
    assert sent["listen_type"] == "import"
    assert [listen["listened_at"] for listen in sent["payload"]] == [1000, 2000]
    # What isn't known isn't there.
    bare = sent["payload"][1]["track_metadata"]
    assert "release_name" not in bare
    assert all(name.startswith(("media", "sub")) for name in bare["additional_info"])
    # Short ones too, and it needs no connecting.
    assert service.wants(Listen(TRACK._replace(length=5.0), 1000))
    asyncio.run(service.connect())
    # What plays has no time.
    service.now_playing(TRACK)
    sent = json.loads(site.requests[2][1])
    assert sent["listen_type"] == "playing_now"
    assert [list(listen) for listen in sent["payload"]] == [["track_metadata"]]


def test_beets_finds_the_tracks_listened_to() -> None:
    """beets' listenbrainz plugin (`beet lbimport`) counts the listens
    Roquette sent for the same recordings."""
    from beetsplug.listenbrainz import ListenBrainzPlugin

    site = FakeSite([(200, {"status": "ok"})])
    ListenBrainz("the-token", site).submit([Listen(TRACK, 1000)])
    listens = json.loads(site.requests[0][1])["payload"]
    plugin: Any = object.__new__(ListenBrainzPlugin)
    assert plugin.get_tracks_from_listens(listens) == [
        {
            "album": "The Wall",
            "name": "Hey You",
            "artist": "Pink Floyd",
            "mbid": TRACK.recording,
            "playcount": 1,
        }
    ]


@pytest.mark.parametrize(
    ("status", "answer", "error"),
    [
        (401, {"code": 401, "error": "Invalid authorization token."}, Refused),
        (400, {"code": 400, "error": "Invalid JSON document submitted."}, Rejected),
        (413, {"code": 413, "error": "Payload too large."}, Rejected),
        (429, {"code": 429, "error": "Too many"}, Unavailable),
        (503, b"<html>", Unavailable),
        # Not ListenBrainz: a hotel's login page, a redirect.
        (200, b"<html>", Unavailable),
        (400, b"<html>", Unavailable),
        (302, b"", Unavailable),
        (404, {}, Unavailable),
    ],
)
def test_listenbrainz_errors(
    status: int, answer: Any, error: type[ScrobbleError]
) -> None:
    service = ListenBrainz("the-token", FakeSite([(status, answer)]))
    with pytest.raises(error) as raised:
        service.submit([Listen(TRACK, 1000)])
    assert "the-token" not in str(raised.value)


@pytest.mark.parametrize(
    ("headers", "after"),
    [
        ({"x-ratelimit-reset-in": "7"}, 7),
        ({"retry-after": "120"}, 120),
        ({"retry-after": "0"}, 1),
        ({"retry-after": "9999999"}, 3600),
        ({"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}, 60),
        ({}, 60),
    ],
)
def test_asked_too_often(headers: dict[str, str], after: float) -> None:
    service = ListenBrainz("the-token", FakeSite([(429, {})], headers))
    with pytest.raises(Unavailable) as raised:
        service.now_playing(TRACK)
    assert raised.value.after == after


# Last.fm


class FakeSecrets:
    def __init__(self, secret: str | None = "the-session") -> None:
        self.secret = secret
        self.error: SecretError | None = None
        self.attributes: Mapping[str, str] | None = None

    async def get(self, attributes: Mapping[str, str]) -> str | None:
        self.attributes = attributes
        if self.error is not None:
            raise self.error
        return self.secret

    async def set(self, attributes: Mapping[str, str], label: str, secret: str) -> None:
        if self.error is not None:
            raise self.error
        self.attributes, self.secret = attributes, secret

    async def delete(self, attributes: Mapping[str, str]) -> bool:
        if self.error is not None:
            raise self.error
        found, self.secret = self.secret is not None, None
        return found


ACCOUNT = Account("the-key", "the-secret")


def connected(site: FakeSite) -> LastFm:
    service = LastFm(Client(ACCOUNT, site), FakeSecrets())
    asyncio.run(service.connect())
    return service


def scrobbled(*codes: int) -> dict[str, Any]:
    """The answer to listens of which the ones with a code are ignored."""
    each = [{"ignoredMessage": {"code": str(code), "#text": ""}} for code in codes]
    return {"scrobbles": {"scrobble": each if len(each) > 1 else each[0], "@attr": {}}}


def test_signature() -> None:
    """The parameters by their names, as they are, with the secret."""
    text = "api_keyxxxartist[0]Aartist[10]Bartist[1]Cmethodauth.getSessionsecret"
    assert (
        lastfm.signature(
            {
                "method": "auth.getSession",
                "artist[1]": "C",
                "artist[10]": "B",
                "artist[0]": "A",
                "api_key": "xxx",
            },
            "secret",
        )
        == hashlib.md5(text.encode()).hexdigest()
    )


def test_lastfm_listens() -> None:
    site = FakeSite([(200, scrobbled(0)), (200, scrobbled(0, 1, 5))])
    service = connected(site)
    assert service.submit([Listen(TRACK, 1000)]) == Answer()
    url, _, _ = site.requests[0]
    assert url == "https://ws.audioscrobbler.com/2.0/"
    form = site.forms[0]
    # Signed without the format.
    signed = {k: v for k, v in form.items() if k not in ("api_sig", "format")}
    assert form["api_sig"] == lastfm.signature(signed, "the-secret")
    assert form["format"] == "json"
    assert signed == {
        "method": "track.scrobble",
        "api_key": "the-key",
        "sk": "the-session",
        "timestamp[0]": "1000",
        "artist[0]": "Pink Floyd",
        "track[0]": "Hey You",
        "album[0]": "The Wall",
        "trackNumber[0]": "1",
        "duration[0]": "280",
        "mbid[0]": TRACK.recording,
    }
    compilation = BARE._replace(albumartist="Various Artists")
    answer = service.submit([Listen(t, 1) for t in (TRACK, compilation, BARE)])
    assert answer == Answer({1: "it ignores the artist"}, frozenset({2}))
    assert site.forms[1]["albumArtist[1]"] == "Various Artists"


def test_lastfm_now_playing() -> None:
    site = FakeSite([(200, {"nowplaying": {}})])
    connected(site).now_playing(BARE)
    form = site.forms[0]
    assert form["method"] == "track.updateNowPlaying"
    assert (form["artist"], form["track"]) == ("Aphex Twin", "Xtal")
    assert "timestamp" not in form and "duration" not in form


def test_lastfm_takes_no_short_tracks() -> None:
    service = connected(FakeSite([]))
    lengths = {30.0: False, 30.5: True, 0.0: True}
    assert {
        length: service.wants(Listen(BARE._replace(length=length), 1))
        for length in lengths
    } == lengths


@pytest.mark.parametrize(
    ("status", "answer", "error"),
    [
        (403, {"error": 9, "message": "Invalid session key"}, Refused),
        (403, {"error": 10, "message": "Invalid API key"}, Refused),
        (403, {"error": 13, "message": "Invalid method signature"}, Refused),
        (400, {"error": 6, "message": "Invalid parameters"}, Rejected),
        (500, {"error": 8, "message": "Operation failed"}, Unavailable),
        (200, {"error": 11, "message": "Service Offline"}, Unavailable),
        (500, b"<html>", Unavailable),
        (200, b"<html>", Unavailable),
        (200, {}, Unavailable),
        (200, {"scrobbles": []}, Unavailable),
        (404, {}, Unavailable),
        (403, {"error": "what"}, Unavailable),
    ],
)
def test_lastfm_errors(status: int, answer: Any, error: type[ScrobbleError]) -> None:
    service = connected(FakeSite([(status, answer)]))
    with pytest.raises(error) as raised:
        service.submit([Listen(TRACK, 1000)])
    assert "the-se" not in str(raised.value)


def test_lastfm_took_them_but_doesnt_say_which() -> None:
    """They were taken: sending them again would be wrong."""
    service = connected(FakeSite([(200, scrobbled(1))]))
    assert service.submit([Listen(TRACK, 1), Listen(BARE, 2)]) == Answer()


def test_lastfm_asked_too_often() -> None:
    service = connected(FakeSite([(400, {"error": 29, "message": "Rate limit"})]))
    with pytest.raises(Unavailable) as raised:
        service.submit([Listen(TRACK, 1000)])
    assert raised.value.after == 60


def test_lastfm_without_a_session_key() -> None:
    secrets = FakeSecrets(None)
    service = LastFm(Client(ACCOUNT, FakeSite([])), secrets)
    with pytest.raises(Refused, match="--lastfm-login"):
        asyncio.run(service.connect())
    assert secrets.attributes == ACCOUNT.attributes
    # The wallet may be unlocked later.
    secrets.error = SecretError("locked")
    with pytest.raises(Unavailable, match="locked"):
        asyncio.run(service.connect())


# `roquette --lastfm-login`


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []

    def open_url(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr("webbrowser.open", open_url)
    return opened


def test_login(browser: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    pressed: list[str] = []

    def press_enter(prompt: str) -> str:
        pressed.append(prompt)
        return ""

    monkeypatch.setattr("builtins.input", press_enter)
    site = FakeSite(
        [
            (200, {"token": "the-token"}),
            (403, {"error": 14, "message": "Unauthorized Token"}),
            (200, {"session": {"name": "someone", "key": "new", "subscriber": 0}}),
        ]
    )
    secrets = FakeSecrets(None)
    assert login.login(Client(ACCOUNT, site), secrets) == 0
    assert browser == ["https://www.last.fm/api/auth/?api_key=the-key&token=the-token"]
    # Allowed only the second time.
    assert len(pressed) == 2
    assert (secrets.secret, secrets.attributes) == ("new", ACCOUNT.attributes)
    assert login.logout(Client(ACCOUNT, site), secrets) == 0
    assert secrets.secret is None


def test_login_given_up(
    browser: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def no_input(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", no_input)
    secrets = FakeSecrets(None)
    client = Client(ACCOUNT, FakeSite([(200, {"token": "t"})]))
    assert login.login(client, secrets) == 1
    assert "not connected" in capsys.readouterr().err
    # Its token has expired.
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    expired = {"error": 15, "message": "This token has expired"}
    client = Client(ACCOUNT, FakeSite([(200, {"token": "t"}), (403, expired)]))
    assert login.login(client, secrets) == 1
    assert "has expired" in capsys.readouterr().err
    assert secrets.secret is None


def test_login_without_a_token_or_a_session() -> None:
    client = Client(ACCOUNT, FakeSite([(200, {}), (200, {"session": {}})]))
    with pytest.raises(Unavailable, match="no token"):
        client.token()
    with pytest.raises(Unavailable, match="no session"):
        client.session("t")


class CommandLine:
    """`roquette` with `site` for Last.fm and `secrets` for the wallet."""

    def __init__(self, config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.config = config
        self.secrets = FakeSecrets(None)
        self.site = FakeSite([])
        monkeypatch.setattr(login, "Http", lambda: self.site)
        monkeypatch.setattr(login, "SecretService", lambda: self.secrets)
        monkeypatch.setattr("builtins.input", lambda prompt: "")

    def configure(self, text: str) -> None:
        with self.config.open("a", encoding="utf-8") as config:
            config.write(text)

    def login(self) -> int:
        session = {"session": {"name": "someone", "key": "new"}}
        self.site.answers = [(200, {"token": "t"}), (200, session)]
        return main(["--lastfm-login"])


@pytest.fixture
def command_line(
    beets_dir: Path, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> CommandLine:
    return CommandLine(beets_dir / "config.yaml", monkeypatch)


def test_login_from_the_command_line(
    command_line: CommandLine, capsys: pytest.CaptureFixture[str]
) -> None:
    # No library is needed, only the config.
    assert command_line.login() == 1
    assert "lastfm.api_key and lastfm.api_secret aren't" in capsys.readouterr().err
    command_line.configure("lastfm: {api_key: the-key, api_secret: the-secret}\n")
    assert command_line.login() == 0
    out = capsys.readouterr().out
    assert "Connected to Last.fm as someone." in out
    # Connected, but it's still off.
    assert "Set roquette.scrobbling.lastfm" in out
    assert command_line.secrets.secret == "new"
    assert command_line.secrets.attributes == ACCOUNT.attributes
    command_line.configure("roquette: {scrobbling: {lastfm: yes}}\n")
    assert command_line.login() == 0
    assert "Set roquette" not in capsys.readouterr().out

    assert main(["--lastfm-logout"]) == 0
    assert command_line.secrets.secret is None
    assert "Removed" in capsys.readouterr().out
    assert main(["--lastfm-logout"]) == 0
    assert "isn't connected" in capsys.readouterr().out


def test_login_without_a_wallet(
    command_line: CommandLine, capsys: pytest.CaptureFixture[str]
) -> None:
    command_line.configure("lastfm: {api_key: the-key, api_secret: the-secret}\n")
    command_line.secrets.error = SecretError("no wallet")
    assert command_line.login() == 1
    printed = capsys.readouterr()
    assert "can't be kept: no wallet" in printed.err
    assert "Connected" not in printed.out
    assert main(["--lastfm-logout"]) == 1
    assert "can't be removed: no wallet" in capsys.readouterr().err


def test_login_with_a_wrong_setting(
    command_line: CommandLine, capsys: pytest.CaptureFixture[str]
) -> None:
    command_line.configure("roquette: {scrobbling: {lastfm: yes}}\n")
    assert command_line.login() == 1
    assert "needs lastfm.api_key" in capsys.readouterr().err
    assert command_line.site.requests == []


# The services the settings turn on


def test_services() -> None:
    def names(settings: ScrobblingSettings) -> list[tuple[str, str]]:
        return [(service.name, file) for service, file in setup.services(settings)]

    known = {
        "listenbrainz_token": "t",
        "lastfm_api_key": "k",
        "lastfm_api_secret": "s",
    }
    listenbrainz = ("ListenBrainz", "listens-listenbrainz")
    last_fm = ("Last.fm", "listens-lastfm")
    assert names(ScrobblingSettings(False, False, **known)) == []
    assert names(ScrobblingSettings(True, False, **known)) == [listenbrainz]
    assert names(ScrobblingSettings(False, True, **known)) == [last_fm]
    assert names(ScrobblingSettings(True, True, **known)) == [listenbrainz, last_fm]


def test_an_api_error_has_its_number() -> None:
    client = Client(ACCOUNT, FakeSite([(403, {"error": "14"})]))
    with pytest.raises(ApiError) as raised:
        client.session("t")
    assert raised.value.code == lastfm.NOT_AUTHORISED


# HTTP


class Handler(BaseHTTPRequestHandler):
    seen: list[tuple[str, dict[str, str], bytes]]

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        headers = {k.lower(): v for k, v in self.headers.items()}
        self.seen.append((self.path, headers, self.rfile.read(length)))
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
        elif self.path == "/refused":
            self.send_response(401)
        elif self.path == "/nothing":
            return
        else:
            self.send_response(200)
        self.send_header("X-Thing", "1")
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    do_GET = do_POST

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    Handler.seen = []
    http = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}"
    http.shutdown()
    http.server_close()


def test_post(server: str) -> None:
    post = Http()
    response = post(f"{server}/ok", b"data", {"Authorization": "Token x"})
    assert (response.status, response.json()) == (200, {"status": "ok"})
    assert response.headers["x-thing"] == "1"
    path, headers, data = Handler.seen[0]
    assert (path, data, headers["authorization"]) == ("/ok", b"data", "Token x")
    assert headers["user-agent"].startswith(f"Roquette/{__version__} (")
    # An answer, not an exception.
    assert post(f"{server}/refused", b"", {}).status == 401


def test_redirects_arent_followed(server: str) -> None:
    """The token would go along."""
    assert Http()(f"{server}/moved", b"", {"Authorization": "Token x"}).status == 302
    assert [path for path, _, _ in Handler.seen] == ["/moved"]


def test_no_answer(server: str) -> None:
    post = Http(timeout=0.5)
    with pytest.raises(Unavailable):
        post(f"{server}/nothing", b"", {})


def test_no_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with pytest.raises(Unavailable, match="refused"):
        Http(timeout=0.5)("http://127.0.0.1:1", b"", {})
