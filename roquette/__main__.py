# SPDX-FileCopyrightText: Copyright 2017-2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Command line entry point: `python3 -m roquette`."""

import argparse
import math
from collections.abc import Sequence
from pathlib import Path

from roquette import __version__, memory


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="roquette",
        description="Music player for obsessive-compulsive music geeks.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "--beets-config",
        type=Path,
        metavar="FILE",
        help="a beets config file read over the user's, as `beet -c`"
        " (the user's is in $BEETSDIR or beets' default directory)",
    )
    parser.add_argument(
        "--module",
        choices=["tree", "browse", "playlists"],
        help="the module shown first (default: the one shown last time)",
    )
    parser.add_argument(
        "--color-scheme",
        choices=["light", "dark"],
        help="use this colour scheme instead of the desktop's",
    )
    parser.add_argument(
        "--no-thumbnails",
        action="store_true",
        help="decode every cover instead of using the shared thumbnail cache",
    )
    parser.add_argument(
        "--cover-cache",
        type=int,
        default=32,
        metavar="MIB",
        help="memory for decoded covers (default: %(default)s MiB)",
    )
    desktop_files = parser.add_mutually_exclusive_group()
    desktop_files.add_argument(
        "--install-desktop",
        action="store_true",
        help="install the .desktop file and the icons for you, in ~/.local/share,"
        " so that the desktop's launcher has this Roquette, and quit; for"
        " installations with pipx and the like, a distribution's package has them",
    )
    desktop_files.add_argument(
        "--uninstall-desktop",
        action="store_true",
        help="remove what --install-desktop installed, and quit",
    )
    lastfm = parser.add_mutually_exclusive_group()
    lastfm.add_argument(
        "--lastfm-login",
        action="store_true",
        help="let Roquette scrobble to your Last.fm account: opens Last.fm in the"
        " browser, keeps the key it gets in the desktop's wallet or keyring, and"
        " quits (needs lastfm.api_key and lastfm.api_secret in the beets config)",
    )
    lastfm.add_argument(
        "--lastfm-logout",
        action="store_true",
        help="remove the key --lastfm-login got, and quit",
    )
    playback = parser.add_argument_group(
        "playback",
        "The options with a setting in brackets set that setting of the beets"
        " config's roquette: section (README.rst) for this run.",
    )
    playback.add_argument(
        "--play",
        metavar="QUERY",
        help="replace the live playlist (it's saved) with the tracks a beets query"
        " finds, in its order, and play them once the library is loaded",
    )
    playback.add_argument(
        "--list-outputs",
        action="store_true",
        help="list the audio outputs, each as its roquette.audio.output setting"
        " and its --audio-sink, and quit",
    )
    playback.add_argument(
        "--audio-sink",
        metavar="SINK",
        help="the GStreamer audio sink: an element, or an element with properties"
        " as --list-outputs shows them, or '' for autoaudiosink's choice"
        " (roquette.audio.output)",
    )
    playback.add_argument(
        "--audio-buffer",
        type=milliseconds,
        metavar="MS",
        help="the audio sink's buffer, where it has one, unless --audio-sink sets"
        " its buffer-time (roquette.audio.buffer)",
    )
    playback.add_argument(
        "--audio-latency",
        type=milliseconds,
        metavar="MS",
        help="the size of the segments the audio sink writes, where it has them,"
        " unless --audio-sink sets its latency-time; larger ones wake it less"
        " often (roquette.audio.latency)",
    )
    playback.add_argument(
        "--replaygain",
        choices=["auto", "track", "album", "off"],
        help="album gain for tracks played next to others of their release"
        " (auto), or always track or album gain, or none (roquette.replaygain.mode)",
    )
    playback.add_argument(
        "--replaygain-source",
        choices=["beets", "tags"],
        help="the ReplayGain values of the beets database, or of the files'"
        " tags; without values in beets, the tags count (roquette.replaygain.source)",
    )
    playback.add_argument(
        "--preamp",
        type=decibels,
        metavar="DB",
        help="added to the ReplayGain (roquette.replaygain.preamp)",
    )
    playback.add_argument(
        "--repeat",
        choices=["off", "track", "playlist"],
        help="repeat the current track or the playlist; kept for the next start"
        " (default: as last time, off the first time)",
    )
    playback.add_argument(
        "--shuffle",
        choices=["off", "tracks", "releases"],
        help="play the tracks, or the releases, of the playlist in a random"
        " order; kept for the next start (default: as last time, off the first"
        " time)",
    )
    measuring = parser.add_argument_group("measuring (scripts/measure.sh)")
    measuring.add_argument(
        "--measure",
        action="store_true",
        help="print startup timings to stderr (the UI state isn't read or kept)",
    )
    measuring.add_argument(
        "--floor",
        action="store_true",
        help="only an empty window, with beets, Slint and GStreamer loaded",
    )
    measuring.add_argument(
        "--scale",
        type=int,
        default=1,
        metavar="N",
        help="show the library N times over, as a larger one",
    )
    measuring.add_argument(
        "--autoscroll",
        choices=["tree", "browse", "playlists", "playlist"],
        help="scroll the module, or the live playlist's pane, from top to"
        " bottom, then quit (the UI state isn't read or kept)",
    )
    measuring.add_argument(
        "--autoscroll-speed",
        type=float,
        default=8000,
        metavar="PX",
        help="logical pixels per second (default: %(default)s)",
    )
    measuring.add_argument(
        "--autoscroll-settle",
        type=float,
        default=3,
        metavar="SECONDS",
        help="time to wait after the scroll before quitting (default: %(default)s)",
    )
    return parser.parse_args(argv)


def milliseconds(text: str) -> float:
    """A duration in milliseconds, larger than 0."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not (value > 0 and math.isfinite(value)):
        raise argparse.ArgumentTypeError(f"not a duration above 0 ms: {text!r}")
    return value


def decibels(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"not a number of dB: {text!r}")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    # Before Slint, GStreamer or any worker starts a thread.
    memory.one_arena()
    args = parse_args(argv)
    if args.install_desktop or args.uninstall_desktop:
        from roquette import desktop

        return desktop.run(remove=args.uninstall_desktop)
    from roquette import app

    return app.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
