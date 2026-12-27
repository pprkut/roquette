# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""MPRIS: the player's properties, and the player on a session bus of
its own (a `dbus-daemon` for the tests; skipped without one)."""

import asyncio
import dataclasses
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from roquette.mpris.model import (
    NO_TRACK,
    OBJECT_PATH,
    PlayerState,
    Track,
    instance_name,
    position_target,
    seek_target,
)

TRACK = Track(
    id=7,
    title="Hey You",
    artist="Pink Floyd",
    album="The Wall",
    albumartist="Pink Floyd",
    disc=2,
    track=1,
    length=280.5,
    path=Path("/music/The Wall/2-01 Hey You.flac"),
    cover=Path("/music/The Wall/cover.jpg"),
)


def test_metadata() -> None:
    assert TRACK.metadata() == {
        "mpris:trackid": ("o", "/io/github/pprkut/roquette/track/7"),
        "xesam:url": ("s", "file:///music/The%20Wall/2-01%20Hey%20You.flac"),
        "mpris:length": ("x", 280_500_000),
        "mpris:artUrl": ("s", "file:///music/The%20Wall/cover.jpg"),
        "xesam:title": ("s", "Hey You"),
        "xesam:album": ("s", "The Wall"),
        "xesam:artist": ("as", ["Pink Floyd"]),
        "xesam:albumArtist": ("as", ["Pink Floyd"]),
        "xesam:discNumber": ("i", 2),
        "xesam:trackNumber": ("i", 1),
    }
    rated = dataclasses.replace(TRACK, rating=7).metadata()
    assert rated["xesam:userRating"] == ("d", 0.7)
    # A singleton without a cover: what beets doesn't have is left out.
    bare = Track(7, "Single", "Artist", "", "", 0, 0, 0.0, Path("/m/s.flac"))
    assert set(bare.metadata()) == {
        "mpris:trackid",
        "xesam:url",
        "xesam:title",
        "xesam:artist",
    }


def test_properties_and_changes() -> None:
    stopped = PlayerState()
    properties = stopped.properties()
    assert properties["PlaybackStatus"] == ("s", "Stopped")
    assert properties["Metadata"] == ("a{sv}", {"mpris:trackid": ("o", NO_TRACK)})
    assert properties["LoopStatus"] == ("s", "None")
    assert not properties["CanPlay"][1] and not properties["CanSeek"][1]
    assert stopped.changes(stopped) == {}

    playing = PlayerState(
        status="Playing",
        repeat="playlist",
        shuffle="releases",
        volume=1.25,
        track=TRACK,
        entries=True,
    )
    changes = playing.changes(stopped)
    assert changes["PlaybackStatus"] == ("s", "Playing")
    assert changes["LoopStatus"] == ("s", "Playlist")
    assert changes["Shuffle"] == ("b", True)
    assert changes["Volume"] == ("d", 1.25)
    assert changes["Metadata"] == ("a{sv}", TRACK.metadata())
    assert changes["CanSeek"] == ("b", True)
    for name in ("CanGoNext", "CanGoPrevious", "CanPlay", "CanPause"):
        assert changes[name] == ("b", True)
    # Only what changed.
    paused = dataclasses.replace(playing, status="Paused")
    assert paused.changes(playing) == {"PlaybackStatus": ("s", "Paused")}


def test_shuffle() -> None:
    assert PlayerState().with_shuffle(True) == "tracks"
    assert PlayerState(shuffle="releases").with_shuffle(True) == "releases"
    assert PlayerState(shuffle="releases").with_shuffle(False) == "off"


def test_seek_and_set_position() -> None:
    state = PlayerState(track=TRACK)
    assert seek_target(state, 10.0, 5.0) == 15.0
    assert seek_target(state, 10.0, -20.0) == 0.0
    # Past the end: the next track.
    assert seek_target(state, 270.0, 20.0) is None
    assert seek_target(PlayerState(), 0.0, 5.0) == 0.0
    path = TRACK.object_path
    assert position_target(state, path, 12.5) == 12.5
    assert position_target(state, "/io/github/pprkut/roquette/track/8", 1) is None
    assert position_target(state, path, -1) is None
    assert position_target(state, path, 300) is None
    assert position_target(PlayerState(), path, 1) is None


def test_instance_name() -> None:
    assert instance_name(42) == "org.mpris.MediaPlayer2.roquette.instance42"


# On a bus


class FakeControls:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.at = 12.0
        self.raisable = True

    def __getattr__(self, name: str) -> Callable[..., None]:
        def call(*args: Any) -> None:
            self.calls.append(" ".join([name, *map(str, args)]))

        return call

    def position(self) -> float:
        return self.at

    def can_raise(self) -> bool:
        return self.raisable


Scenario = Callable[[Any, Any, FakeControls], Awaitable[None]]


def on_bus(address: str, scenario: Scenario, state: PlayerState) -> None:
    """Run `scenario` with the service started on the bus at `address`
    and a client's proxy of its object."""
    from dbus_fast.aio import MessageBus

    from roquette.mpris.service import Mpris

    async def main() -> None:
        controls = FakeControls()
        service = await Mpris.start(controls, state, bus_address=address)
        client = await MessageBus(address).connect()
        try:
            introspection = await client.introspect(service.name, OBJECT_PATH)
            proxy = client.get_proxy_object(service.name, OBJECT_PATH, introspection)
            await asyncio.wait_for(scenario(service, proxy, controls), 10)
        finally:
            client.disconnect()
            service.close()

    asyncio.run(main())


def test_the_application(bus_address: str) -> None:
    async def scenario(service: Any, proxy: Any, controls: FakeControls) -> None:
        assert service.name == "org.mpris.MediaPlayer2.roquette"
        root = proxy.get_interface("org.mpris.MediaPlayer2")
        assert await root.get_identity() == "Roquette"
        assert await root.get_desktop_entry() == "io.github.pprkut.roquette"
        assert await root.get_can_raise()
        assert await root.get_can_quit()
        assert not await root.get_has_track_list()
        assert await root.get_supported_uri_schemes() == []
        await root.call_raise()
        await root.call_quit()
        assert controls.calls == ["raise_window", "quit"]

    on_bus(bus_address, scenario, PlayerState())


def test_the_player(bus_address: str) -> None:
    state = PlayerState(status="Playing", volume=0.8, track=TRACK, entries=True)

    async def scenario(service: Any, proxy: Any, controls: FakeControls) -> None:
        player = proxy.get_interface("org.mpris.MediaPlayer2.Player")
        assert await player.get_playback_status() == "Playing"
        assert await player.get_position() == 12_000_000
        assert await player.get_volume() == 0.8
        assert await player.get_loop_status() == "None"
        assert await player.get_rate() == 1.0
        metadata = await player.get_metadata()
        assert metadata["mpris:trackid"].value == TRACK.object_path
        assert metadata["mpris:length"].value == 280_500_000
        assert metadata["xesam:artist"].value == ["Pink Floyd"]
        assert await player.get_can_seek() and await player.get_can_control()

        for method in ("play", "pause", "play_pause", "stop", "next", "previous"):
            await getattr(player, f"call_{method}")()
        assert controls.calls == [
            "play",
            "pause",
            "play_pause",
            "stop",
            "next",
            "previous",
        ]
        controls.calls.clear()

        await player.call_seek(5_000_000)
        await player.call_seek(-60_000_000)
        # Past the end: the next track.
        await player.call_seek(300_000_000)
        await player.call_set_position(TRACK.object_path, 30_000_000)
        # Not the track shown: nothing.
        await player.call_set_position(NO_TRACK, 30_000_000)
        await player.set_volume(1.2)
        await player.set_volume(-1.0)
        await player.set_loop_status("Track")
        await player.set_shuffle(True)
        await player.set_shuffle(False)
        assert controls.calls == [
            "seek_to 17.0",
            "seek_to 0.0",
            "next",
            "seek_to 30.0",
            "set_volume 1.2",
            "set_volume 0.0",
            "set_repeat track",
            "set_shuffle tracks",
            "set_shuffle off",
        ]
        from dbus_fast import DBusError

        with pytest.raises(DBusError):
            await player.set_loop_status("Sometimes")
        with pytest.raises(DBusError):
            await player.call_open_uri("file:///music/x.flac")

    on_bus(bus_address, scenario, state)


def test_changes_are_announced(bus_address: str) -> None:
    state = PlayerState(track=TRACK, entries=True)

    async def scenario(service: Any, proxy: Any, controls: FakeControls) -> None:
        properties = proxy.get_interface("org.freedesktop.DBus.Properties")
        player = proxy.get_interface("org.mpris.MediaPlayer2.Player")
        changed: asyncio.Queue[tuple[str, dict[str, Any], list[str]]] = asyncio.Queue()
        seeked: asyncio.Queue[int] = asyncio.Queue()
        properties.on_properties_changed(lambda *args: changed.put_nowait(args))
        player.on_seeked(seeked.put_nowait)
        # A round trip: the matches are in place.
        await player.get_playback_status()

        service.update(PlayerState(status="Playing", track=TRACK, entries=True))
        interface, values, _ = await changed.get()
        assert interface == "org.mpris.MediaPlayer2.Player"
        assert {name: v.value for name, v in values.items()} == {
            "PlaybackStatus": "Playing"
        }
        service.update(PlayerState(status="Playing", entries=True))
        _, values, _ = await changed.get()
        assert set(values) == {"Metadata", "CanSeek"}
        assert values["Metadata"].value["mpris:trackid"].value == NO_TRACK
        service.seeked(61.5)
        assert await seeked.get() == 61_500_000
        assert changed.empty()

    on_bus(bus_address, scenario, state)


def test_a_second_player_has_a_name_of_its_own(bus_address: str) -> None:
    from roquette.mpris.service import Mpris

    async def scenario(service: Any, proxy: Any, controls: FakeControls) -> None:
        second = await Mpris.start(controls, PlayerState(), bus_address=bus_address)
        try:
            assert second.name == instance_name(os.getpid())
            # A third in the same process finds both names taken.
            with pytest.raises(RuntimeError, match=r"instance\d+ is taken"):
                await Mpris.start(controls, PlayerState(), bus_address=bus_address)
        finally:
            second.close()

    on_bus(bus_address, scenario, PlayerState())


def test_without_a_bus(tmp_path: Path) -> None:
    from roquette.mpris.service import Mpris

    async def main() -> None:
        with pytest.raises(OSError):
            await Mpris.start(
                FakeControls(),
                PlayerState(),
                bus_address=f"unix:path={tmp_path / 'none'}",
            )

    asyncio.run(main())
