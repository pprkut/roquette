#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Reproduce playbin3's deadlock in a gapless track change, without roquette.

Plays two short FLAC files gapless (the second one's URI is set in
`about-to-finish`) through a fakesink that doesn't sync to the clock,
and goes to NULL at the end; round after round. GStreamer 1.28.9
deadlocks within a few rounds (docs/decisions/0004-playback-engine.md,
"A track change that never finishes"): a thread of GStreamer's pool
shuts down an element and waits for typefind's stream lock, while
typefind's streaming thread, in its `have-type` signal, waits in
`gst_element_sync_state_with_parent` for the state lock the other one
holds. No Python runs on those threads.

    scripts/gst-gapless-deadlock.py [--rounds N] [--same] [--sync]

`--same` queues the same file again, `--sync` plays in real time (which
hasn't deadlocked). Exits with 1 once a round doesn't end within 10 s:
then `gdb -p PID -batch -ex "thread apply all bt"` (the PID is printed)
shows the threads, before Enter ends it. The files are made once, in
build/gst-gapless-deadlock.
"""

import argparse
import os
import sys
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FILES = REPO / "build" / "gst-gapless-deadlock"
# A round's end of stream comes within this, or it's stuck.
ROUND_TIMEOUT = 10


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


def play_round(first: str, second: str, sync: bool) -> bool:
    """Play `first`, then `second` gapless; whether it ended."""
    playbin = Gst.ElementFactory.make("playbin3")
    sink = Gst.ElementFactory.make("fakesink")
    assert playbin is not None and sink is not None
    sink.set_property("sync", sync)
    playbin.set_property("audio-sink", sink)
    playbin.set_property("flags", 0x2)  # audio only
    queued = False

    def about_to_finish(element: Gst.Element) -> None:
        nonlocal queued
        if not queued:
            queued = True
            element.set_property("uri", second)

    playbin.connect("about-to-finish", about_to_finish)
    playbin.set_property("uri", first)
    playbin.set_state(Gst.State.PLAYING)
    bus = playbin.get_bus()
    assert bus is not None
    message = bus.timed_pop_filtered(
        ROUND_TIMEOUT * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR
    )
    if message is None:
        return False
    if message.type == Gst.MessageType.ERROR:
        error, debug = message.parse_error()
        sys.exit(f"error: {error.message} ({debug})")
    playbin.set_state(Gst.State.NULL)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rounds", type=int, default=100)
    parser.add_argument("--same", action="store_true", help="the same file twice")
    parser.add_argument("--sync", action="store_true", help="in real time")
    args = parser.parse_args()
    Gst.init(None)
    print(f"{Gst.version_string()}, PID {os.getpid()}")
    a, b = FILES / "a.flac", FILES / "b.flac"
    make_file(a, 440)
    make_file(b, 660)
    first = Gst.filename_to_uri(str(a))
    second = first if args.same else Gst.filename_to_uri(str(b))
    for n in range(1, args.rounds + 1):
        if not play_round(first, second, args.sync):
            print(f"\nround {n} didn't end within {ROUND_TIMEOUT} s: deadlocked")
            input("Enter ends it (the pipeline can't be stopped). ")
            os._exit(1)
        print(".", end="", flush=True)
    print(f"\n{args.rounds} rounds, no deadlock")


if __name__ == "__main__":
    main()
