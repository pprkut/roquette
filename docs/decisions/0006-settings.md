<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0006 — Settings and state (M4)

**Status:** proposed (2026-11-28).

## Context

M4 makes roquette's settings the `roquette:` section of the beets config
(`docs/PLAN.md`, M4): defaults from the beets plugin, checked; the Slint
renderer read before Slint is imported; the audio output and its buffer
sizes; the ReplayGain mode, source and pre-amp (+4 dB by default); the
side of the live playlist. And the UI state file, which keeps the volume
(100 % the first time) and what M3 left to it, repeat and shuffle
(`docs/decisions/0005-live-playlist.md`, "Consequences").

M4 was built in a cloud session, without the dev library, music or a
sound card; the window was checked under Xvfb on the fake library
(`just fake-library`), with snapshots of it.

## What was built

- **`beetsplug/roquette.py`**: the defaults of the new settings, in
  `DEFAULTS`, next to `library.writable`, `rating_tag` and
  `beets_plugins`.
- **`roquette/settings/`**: `read_settings()` reads and checks the
  section into frozen dataclasses (`Settings`: `ui`, `audio`,
  `replaygain`); `unknown_settings()` lists the names it doesn't have.
- **`roquette/settings/state.py`**: the UI state (`UiState`) and its
  file, `$XDG_STATE_HOME/roquette/state.json`.
- **`roquette/saving.py`**: what M3's live playlist file did, written a
  little after a change on a thread of its own, for any file
  (`LaterFile`), on one thread for both files (`StateThread`).
- **`roquette/app.py`**: the config read at the start, the command
  line's options over it, the settings handed to the engine, the live
  playlist and the window.
- **The window**: the state applied and kept; the live playlist on
  either side.
- **`roquette --list-outputs`** prints each output as the setting's
  line too, in YAML's single quotes.

## Decisions

### The settings

```yaml
roquette:
  ui:
    renderer: femtovg       # femtovg, software, skia, skia-software
    playlist_side: left     # left, right
  audio:
    output:                 # a sink description; none: autoaudiosink's choice
    buffer: 400             # ms
    latency: 100            # ms
  replaygain:
    mode: auto              # auto, track, album, off
    source: beets           # beets, tags
    preamp: 4.0             # dB
```

- **Grouped** by what they're for, as beets' plugins group theirs, so
  the section has room for the modules' settings later; names in
  `snake_case`, as beets has them.
- **Checked once, at the start**, all of them, before the window is
  made. A value roquette can't use stops it with the setting's name and
  what's wrong (confuse's message where its templates check, the same
  form where roquette's do: numbers that are finite, durations above
  0, the latency no larger than the buffer). Falling back to the
  default instead would play at an output or a gain the user didn't
  ask for, and nothing would say why.
- **Names the section doesn't have are reported** (`roquette: unknown
  setting roquette.replaygain.pre_amp ignored`), before the settings
  are checked: a typo may be why one has its default.
- **YAML 1.1's `off`**: beets reads YAML 1.1, where an unquoted `off`
  (and `no`) is false. `replaygain.mode: off` is taken for "off" rather
  than refused.
- **The output** is a sink description as M2 has them
  (`docs/decisions/0004-playback-engine.md`): what `--list-outputs`
  prints, now with a line ready for the config. An empty one is none.
  It's checked when GStreamer makes the sink, after the window is
  shown, as before.
- **The pre-amp is +4 dB**, as the plan has it: the library's values are
  for beets' 89 dB reference, which plays far quieter than other
  sources. The peaks limit about 1,030 of 11,828 tracks then, which
  play quieter than the rest (the limiter is in the backlog).

### Read before Slint, on the main thread

The renderer is chosen by `SLINT_BACKEND`, which has to be set before
Slint is imported, so the config is read first, on the main thread:
`read_config` (the library's part) and `read_settings`. M1 read it on
the reader thread while the window was shown. beets was imported before
the window either way (the library layer's imports); what's new on the
way to the window is reading and checking the YAML, about 6 ms on the
fake library's config (see "Measurements"). The library service now
gets the config read (`LibraryService(inbox, config)`) and only loads
the plugins and opens the library on its reader; reading the config
twice would also have been a race on beets' global `config`.

`SLINT_BACKEND` set in the environment still wins over the setting:
`scripts/measure.sh` picks the renderer of each variant that way.
`--measure` notes the backend used.

### The command line sets a setting for one run

`--audio-sink`, `--audio-buffer`, `--audio-latency`, `--replaygain`,
`--replaygain-source` and `--preamp` default to the setting now and set
it for the run only; `--help` names the setting of each. Their checks
are the settings' (the latency against the buffer wherever each comes
from). `--audio-sink ''` is autoaudiosink's choice, whatever the
setting. Another config file over the user's (`--beets-config`, like
`beet -c`) sets any of them too.

### The UI state file

`$XDG_STATE_HOME/roquette/state.json`, beside the live playlist:

```json
{
  "volume": 1.0,
  "repeat": "off",
  "shuffle": "off",
  "module": "tracks",
  "window_width": 1280.0,
  "window_height": 800.0,
  "navigation_width": 160.0,
  "playlist_width": 340.0
}
```

- **JSON**, not YAML or another section of the beets config: it isn't a
  setting, nobody edits it, and roquette writes it, which it doesn't do
  to the beets config (a settings dialog would have to keep the
  comments, `docs/PLAN.md`, M4). `json` is in the standard library;
  importing it takes about 1.3 ms (in the container).
- **Read at the start**, on the main thread before the window is made
  (a few hundred bytes); **written a little after a change** (2 s,
  changes in a row once) on the thread the live playlist's file is
  written on, and when roquette closes, atomically. A change that
  leaves it as it was read or last written isn't written: the window
  reports its size when it's shown, which would otherwise write the
  file at every start.
- **A value that can't be used is the default**, with a warning; the
  rest of the file counts. An unreadable file gives the defaults and is
  written over: it holds nothing that can't be had again by resizing a
  pane (unlike the live playlist, which isn't written over).
- **The volume is a linear factor**, 1.0 the first time: the stream's
  level, not S2's 80 on the slider's cubic curve (another −5.8 dB).
  Kept as the factor rather than the slider's position, so that M5's
  new volume control can read it whatever its scale. Until then the
  slider ends at 100 %, and a factor above 1.0 starts as 1.0.
- **Repeat and shuffle** are the live playlist's, kept when they change
  (its `on_changed` reports modes too). `--repeat`, `--shuffle` and
  `--module` set them as a change in the window would, so they're kept
  for the next start too; they stand in for the transport bar's
  controls (M5).
- **The layout**: the module shown, the sizes of the panes and of the
  window. Slint calls `layout-changed` when a splitter or the window's
  size moves them; the window's size is read through `window-width`
  and `window-height`, and given back as its preferred size at the
  next start. A size of 0 (not shown yet, or minimised) keeps the one
  before.

### The side of the live playlist

`ui.playlist_side` puts the live playlist on the left (the default) or
the right, navigation on the other side. Slint can't reorder a layout's
children, so `main_window.slint` has the pane and navigation each in
two places with opposite conditions (`if root.playlist-left: …`), and
only one of each is made. The window sets `playlist-left` before it's
shown, from the setting read at the start.

The plan asks that "a changed value says so", as it takes effect after a
restart. With the settings edited by hand and read at the start, a
change is only ever seen at a start, where it takes effect. Saying so
belongs to the settings dialog (backlog), the first thing that can
change it while roquette runs.

### One thread for the state files

The live playlist's file (M3) and the UI state's are written the same
way, so `roquette.saving` has it once: `LaterFile` (a file written a
little after `changed(value)`, from `snapshot(value)` taken on the event
loop), on a `StateThread` the window owns and both files share, so M4
adds no thread. Closing a file waits for its write on the way, then
writes what changed since, as before.

## Measurements

`SCENARIOS="startup idle" just measure femtovg software` under Xvfb on
the fake library, M3 (`master`, 7b125d3) and M4, one after the other in
the same container (startup the median of 5 runs, in ms from starting
`python3`; idle after 5 s, for 30 s):

| variant | what | window created | library loaded | RSS MiB | PSS MiB | threads | CPU % |
|---|---|---|---|---|---|---|---|
| femtovg | M3 | 236.9 | 356.0 | 235.3 | 212.5 | 17 | 0.0 |
| femtovg | M4 | 236.9 | 338.0 | 233.1 | 210.3 | 17 | 0.0 |
| femtovg | M3, 10× | 250.1 | 371.1 | 237.2 | 214.3 | 17 | 0.0 |
| femtovg | M4, 10× | 246.7 | 346.9 | 235.2 | 212.3 | 17 | 0.0 |
| software | M3 | 247.1 | 343.7 | 117.1 | 111.9 | 8 | 0.0 |
| software | M4 | 242.2 | 314.9 | 117.5 | 112.3 | 8 | 0.0 |
| software | M3, 10× | 226.1 | 315.3 | 119.0 | 113.7 | 8 | 0.0 |
| software | M4, 10× | 239.6 | 313.0 | 119.2 | 113.9 | 8 | 0.0 |

(The floors: 182.0 / 182.1 MiB RSS with FemtoVG, 85.7 / 85.8 with the
software renderer.)

- Memory, threads and idle CPU are M3's within the runs' spread. The
  state file adds no thread: it's written on the live playlist's.
- The window is created when it was here, but not on the desktop (see
  below): the config is read before it now, and the container's runs
  are too spread to show that. The library is loaded up to 30 ms
  sooner, as its reader no longer reads the config first.
- The playing scenario needs the dev library's music, on the desktop.

On the desktop (i7-1185G7, Xvfb with llvmpipe), after the fixes of the
review (327d653): `SCENARIOS=startup just measure femtovg` on the fake
library, eight times, M3 and M4 in turns (M3, M4, M4, M3, …), with the
load at 0.6–1.0 throughout (each the median of 20 runs, in ms from
starting `python3`):

| mark | M3 | M4 | |
|---|---|---|---|
| imports done | 167.2 | 182.1 | +14.9 |
| window created | 324.1 | 338.1 | +14.0 |
| window created, 10× | 324.9 | 339.8 | +14.9 |
| library opened | 396.8 | 341.6 | −55.2 |
| library loaded | 407.5 | 411.4 | +3.9 |
| the floor's window created | 227.8 | 231.4 | +3.6 |

- Each M4 round was slower to create the window than each M3 round.
  The 14 ms are reading the beets config before Slint (`app.read_settings`),
  10–14 ms in a new process: nearly all of it confuse parsing beets'
  default config with PyYAML's parser in Python. (The 6 ms measured
  before were the median of 20 reads in one process, where only the
  first is cold.)
- M3 read the same config later, as the library's reader opened, so the
  library is opened 55 ms sooner and loaded when it was: the work has
  moved before the window, as the renderer is a setting, not added. It
  stays so; the window can only be made before the config is read by
  not reading the renderer from it.
- A first run of all of `SCENARIOS="startup idle"` with both renderers
  on the desktop had memory, threads and idle CPU at M3's again (RSS
  239.7 / 240.9 MiB with FemtoVG, 135.2 / 135.1 with the software
  renderer, M4 / M3).
  M4 doesn't change the engine; the +4 dB pre-amp only changes the
  factor of the `volume` element.

## Consequences

- **M5**: the volume control reads and keeps `UiState.volume` (above
  1.0 too); the transport bar's repeat and shuffle controls are kept
  through the live playlist's `on_changed`, as the options are now.
- **M13/M14**: the playlists' and scrobbling's settings go into the
  section the same way (defaults in the plugin, checked in
  `read_settings`); secrets don't (`docs/PLAN.md`, "What lives where").
- **Backlog, the settings dialog**: writing the beets config keeping
  its comments, and saying that a change of the renderer or the side
  takes effect at the next start.
- Open issues:
  - The window's maximised state isn't kept: Slint's Python API doesn't
    report it, and a maximised window's size is kept as its size.
  - The track table's columns don't fit a window narrower than about
    1100 px; its header covered the pane beside it, which the module's
    area now clips (M5/M6).
  - The output is checked only when GStreamer makes its sink, after the
    window is shown; a description GStreamer can't parse is reported
    there, as in M2.
