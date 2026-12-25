<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0007 — The main window (M5)

**Status:** proposed (2026-11-29).

## Context

M5 makes S1's window the main window (`docs/PLAN.md`, M5): the layout,
the module host and module API (context, actions, lazy loading), the
transport bar wired to the engine with Stop and "stop after the current
track", a seek bar with room for a waveform and the new volume control,
whose UI was left to M5 with what M2 reports (`AppliedGain`). With two
issues left open before: M2's track changes reported about the sink's
buffer before they're heard, and M1's views reading their rows' text
through the reader thread, which costs frames on the desktop. And a
smoke test of the window under Xvfb in CI.

M5 was built in a cloud session, without the dev library, music, a
sound card or a desktop; the window was checked under Xvfb, on the
fake library (`just fake-library`) and on the test library with
generated FLAC files (`tests/playable.py`), with screenshots and
clicks (xdotool).

## What was built

- **`roquette/modules/host.py`**: the module API (`Module`, `Services`,
  `Context`, `Follow`, `Actions`) and the host (`ModuleHost`). No Slint.
- **`roquette/queue/actions.py`**: append, play next and replace, the
  modules' actions on the live playlist, moved out of the window.
- **`roquette/ui/modules/`**: the registry of the modules and their UI
  code (Tracks, Covers), each bound to its `.slint` file's global
  (`tracks_module.slint`, `covers_module.slint`).
- **`roquette/ui/transport.py`** and **`transport_bar.slint`**: the
  transport bar, with `seek_bar.slint`, `volume_control.slint` and
  `icons.slint`; **`roquette/playback/volume.py`**, the volume control's
  scale and what it shows of the ReplayGain, without Slint.
- **`Engine.output_delay()`**: how long after a track change is
  reported it's heard.
- **`roquette/library/screen.py`**: the rows on screen read on the
  event loop's thread (amending `docs/decisions/0003-library.md`).
- **`roquette/ui/checked.py`**: Slint's components and globals with
  their names checked.
- **`tests/test_smoke.py`**, `just test-display`, and the workflow
  `display-tests.yml`.

## Decisions

### Modules

A module is a view model in plain Python and a Slint component; the UI
binds them in a subclass of `Module`. The host gives each module its
`Services`:

- **the library** (the service's reads) and the collection;
- **the context**: a `Context` of a track, a release and an album
  artist, any of them unknown. A module follows the selection (what's
  selected in the module used last) or playback (the playing track),
  as its `ModuleInfo` says, and the user can pin one for it (the API is
  there; nothing pins yet). Tracks and Covers make the selection.
- **the actions** on the live playlist.

**Lazy:** a module is made when it's first shown, and its Python code
imported then: Covers, and with it Pillow (about 11 ms of imports),
only when it's shown. The Slint side can't be lazy that way: every
`.slint` file is compiled with the window. Its view is made only while
it's shown (`if root.module-id == "covers": CoversView {}`), as before.

**Only the module shown gets updates.** A hidden module hears of what
changed meanwhile (the collection, its context) when it's shown again,
once, and only what changed. After a minute hidden (`DROP_AFTER`) it
drops its caches: Covers its decoded covers, both their rows' text. It
keeps its view model: the rows' order, the selection, the sort.

**One global per module.** Each module's `.slint` file exports a
global with its interface (`TracksModule`, `CoversModule`: the rows,
the selection, the callbacks) and its view, which binds to the global;
the window only makes the view. Before, every property and callback of
every module was the window's, forwarded through `main_window.slint`.
Python reads a global from the window (`window.TracksModule`); globals
can't be made per instance, which is fine for modules shown once.
Adding a module is its Python file in `roquette/ui/modules/`, its
`.slint` file, an entry in `MODULES` and one line in
`main_window.slint`; the module ids are checked against the UI state's
and the command line's by a test. The autoscroll measurement moved into
the modules' views too, with a global of its own.

### Slint's names checked

Slint's Python wrappers take any attribute (slint 1.19.1b1): a misspelt
property was set on the Python object and nothing happened, which the
smoke test didn't notice. The window's component, and every global read
from it, is wrapped (`checked()`) so that a name the `.slint` file
doesn't declare raises `AttributeError`; the declared names are the
wrapper class's attributes. It costs a Python call per property set,
nothing for callbacks from Slint, and the models aren't wrapped.

### The transport bar

One row, as in "UI concept": now playing (cover, title, artist ·
release, the rating's place), the controls, the seek bar, the volume.
The seek bar takes all the room the rest leaves (about 450 px of a
1,280 px window) at the bar's height.

- **The icons are paths** on a 24 × 24 grid (`icons.slint`), not font
  glyphs: they don't depend on the fonts installed, and they're drawn
  in the palette's colours.
- **Stop**, with "Stop after the current track" in its context menu
  (a check item). While it's on, the Stop button is highlighted. M3's
  live playlist clears it once it has stopped, and Stop clears it.
- **Repeat and shuffle**: a click goes to the next mode (repeat: off,
  the playlist, the track; shuffle: off, the tracks, the releases), the
  context menu to any, with the mode checked. Either is highlighted
  while on; repeating the track shows a "1" in the loop, shuffling by
  releases a record below the crossing. They replace `--repeat` and
  `--shuffle` as the way to change them, which stay for a start.
- **The menus** are Slint's popups, inside the window; at the bottom
  edge Slint moves them up so they fit.

### The seek bar

`seek_bar.slint`, a component of its own, built for a waveform
("Waveform" in the plan):

- **Its height** is the bar's (40 px preferred), not a slider's.
- **Two layers**: what's to come, and what has played clipped at the
  position. A waveform would be an image drawn in both colours, the
  position moving the clip; today they're lines.
- **No animation.** S1's `Slider` animated the knob, and the animation
  stopped halfway while paused, as nothing asked for frames (M2's open
  issue). The bar moves when the position does, once a second.
- **A drag** shows where it would seek, as a time over the bar, and
  seeks when it's released; a click seeks at once.

### The volume control

- **0–150 % on the desktop's scale**: percent on a cubic curve, as
  PulseAudio's and PipeWire's volumes (50 % is −18 dB), up to 150 %
  (+10.6 dB), as Plasma's "raise maximum volume". The engine gets the
  linear factor (playbin3 goes to 10); the UI state keeps the factor,
  as M4 decided, and one above the control's end stays until the
  control moves. The mouse wheel moves it by 5 %.
- **The slider marks 100 %**, and, when the playing track would clip
  within the range, the point from which it does
  (`AppliedGain.clip_volume`); the track beyond it is in a warning
  colour, the filled part too when the volume is past it.
- **A second line under it**: the volume in percent, and the mode with
  the level of ReplayGain and volume together, e.g. `100 %  album
  −3.0 dB` (or `track`, `no ReplayGain` for the fallback gain, `off`).
  The level is yellow (the rating's colour) when the peak limited the
  gain, red when the track clips at this volume.
- **The details** behind a click on the speaker or the level, in a
  popup: the values used and the pre-amp (and the mode asked for when
  the other's values were used), where they came from (beets or the
  tags), the peak or what it limited the gain to, the volume in dB, the
  level of both, and from which volume the track clips.

### Now playing waits until the track is heard

A track change while playing is reported when the next stream reaches
the sink, which takes it once the previous one is in its buffer: it's
heard the buffer's length later (M2). `Engine.output_delay()` is the
sink's `buffer-time` where it has one (pulsesink, alsasink; 0.4 s by
default, `roquette.audio.buffer`), 0 otherwise (pipewiresink, fakesink).
The transport bar shows a track change that late when something was
playing before; a start from Stop or a click shows at once, as its
audio starts about then too. The position doesn't tick meanwhile. The
window's "playing track N" mark (`--measure`) comes with it.

The playing release's cover is shown at 48 px, decoded on the worker
thread that loads GStreamer at the start (`roquette worker`), so no
thread is added.

### The rows on screen, read on the event loop's thread

M1 left the views reading their rows' text through the reader, and on
the desktop the GIL's hand-overs with it cost frames: the track list
scrolled at 49 fps (60 with the text in memory, S1), and at ten times
the speed at 28 with the rows empty as they came into view. The plan's
option, taken:

- **`ScreenReader`** reads the text of a block of rows by id on the
  event loop's thread, through a read-only connection of its own with a
  busy timeout of 0: it never waits. A block of 32–96 rows by id takes
  well under a millisecond.
- **While another program holds a lock** that keeps readers out
  (`beet` committing, with a journal that isn't WAL), the read fails at
  once, and the views read through the reader as before, which waits
  for the lock; for half a second after a failure the views don't try,
  as `beet` may hold the lock for a while.
- **Not through a beets `Library`**: a beets transaction takes a lock
  the library's threads share, which the reader may hold while it waits
  for the database. The SQL of the text reads is split from beets'
  `Library` for it; relative paths (the covers') are resolved within
  beets' `context.music_dir`.
- **Each view reads the block around a row before the row**, so the row
  has its text when it's first shown.

This amends `docs/decisions/0003-library.md`'s "a view waits for its
rows without blocking the event loop": a view now reads its rows on the
event loop, without waiting, and waits for the reader only while it
can't. What it gains on the desktop is still to be measured (see
"Measurements").

### The smoke test

`tests/test_smoke.py` starts roquette as it's started, in a process of
its own, on the test library with generated FLAC files, covers and
ReplayGain values (`tests/playable.py`), shown 50 times over so that
the views scroll; it plays into a fakesink that keeps time and scrolls
each module (`--autoscroll`), with the software renderer and FemtoVG
(llvmpipe). It checks the marks of `--measure`, the exit status, the
live playlist's file, and that nothing printed an exception or an
error: an exception in a callback doesn't stop roquette. With the
names checked, a misspelt property is such an exception.

The tests that open windows are marked `display` and left out unless
asked for (`-m display`), so that `just test` on the desktop doesn't
open windows. `just test-display` runs them under `xvfb-run`;
`display-tests.yml` does for pull requests, master, weekly and on
demand, after `scripts/setup-ci.sh --display` (Xvfb and Mesa). They
take about 30 s here, 90 s in CI.

## Measurements

`SCENARIOS="startup idle scroll" just measure femtovg software` under
Xvfb (llvmpipe) on the fake library, M4 (`master`, 6e14c65) and M5 in
turns, twice (M4, M5, M4, M5 for each renderer), in the same container;
startup the median of 5 runs in ms from starting `python3`, idle after
5 s for 30 s. Each cell is the two rounds:

| variant | what | M4 | M5 |
|---|---|---|---|
| femtovg | window created | 281.2, 262.9 | 247.9, 257.2 |
| femtovg | library loaded | 437.1, 373.5 | 361.6, 351.7 |
| femtovg | idle RSS / PSS MiB | 237.5 / 213.3, 234.5 / 210.3 | 232.6 / 208.4, 233.1 / 208.9 |
| femtovg | the floor's RSS MiB | 182.4, 182.2 | 179.7, 179.8 |
| femtovg | tracks, fps median / min | 62 / 61, 62 / 60 | 62 / 61, 62 / 58 |
| femtovg | tracks 10×, fps | 59 / 46, 53 / 43 | 47 / 34, 47 / 37 |
| femtovg | covers cold / warm, fps | 62 / 62, 62 / 61 (both rounds) | 62 / 59–62 |
| software | window created | 249.9, 290.2 | 263.6, 260.5 |
| software | library loaded | 338.0, 371.8 | 334.4, 323.2 |
| software | idle RSS / PSS MiB | 117.6 / 112.3, 117.5 / 112.2 | 116.4 / 111.1, 116.7 / 111.3 |
| software | tracks 10×, fps | 62 / 60, 62 / 48 | 56 / 39, 57 / 47 |

Threads (17 with FemtoVG, 8 with the software renderer) and idle CPU
(0.0 %) are M4's; the other scrolls run at 62 fps in both.

- **Memory**: 1–4 MiB less RSS, the floor's included: `roquette.ui.window`
  no longer imports the cover code and Pillow; Covers does, when it's
  shown.
- **Startup**: within the runs' spread, if anything sooner.
- **Ten times the tracks, ten times as fast**: slower with the rows
  read on the event loop, which shows why: the reader left rows empty.
  The scroll's notes count them (rows shown empty, M5), from single
  runs of the 10× scroll each way:

  | renderer | text read | fps median / min | rows read | shown empty |
  |---|---|---|---|---|
  | software | right away | 61 / 55, 62 / 57 | 67,684 | 0 |
  | software | through the reader | 62 / 51, 62 / 61 | 84,180, 80,208 | 20,458, 13,382 |
  | femtovg | right away | 55 / 46, 52 / 42, 49 / 39 | 67,684 | 0 |
  | femtovg | through the reader | 58 / 53, 53 / 44, 59 / 48 | 96,270–100,111 | 41,033–53,375 |

  Through the reader, up to half the rows went by empty and were drawn
  again once their text came; read on the event loop, every row has its
  text, once. The reads themselves take 0.1 ms per block of 32 rows (a
  few percent of a core at this speed); drawing the text M4 didn't draw
  is what llvmpipe pays for. On the desktop, where M1 found the GIL's
  hand-overs, not the drawing, to cost the frames, it's still to be
  measured; at the normal speed nothing changes here.

`SCENARIOS=playing just measure femtovg` on the test library with
40-second FLAC files (`tests/playable.py`, `PLAY_QUERY=album:Wall`,
`AUDIO_SINK="fakesink sync=true"`; no sound card), twice each:

| what | M4 | M5 |
|---|---|---|
| CPU %, shown / hidden | 2.1, 2.1 / 2.0, 2.2 | 1.8, 2.0 / 2.0, 1.9 |
| wake-ups/s all threads, shown | 77.9, 75.5 | 79.5, 77.9 |
| wake-ups/s main thread, shown / hidden | 12.5, 11.8 / 11.7, 12.4 | 9.8, 9.2 / 9.4, 9.5 |
| RSS MiB, shown | 246.9, 241.1 | 252.6, 241.9 |
| threads | 23 | 23 |

- The main thread wakes about 2.5 times a second less, likely S1's
  slider's animation, which the seek bar doesn't have.
- No thread was added: the cover of the playing release is decoded on
  the worker that loaded GStreamer.

## A start that fails (2026-12-23)

Started from the desktop, nobody sees stderr: a missing beets library
opened the window and closed it again, a wrong setting did nothing at
all. The error is still printed, and now also shown until it's closed,
with a Quit button (the exit status stays 1):

- **The beets config or a setting**: in a small window of its own
  (`error_window.slint`), with the software renderer, as the renderer's
  setting may be what's wrong.
- **The library, or GStreamer and the output**: over the main window's
  contents, as it's there already (`startup_error.slint`, shared).

A failed Roquette gives up its socket (0012), so the next start is one
of its own rather than bringing the old error to the front. Without a
display, and in measured runs, it ends at once as before. An error in
`--play`'s query is only printed: it's typed in a terminal.

## The About dialog (2026-12-24)

"About Roquette" at the bottom of navigation, as there's no menu bar,
opens it (`about.slint`) over the main window's contents: the version,
the licence, a link to the repository, and the versions of beets,
GStreamer, Slint and Python, which can be copied into a bug report.

- **Slint's `AboutSlint`** is in it: the royalty-free licence asks for it
  in an about dialog "accessible from the top level menu", or for a
  badge on a web page ("Licensing" in the plan).
- **An element of the main window**, not a window of its own: it only
  exists while it's open.
- **The keyboard focus stays in it**: Slint has no modal elements, so it
  handles Tab itself, for the three elements that take the focus.
  Escape, Close and a click beside it close it, and the focus goes back
  to the entry.

## Consequences and open issues

- **Nothing reads the context yet**: the first module that follows it
  comes with phase 5 (Details, Lyrics), or the tree's selection (M6).
  Pinning has no UI.
- **The frame rate of the main-thread reads** is to be measured on the
  desktop (`just measure`'s scroll scenario on the dev library); the
  container's Xvfb and llvmpipe don't show what the GIL's hand-overs
  cost there.
- **The position ticks while the window is minimised**: Slint's Python
  API doesn't say whether the window is visible (as M4 found for
  maximised); the ticks change the text once a second, and Slint draws
  nothing for a window that isn't shown.
- **Keyboard shortcuts** for the transport: Space plays and pauses since
  2026-12-25, wherever the focus is, unless what has it takes the key (the
  search field). The others aren't there yet; MPRIS (M8) brings the media
  keys.
- **The cover of the playing track** is read from beets' `artpath` like
  the grid's, through the shared thumbnail cache.
- **Not tried on the desktop**: the dev library, the listening test of
  "now playing waits", the volume above 100 % through PipeWire, the
  menus with a window manager.
