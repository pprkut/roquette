<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0002 — Playback: playbin3, ReplayGain from beets (spike S2)

**Status:** accepted (2026-11-04). M2 built on it:
`docs/decisions/0004-playback-engine.md`, which takes up the consequences
and open issues below.

## Context

`docs/PLAN.md` asks S2 for a minimal engine on `playbin3` under S1's event
loop: a list of files played gapless, ReplayGain from the files' tags and
from the beets database (track and album), seek, position updates and
output through PipeWire, with an automated check that a transition has no
gap and that the gain changes at the right sample. It decides the
ReplayGain source and mechanism, and the engine's threading model.

## What was built

- **The engine** (`roquette/playback/engine.py`): plays a list of
  sources gapless; pause, resume, stop, skip, seek, position, volume;
  reports the source that became audible, state changes, the end and
  errors. A source is a path, ReplayGain values (from beets, or none to
  use the file's tags), a mode (track, album, off) and a length
  (`roquette/playback/source.py`). The gain arithmetic is plain Python
  (`roquette/playback/gain.py`): album mode falls back to the track's
  values and the other way round, a pre-amp is added, a fallback gain
  applies without values, and the peak lowers a gain that would clip.
- **Stand-ins for later milestones**: `load_playables()` and `query_ids()`
  in `roquette/library/index.py` read paths and `rg_*` fields with one
  narrow query (M1); `roquette/queue/replaygain.py` picks album gain for a
  track played next to another of its release, track gain otherwise (M3).
- **The window plays**: a double click (or Return) on a track plays its
  release from that track, on a cover the release. Dragging and the
  context menu still add to the placeholder playlist pane. The transport
  bar drives the engine: play/pause, previous (back to the start after
  3 s), next, seek, volume (on a cubic curve), and the position.
- **Options** until M4's settings: `--play QUERY` (a beets query, played
  once the library is loaded), `--audio-sink`, `--replaygain
  auto|track|album|off`, `--replaygain-source beets|tags`, `--preamp`.
- **`just measure`** measures playing (`PLAY_QUERY`, `PLAY_SECS`,
  `AUDIO_SINK`), with the window shown and minimised (needs `xdotool`),
  and samples wake-ups for every run of it: the context switches of all
  threads and of the main thread. `SCENARIOS` picks the measurements.
- **The automated check** (`tests/test_playback.py`): generated FLAC files
  of pseudo-random samples with odd lengths and ReplayGain tags that
  differ from the "database" values are played through the engine into an
  `appsink` as fast as it takes them. The output must be every input
  sample in order, times its file's gain, within 10⁻⁶: a missing or
  repeated frame, or a gain a sample early or late, fails it. It runs for
  database track and album gain, tags, a mix of both, off, pre-amp and
  fallback, clipping prevention, the same file twice in a row, a file
  name that needs escaping, a seek, and a missing file. It runs in CI and
  takes about a second.

## Findings

### Gapless

- **`about-to-finish` and a new URI is enough.** Every check gave
  exactly as many samples out as went in, at every transition.
- `about-to-finish` comes **early**: once the current file has been read,
  which is seconds before its end (after 1 s of a 3 s file). The next file
  must be known then. If the queue changes after that, the file already
  queued plays next unless the engine switches with a flush (M2/M3).
- The bus's STREAM_START message is posted when the new stream reaches
  the sink, which is when it becomes audible, give or take the sink's
  buffer. The position restarts at 0 there. Its group id is the one the
  stream-start event had, which is how the engine knows which source
  started (see below).
- Seeking in a track after the next one was queued keeps the next one
  queued.
- **An error in the next file cuts the current one short.** The next
  file is opened at `about-to-finish`, so a missing or unreadable one
  fails seconds before the current track ends; stopping then lost the
  last 2 s of a 3 s track in real time. The error names the right file
  (the failing `filesrc`'s location, or a `urisourcebin`'s URI). Not
  stopping lets the current track play to its end, but then no EOS
  comes: the pipeline waits for the stream that failed. M2 skips the
  file instead.

### ReplayGain

- **`rgvolume` reading the tags** changes the gain at the right sample,
  but it negotiates the decoder's integer format (S16 for 16-bit FLAC) and
  then multiplies in fixed point, without dither: up to 4.4 LSB off at
  −3 dB (exact for −6 dB, a factor of ½). Forcing 32-bit floats in front
  of it makes it exact. Its album mode is one property for the whole
  pipeline, though: choosing album or track gain per track, as the plan's
  "auto" mode does, would need a probe at each transition anyway.
- **The beets database as the source works sample-exactly**: a `volume`
  element after a conversion to 32-bit floats, and a pad probe on it that
  sets its factor when a stream starts, before the stream's first sample
  reaches it.
- **Which file a stream is**: the stream-id at the filter starts with the
  SHA-256 of the URI the file was opened with (GStreamer's
  `gst_pad_create_stream_id()` for sources that are URI handlers);
  containers append `/<n>`. Checked with FLAC, MP3, Ogg Vorbis, Opus and
  M4A, and a name with spaces, `'`, `#`, `%`, `&`, brackets and non-ASCII
  letters (the URI is made with `Gst.filename_to_uri()`, as `filesrc`
  makes it). The same file twice in a row is told apart by the order the
  URIs were set in.
- **The files' tags as a fallback** for tracks beets has no values for:
  they come before the first sample in the formats tried (stream headers).
  A one-shot buffer probe closes that window, so the gain never changes
  in the middle of a track; a file whose tags came later would keep the
  fallback gain.
- **Clipping prevention through the peaks** (`gain ≤ 1 / peak`), not
  `rglimiter`: that one limits with a soft knee from −6 dBFS, so it
  changes loud passages that wouldn't clip.
- **Tags are dropped** at the filter once read: roquette takes metadata
  from beets, and the sink posts every tag event as a bus message — about
  one a second for FLAC (bitrate updates), more for MP3 and Vorbis.
  Playing 20 s of FLAC woke the event loop 1.35 times a second instead of
  1.95.

### Threads

- **No GLib main loop**: the bus's file descriptor (`Gst.Bus.get_pollfd()`)
  is watched with `add_reader` on the asyncio loop that Slint runs, and
  messages are popped there. The engine's callbacks therefore run on the
  event loop's thread and can update the window directly.
- **Python on streaming threads**: `about-to-finish` once per track, the
  gain probe once per event (stream-start, caps, segment, tags: about one
  a second for FLAC), the one-shot buffer probe once per stream that waits
  for its tags. Never once per buffer. Each takes the GIL, which a busy
  event loop gives up within the interpreter's switch interval (5 ms),
  far less than the sink's buffer. PyGObject makes a new thread state for
  each such call, which is cheap.
- **The lock** shared with the streaming threads is never held while the
  pipeline changes state: going to READY waits for the streaming threads,
  which may be waiting for the lock.
- **No GIL while playbin3 may wait** (found after M3): `element-setup`,
  which sets the sink's sizes (0004), is Python on the streaming threads
  too, once per element playbin3 adds, and decodebin3 and playsink emit
  it with their locks held. PyGObject's `set_property` holds the GIL
  while GStreamer runs, so setting playbin3's `uri` or `volume` could
  wait for such a lock while that thread waited for the GIL: a deadlock,
  most often under load. They're set with `gst_util_set_object_arg`
  instead, a function from the introspection data, which PyGObject calls
  without the GIL (as it does `set_state`). The GIL used to keep orders
  the engine relied on, which it now doesn't count on: the error of a
  file queued after the audible one may come after the audible one's
  end (errors waiting on the bus are handled before what follows
  starts); parsebin may drop the parser's error that says why a file
  isn't audio (parsebin's own general error then counts as
  unsupported); and a short first file may end before the next one,
  left by `about-to-finish` until the pipeline started, was taken (it
  starts after the end).

### Wake-ups and the position display

In the container (see "Measurements"), the main thread doesn't wake up
while idle, as in S1, nor while playing without the position display;
the bus's few messages don't show. The position display is what wakes
it:

- Every change to the transport bar renders two to three frames with the
  software renderer, even when only the time's text changes (the later
  frames have nothing dirty), and each frame wakes the main thread two to
  three times.
- Updating four times a second cost 17.8 wake-ups a second. The display
  now updates once a second, just after each whole second of the track,
  when the text changes anyway: **9.2 a second**, and 1.3 % CPU in all
  while playing instead of 2.5 %.
- **A hidden window can't be detected from Python**: slint 1.18.1b1's
  Python API has no property or callback for being minimised or occluded,
  and an unmapped window under Xvfb went on rendering three frames a
  second. Until it can, the display keeps updating while hidden, against
  the budget's "none while the window is hidden or minimised" (M5).
- GStreamer's own threads (two `multiqueue`s, the parser, the sink's
  queue) wake about ten times a second each: FLAC frames are 4,096
  samples, 93 ms. Larger buffers would wake them less (M2).

### Typing

`pygobject-stubs` (2.20.0, LGPL-2.1) would type the GStreamer calls. On
the engine and its test it reports 21 errors: properties of plugins
(`playbin3.props.uri`), which it can't know, and `Optional` results that
need checks. It would have caught a misnamed method
(`ElementFactory.get_klass()`) that only showed at run time.

## Measurements

In the cloud container under Xvfb (scale 1, llvmpipe for OpenGL), with a
generated library and `AUDIO_SINK="fakesink sync=true"` (no sound card),
playing a FLAC album at 44.1 kHz: Intel Xeon @ 2.80 GHz (2 cores),
Ubuntu 24.04, GStreamer 1.24.2, Python 3.13.18, slint 1.18.1b1, beets
2.14.1. Idle: 20 s; playing: 30 s after 5 s settling.

| renderer | what | CPU % | wake-ups/s (all / main) | RSS MiB | PSS MiB | threads |
|---|---|---|---|---|---|---|
| software | window, idle | 0.0 | – | 110.7 | 105.3 | 6 |
| software | window, playing | 1.3 | 43.9 / 9.5 | 116.3 | 110.9 | 14 |
| femtovg | window, idle | 0.0 | – | 227.0 | 202.8 | 11 |
| femtovg | window, playing | 3.2 | 63.4 / 16.6 | 235.5 | 211.2 | 19 |

Playing adds about 6–9 MiB RSS and eight threads (GStreamer's). FemtoVG on
llvmpipe renders on the CPU, so its frames cost more here than on the
desktop's GPU. "Minimised" couldn't be measured: Xvfb has no window
manager to minimise to.

### On the desktop

`just measure` at 09820cd, 2026-10-31: i7-1185G7, Iris Xe (Mesa), KDE on
X11, Linux 7.2.12, GStreamer 1.28.8, Python 3.12.14, slint 1.18.1b1,
beets 2.14.1; the dev library (11,849 tracks). `PLAY_QUERY="Din Din"`
(164 tracks, FLAC), 30 s after 5 s settling; autoaudiosink picked
**pulsesink** (through pipewire-pulse). The first run measured the
window shown only (`xdotool` wasn't installed).

| renderer | what | CPU % | wake-ups/s (all / main) | RSS MiB | PSS MiB | threads |
|---|---|---|---|---|---|---|
| femtovg | window, idle | 0.0 | – | 201.4 | 168.5 | 12 |
| femtovg | window, playing | 3.9 | 180.6 / 12.1 | 220.0 | 183.1 | 20 |
| software | window, idle | 0.0 | – | 152.3 | 122.4 | 8 |
| software | window, playing | 2.8 | 173.2 / 7.3 | 169.1 | 135.8 | 16 |
| skia | window, idle | 0.0 | – | 206.2 | 172.1 | 12 |
| skia | window, playing | 4.3 | 177.3 / 11.7 | 224.5 | 186.4 | 20 |

Minimised, at 63becfa on 2026-11-04 (the same machine and query;
`measure.sh` before 63becfa didn't really minimise the window), FemtoVG
only, two runs each:

| what | CPU % | wake-ups/s (all / main) | RSS MiB | PSS MiB |
|---|---|---|---|---|
| window shown | 2.1, 3.3 | 185.1 / 15.1, 180.6 / 11.4 | 219.4, 219.5 | 183.8, 184.0 |
| window minimised | 2.6, 2.4 | 201.1 / 15.2, 182.2 / 12.1 | 219.6, 219.1 | 183.9, 183.7 |

- **Minimised makes no difference**: the main thread wakes as often as
  with the window shown, as expected while the position display can't
  tell the window is hidden (see "Wake-ups and the position display",
  M5). The CPU differs more between runs (2.1 to 3.9 % shown) than
  between shown and minimised; within a run, the per-second samples
  spread by about 0.7 %.
With `AUDIO_SINK=pipewiresink` (bd329cb, 2026-11-04, one run each):

| what | CPU % | wake-ups/s (all / main) | RSS MiB | PSS MiB | threads |
|---|---|---|---|---|---|
| window shown | 3.1 | 143.1 / 12.6 | 222.1 | 185.4 | 21 |
| window minimised | 2.7 | 142.2 / 12.1 | 222.4 | 185.7 | 21 |

- **pipewiresink wakes about 40 times a second less** than pulsesink
  (142 against 180–200, all threads), for the same CPU within the runs'
  spread, about 3 MiB more and one more thread. The sink is part of the
  difference to the container, not all of it.
- **Memory**: playing adds 17–19 MiB RSS, 13–15 MiB PSS, about 11 MiB
  of it mapped files (the PulseAudio client and GStreamer's plugins), and
  eight threads. More than in the container (6–9 MiB), which had no
  audio client.
- **The main thread** wakes 12 times a second with FemtoVG, 7 with the
  software renderer: the position display, as in the container (16.6
  and 9.5 there). FemtoVG's frames wake it more than the software
  renderer's.
- **All threads: about 175–180 wake-ups a second**, against 44–63 with
  `fakesink` in the container, whatever the renderer. Part of it is the
  sink (pulsesink's ring buffer is in segments of `latency-time`, 10 ms
  by default; pipewiresink wakes about 40 times a second less, see
  above). The rest isn't broken down per thread yet, and the container
  ran on another machine; M2 sets the sink's buffer and latency times
  and chooses the sink.
- **CPU: 2–4 % of a core** with FemtoVG (3.9 % in the run next to the
  others), 2.8 % with the software renderer, against the plan's "well under 1 %" for decoding FLAC. The
  share of the display isn't measured separately here; the renderers'
  difference (about 1 %) is the part that is rendering for certain.
- **ReplayGain in the dev library**: 21 items (one release, Disturbed's
  *Ten Thousand Fists*) have no `rg_*` values in beets, and no tags
  either: they play at the fallback gain.

## Listening test

Releases known to be gapless played through on the desktop with
`just run --play 'album:…'` in `--replaygain auto` (album gain): no
gaps, clicks or gain jumps heard at the transitions.

## Decision

- **ReplayGain source: the beets database**, so a `beet replaygain` run is
  followed without depending on file tags. Files beets has no values for
  use their own tags; `--replaygain-source tags` uses the tags for all.
- **Mechanism: a `volume` element on 32-bit floats** in `playbin3`'s audio
  filter, set by a pad probe when a stream starts, the stream identified
  by the hash of its URI. Not `rgvolume`, and no `rglimiter`: the peak
  limits the gain. The mode (track, album, off) is chosen per track by
  whoever queues it.
- **Threading**: the control methods and callbacks on the event loop's
  thread; the bus read on the asyncio loop through its file descriptor;
  on streaming threads, only `about-to-finish` (setting the next URI from
  what the queue resolved ahead) and probes on events, never on buffers.
- **The position display** updates once a second while playing, and not
  at all while paused or stopped.

## Consequences

- M2 hardens this engine: the state machine, errors (skip a missing or
  unreadable file and report it, instead of stopping; when it's the next
  file, the current track plays to its end first), output device
  selection, a switch with a flush when the queue changes after
  `about-to-finish`, buffer sizes for fewer wake-ups, and
  `pygobject-stubs` with checks or casts where they need them.
- M3's queue gives the engine the next source synchronously, from a
  streaming thread, without the event loop (the engine's list is S2's
  stand-in), and decides the mode per track.
- M5: hidden windows (ask Slint for a visibility or occlusion property in
  Python), and why a change renders two to three frames.
- The plan's "Playing" budget stays as the goal, with the desktop's
  numbers next to it: about 3 % CPU and 12 main-thread wake-ups a second
  with FemtoVG, the same minimised. M2 (sink and buffers) and M5 (the
  display while hidden, the frames per change) work towards it.
- Open issues:
  - A flushing seek while the next file is already past the filter but
    not yet audible (the sink's buffer, a fraction of a second at the end
    of a track) would keep the next file's gain for the rest of the
    current one. Not seen; M2 can restore the audible source's gain on
    flush.
  - The hash of the URI as stream-id is how GStreamer makes stream-ids
    for URI handlers, not a documented guarantee. If it changes, the
    engine falls back to the order the URIs were set in and warns.
  - R128 gains (`r128_*`, Opus) aren't used; the library has no Opus.
  - autoaudiosink picks pulsesink on the desktop; pipewiresink wakes
    less, for the same CPU. Its latency isn't measured (M2).
