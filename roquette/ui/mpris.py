# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The window as an MPRIS player (`roquette.mpris`): its state from the
transport bar (what it shows, so a gapless track change is announced
once it's heard) and the live playlist, and the controls MPRIS clients
call, which act as the transport bar's do."""

import sys
from typing import TYPE_CHECKING

import slint

from roquette.mpris.model import PlayerState, Track
from roquette.playback import volume as volumes
from roquette.playback.source import State
from roquette.queue.playlist import Repeat, Shuffle
from roquette.ui import activation

if TYPE_CHECKING:
    from roquette.mpris.service import Mpris
    from roquette.ui.window import MainWindow

STATUS = {
    State.STOPPED: "Stopped",
    State.PLAYING: "Playing",
    State.PAUSED: "Paused",
}


class MprisBridge:
    """On the event loop; `start` puts the player on the session bus."""

    def __init__(self, window: "MainWindow") -> None:
        self.window = window
        self.service: Mpris | None = None
        self._closed = False

    async def start(self) -> str | None:
        """Put the player on the bus; its name, or None if there's no
        bus (reported)."""
        # dbus-fast is imported here, once the window is filled.
        from roquette.mpris.service import Mpris

        try:
            service = await Mpris.start(self, self.state())
        except Exception as error:
            print(
                f"roquette: no MPRIS (media keys, the desktop's media controls):"
                f" {error}",
                file=sys.stderr,
            )
            return None
        if self._closed:
            service.close()
            return None
        self.service = service
        # What changed meanwhile.
        service.update(self.state())
        return service.name

    def close(self) -> None:
        self._closed = True
        if self.service is not None:
            self.service.close()
            self.service = None

    def changed(self) -> None:
        if self.service is not None:
            self.service.update(self.state())

    def seeked(self, position: float) -> None:
        if self.service is not None:
            self.service.seeked(position)

    def state(self) -> PlayerState:
        transport = self.window.transport
        live = self.window.live
        track = None
        source = transport.playing
        playable = source.playable if source is not None else None
        if source is not None and playable is not None:
            text = playable.text
            track = Track(
                id=playable.id,
                title=text.title,
                artist=text.artist,
                album=text.album,
                albumartist=text.albumartist,
                disc=text.disc,
                track=text.track,
                length=source.length or playable.length,
                path=playable.path,
                cover=transport.cover,
            )
        return PlayerState(
            status=STATUS[transport.state],
            repeat=live.repeat.value if live is not None else "off",
            shuffle=live.shuffle.value if live is not None else "off",
            volume=round(volumes.percent(transport.volume) / 100, 4),
            track=track,
            entries=live is not None and len(live.playlist) > 0,
        )

    # The controls (roquette.mpris.model.Controls)

    def play(self) -> None:
        if self.window.live is not None:
            self.window.live.resume()

    def pause(self) -> None:
        if self.window.live is not None:
            self.window.live.pause()

    def play_pause(self) -> None:
        if self.window.live is not None:
            self.window.live.play_pause()

    def stop(self) -> None:
        if self.window.live is not None:
            self.window.live.stop()

    def next(self) -> None:
        if self.window.live is not None:
            self.window.live.next()

    def previous(self) -> None:
        if self.window.live is not None:
            self.window.live.previous()

    def position(self) -> float:
        engine = self.window.engine
        if self.window.transport.playing is None or engine is None:
            return 0.0
        return engine.position() or 0.0

    def seek_to(self, position: float) -> None:
        self.window.transport.seek(position)

    def set_volume(self, volume: float) -> None:
        self.window.transport.set_volume(volume * 100)

    def set_repeat(self, mode: str) -> None:
        if self.window.live is not None:
            self.window.live.repeat = Repeat(mode)

    def set_shuffle(self, mode: str) -> None:
        if self.window.live is not None:
            self.window.live.shuffle = Shuffle(mode)

    def can_raise(self) -> bool:
        return activation.can_activate()

    def raise_window(self) -> None:
        self.window.activate()

    def quit(self) -> None:
        slint.quit_event_loop()
