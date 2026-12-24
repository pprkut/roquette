#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Reproduce playbin3's deadlocks around a gapless track change, without
roquette (docs/decisions/0004-playback-engine.md, "A track change that
never finishes").

Plays two short FLAC files gapless (the second one's URI is set in
`about-to-finish`) through a fakesink that doesn't sync to the clock,
round after round, in one of two ways:

- To the end, then to NULL, with a new playbin3 each round. GStreamer
  1.28.9 deadlocks within a few rounds, 1.28.10 doesn't: a thread of
  GStreamer's pool shuts down an element and waits for typefind's stream
  lock, while typefind's streaming thread, in its `have-type` signal,
  waits in `gst_element_sync_state_with_parent` for the state lock the
  other one holds.
- `--restart`: one playbin3, restarted through READY at a random moment,
  as roquette does when another track is played. 1.28.10 deadlocks
  within a hundred rounds or so: `set_state` waits for a pad's stream
  lock, while the multiqueue's streaming thread holds it and waits for a
  lock of libgstplayback's.

No Python runs on the stuck threads (but the one that called
`set_state`).

    scripts/gst-gapless-deadlock.py [--restart] [--rounds N] [--same]
        [--single] [--sync] [--seed N]

`--same` queues the same file again, `--single` queues none, `--sync`
plays in real time. Exits with 1 once a round is stuck for 10 s: then
`gdb -p PID -batch -ex "thread apply all bt"` (the PID is printed; as
root where kernel.yama.ptrace_scope is 1) shows the threads, before
Enter ends it. The files are made once, in build/gst-gapless-deadlock.
"""

import argparse
import contextlib
import os
import random
import threading
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FILES = REPO / "build" / "gst-gapless-deadlock"
# A round is over within this, or it's stuck.
ROUND_TIMEOUT = 10
# A restart comes at a random moment up to this many seconds after the
# start: past the hand-over to the second file, when it plays as fast as
# it can, and in real time.
RESTART_WITHIN = 0.012
RESTART_WITHIN_SYNC = 1.2


def make_file(path: Path, freq: int) -> None:
    """About 0.9 s of a sine, as FLAC."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    pipeline = Gst.parse_launch(
        f"audiotestsrc num-buffers=40 samplesperbuffer=1024 freq={freq}"
        " ! audio/x-raw,rate=44100,channels=2 ! flacenc"
        f' ! filesink location="{path}"'
    )
    pipeline.set_state(Gst.State.PLAYING)
    bus = pipeline.get_bus()
    assert bus is not None
    bus.timed_pop_filtered(Gst.CLOCK_TIME_NONE, Gst.MessageType.EOS)
    pipeline.set_state(Gst.State.NULL)


class Player:
    """A playbin3 that plays `first`, then `second` (if given) gapless."""

    def __init__(self, first: str, second: str | None, sync: bool) -> None:
        self.first, self.second = first, second
        playbin = Gst.ElementFactory.make("playbin3")
        sink = Gst.ElementFactory.make("fakesink")
        assert playbin is not None and sink is not None
        sink.set_property("sync", sync)
        playbin.set_property("audio-sink", sink)
        playbin.set_property("flags", 0x2)  # audio only
        bus = playbin.get_bus()
        assert bus is not None
        self.playbin, self.bus = playbin, bus
        self.queued = False
        if second is not None:
            playbin.connect("about-to-finish", self._about_to_finish)

    def _set_uri(self, uri: str) -> None:
        # Not `set_property`, which keeps the GIL: a deadlock of its own
        # (docs/decisions/0002-playback.md).
        Gst.util_set_object_arg(self.playbin, "uri", uri)

    def _about_to_finish(self, _: Gst.Element) -> None:
        if not self.queued and self.second is not None:
            self.queued = True
            self._set_uri(self.second)

    def start(self) -> None:
        """Start from the first file, whatever is playing."""
        self.playbin.set_state(Gst.State.READY)
        while self.bus.pop() is not None:
            pass
        self.queued = False
        self._set_uri(self.first)
        self.playbin.set_state(Gst.State.PLAYING)

    def wait(self, timeout: int) -> None:
        """Until the end, for `timeout` ns at most."""
        message = self.bus.timed_pop_filtered(
            timeout, Gst.MessageType.EOS | Gst.MessageType.ERROR
        )
        if message is not None and message.type == Gst.MessageType.ERROR:
            error, debug = message.parse_error()
            print(f"\nerror: {error.message} ({debug})")
            os._exit(2)

    def stop(self) -> None:
        self.playbin.set_state(Gst.State.NULL)


def stuck(n: int) -> None:
    """On a thread of its own, as the main one may be what's stuck."""
    print(f"\nround {n} isn't over after {ROUND_TIMEOUT} s: deadlocked")
    with contextlib.suppress(EOFError):
        input("Enter ends it (the pipeline can't be stopped). ")
    os._exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Reproduce playbin3's deadlocks.")
    parser.add_argument("--rounds", type=int, default=1000)
    parser.add_argument(
        "--restart", action="store_true", help="restart while it's playing"
    )
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--same", action="store_true", help="the same file twice")
    files.add_argument("--single", action="store_true", help="one file, not gapless")
    parser.add_argument("--sync", action="store_true", help="in real time")
    parser.add_argument("--seed", type=int, help="for the moments of the restarts")
    args = parser.parse_args()
    Gst.init(None)
    print(f"{Gst.version_string()}, PID {os.getpid()}")
    a, b = FILES / "a.flac", FILES / "b.flac"
    make_file(a, 440)
    make_file(b, 660)
    first = Gst.filename_to_uri(str(a))
    second = Gst.filename_to_uri(str(b))
    if args.same:
        second = first
    elif args.single:
        second = None
    moments = random.Random(args.seed)
    within = RESTART_WITHIN_SYNC if args.sync else RESTART_WITHIN
    player: Player | None = None
    for n in range(1, args.rounds + 1):
        watchdog = threading.Timer(ROUND_TIMEOUT, stuck, [n])
        watchdog.daemon = True
        watchdog.start()
        if player is None:
            player = Player(first, second, args.sync)
        player.start()
        if args.restart:
            player.wait(int(moments.uniform(0, within) * Gst.SECOND))
        else:
            player.wait(Gst.CLOCK_TIME_NONE)
            player.stop()
            player = None
        watchdog.cancel()
        print(".", end="", flush=True)
    if player is not None:
        player.stop()
    print(f"\n{args.rounds} rounds, no deadlock")


if __name__ == "__main__":
    main()
