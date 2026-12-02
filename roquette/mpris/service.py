# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The MPRIS player on the session bus, with dbus-fast (asyncio, on the
event loop): org.mpris.MediaPlayer2 and org.mpris.MediaPlayer2.Player
at /org/mpris/MediaPlayer2, without a track list.

The properties are those of the last `PlayerState` given to `update`,
which announces the ones that changed (PropertiesChanged); the position
is read from the player when asked for, and a jump is announced with
Seeked. Calls go to the `Controls`. Nothing is polled: dbus-fast reads
the bus' socket when there's something to read.
"""

import os
from typing import Annotated, Any

from dbus_fast import BusType, DBusError, ErrorType, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import (
    DBusBool,
    DBusDict,
    DBusDouble,
    DBusInt64,
    DBusObjectPath,
    DBusSignature,
    DBusStr,
)
from dbus_fast.constants import NameFlag, RequestNameReply
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal

from roquette import APP_ID
from roquette.mpris.model import (
    BUS_NAME,
    LOOP_STATUS,
    OBJECT_PATH,
    REPEAT,
    STOPPED,
    Controls,
    PlayerState,
    Typed,
    instance_name,
    position_target,
    seek_target,
)

DBusStrings = Annotated[list[str], DBusSignature("as")]

READ = PropertyAccess.READ

MICROSECONDS = 1_000_000


def wrapped(value: Typed) -> Any:
    """A value as dbus-fast sends it: a dictionary's values as variants."""
    signature, data = value
    if signature == "a{sv}":
        return {key: Variant(*item) for key, item in data.items()}
    return data


class Root(ServiceInterface):
    """org.mpris.MediaPlayer2: the application."""

    def __init__(self, controls: Controls) -> None:
        super().__init__("org.mpris.MediaPlayer2")
        self.controls = controls

    @dbus_method()
    def Raise(self) -> None:
        self.controls.raise_window()

    @dbus_method()
    def Quit(self) -> None:
        self.controls.quit()

    @dbus_property(access=READ)
    def CanQuit(self) -> DBusBool:
        return True

    @dbus_property(access=READ)
    def CanRaise(self) -> DBusBool:
        return self.controls.can_raise()

    @dbus_property(access=READ)
    def HasTrackList(self) -> DBusBool:
        return False

    @dbus_property(access=READ)
    def Identity(self) -> DBusStr:
        return "Roquette"

    @dbus_property(access=READ)
    def DesktopEntry(self) -> DBusStr:
        return APP_ID

    @dbus_property(access=READ)
    def SupportedUriSchemes(self) -> DBusStrings:
        # Only what's in the beets library plays; OpenUri isn't offered.
        return []

    @dbus_property(access=READ)
    def SupportedMimeTypes(self) -> DBusStrings:
        return []


class Player(ServiceInterface):
    """org.mpris.MediaPlayer2.Player: playback.

    mypy knows setters only of `property`, not of dbus-fast's properties
    (hence the `no-redef`s).
    """

    def __init__(self, controls: Controls) -> None:
        super().__init__("org.mpris.MediaPlayer2.Player")
        self.controls = controls
        self.state = STOPPED

    def _value(self, name: str) -> Any:
        return wrapped(self.state.properties()[name])

    # Methods

    @dbus_method()
    def Next(self) -> None:
        self.controls.next()

    @dbus_method()
    def Previous(self) -> None:
        self.controls.previous()

    @dbus_method()
    def Pause(self) -> None:
        self.controls.pause()

    @dbus_method()
    def PlayPause(self) -> None:
        self.controls.play_pause()

    @dbus_method()
    def Stop(self) -> None:
        self.controls.stop()

    @dbus_method()
    def Play(self) -> None:
        self.controls.play()

    @dbus_method()
    def Seek(self, Offset: DBusInt64) -> None:
        target = seek_target(
            self.state, self.controls.position(), Offset / MICROSECONDS
        )
        if target is None:
            self.controls.next()
        elif self.state.track is not None:
            self.controls.seek_to(target)

    @dbus_method()
    def SetPosition(self, TrackId: DBusObjectPath, Position: DBusInt64) -> None:
        target = position_target(self.state, TrackId, Position / MICROSECONDS)
        if target is not None:
            self.controls.seek_to(target)

    @dbus_method()
    def OpenUri(self, Uri: DBusStr) -> None:
        raise DBusError(ErrorType.NOT_SUPPORTED, "Roquette plays its beets library")

    @dbus_signal()
    def Seeked(self, position: int) -> DBusInt64:
        return position

    # Properties

    @dbus_property(access=READ)
    def PlaybackStatus(self) -> DBusStr:
        return str(self._value("PlaybackStatus"))

    @dbus_property()
    def LoopStatus(self) -> DBusStr:
        return LOOP_STATUS[self.state.repeat]

    @LoopStatus.setter  # type: ignore[no-redef]
    def LoopStatus(self, value: DBusStr) -> None:
        if value not in REPEAT:
            raise DBusError(ErrorType.INVALID_ARGS, f"no LoopStatus {value!r}")
        self.controls.set_repeat(REPEAT[value])

    @dbus_property()
    def Rate(self) -> DBusDouble:
        return 1.0

    @Rate.setter  # type: ignore[no-redef]
    def Rate(self, value: DBusDouble) -> None:
        # Only 1.0, as Minimum- and MaximumRate say.
        pass

    @dbus_property()
    def Shuffle(self) -> DBusBool:
        return self.state.shuffle != "off"

    @Shuffle.setter  # type: ignore[no-redef]
    def Shuffle(self, value: DBusBool) -> None:
        self.controls.set_shuffle(self.state.with_shuffle(value))

    @dbus_property(access=READ)
    def Metadata(self) -> DBusDict:
        metadata: dict[str, Variant] = self._value("Metadata")
        return metadata

    @dbus_property()
    def Volume(self) -> DBusDouble:
        return self.state.volume

    @Volume.setter  # type: ignore[no-redef]
    def Volume(self, value: DBusDouble) -> None:
        self.controls.set_volume(max(0.0, value))

    @dbus_property(access=READ)
    def Position(self) -> DBusInt64:
        return round(self.controls.position() * MICROSECONDS)

    @dbus_property(access=READ)
    def MinimumRate(self) -> DBusDouble:
        return 1.0

    @dbus_property(access=READ)
    def MaximumRate(self) -> DBusDouble:
        return 1.0

    @dbus_property(access=READ)
    def CanGoNext(self) -> DBusBool:
        return bool(self._value("CanGoNext"))

    @dbus_property(access=READ)
    def CanGoPrevious(self) -> DBusBool:
        return bool(self._value("CanGoPrevious"))

    @dbus_property(access=READ)
    def CanPlay(self) -> DBusBool:
        return bool(self._value("CanPlay"))

    @dbus_property(access=READ)
    def CanPause(self) -> DBusBool:
        return bool(self._value("CanPause"))

    @dbus_property(access=READ)
    def CanSeek(self) -> DBusBool:
        return bool(self._value("CanSeek"))

    @dbus_property(access=READ)
    def CanControl(self) -> DBusBool:
        return True


class Mpris:
    """The player on the bus; `start` it, `update` it, `close` it."""

    def __init__(self, bus: MessageBus, player: Player, name: str) -> None:
        self.bus = bus
        self.player = player
        self.name = name

    @classmethod
    async def start(
        cls,
        controls: Controls,
        state: PlayerState,
        *,
        bus_address: str | None = None,
    ) -> "Mpris":
        """Connect to the session bus (or the one at `bus_address`) and
        take MPRIS' name, or the name of a second instance if another
        player has it. Raises what connecting raises, and `RuntimeError`
        if neither name is given."""
        bus = await MessageBus(bus_address, bus_type=BusType.SESSION).connect()
        try:
            player = Player(controls)
            player.state = state
            bus.export(OBJECT_PATH, Root(controls))
            bus.export(OBJECT_PATH, player)
            owner = (RequestNameReply.PRIMARY_OWNER, RequestNameReply.ALREADY_OWNER)
            name = BUS_NAME
            reply = await bus.request_name(name, NameFlag.DO_NOT_QUEUE)
            if reply not in owner:
                name = instance_name(os.getpid())
                reply = await bus.request_name(name, NameFlag.DO_NOT_QUEUE)
                if reply not in owner:
                    raise RuntimeError(f"the bus name {name} is taken")
        except BaseException:
            bus.disconnect()
            raise
        return cls(bus, player, name)

    def update(self, state: PlayerState) -> None:
        """The player's state now: what changed is announced."""
        player = self.player
        changes = state.changes(player.state)
        player.state = state
        if changes and self.bus.connected:
            player.emit_properties_changed(
                {name: wrapped(value) for name, value in changes.items()}
            )

    def seeked(self, position: float) -> None:
        if self.bus.connected:
            self.player.Seeked(round(position * MICROSECONDS))

    def close(self) -> None:
        self.bus.disconnect()
