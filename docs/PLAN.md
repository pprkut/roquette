<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# roquette — implementation plan

A music player for obsessive-compulsive music geeks, built on top of a
[beets](https://beets.io/) library. beets stays the tool that manages the
music *and* everything roquette knows about it; roquette plays the music
and makes everything beets (and the MetaBrainz universe behind it) knows
visible and explorable.

This plan restarts the project. The 2017 code (PyQt5, QtQuick Controls 1,
beets 1.x) no longer runs: PyQt5 and QtQuick Controls 1 are gone from Qt 6,
and beets 2.x removed `FixedFieldSort`. What carries over is the idea and
the collection grouping (album artist → release by `album_id` → medium →
track), not the code.

## Goals

- **Don't reinvent beets.** roquette has no database of its own. Ratings
  and play statistics are beets fields, playlists are M3U files the beets
  `playlist` plugin understands, smart playlists are beets queries,
  settings are a section of the beets config. Where a beets plugin already
  does something (importing listening history, writing tags), roquette
  relies on it instead of duplicating it.
- **Follow beets, never second-guess it.** Releases are beets albums
  (`album_id`), so an album and a single with the same name stay apart.
  Singletons, compilations, multi-disc releases, disambiguations and
  `albumtype` are shown the way beets has them. Searching uses the beets
  query language.
- **Recordings, not just files.** Tracks group by MusicBrainz recording
  everywhere (see "Recording versions").
- **Correct playback.** Gapless, ReplayGain (track and album mode), no
  glitches when the library is busy.
- **As little RAM and CPU as possible.** Like ren, roquette is meant to
  run all day. Paused, it uses no CPU; playing, it costs little more than
  decoding the audio; memory doesn't grow with uptime or with how much of
  the library has been browsed. Covers, external data and several views
  of a large library make this harder, so it's designed in from the start
  (see "Performance") and measured at every milestone, not fixed at the
  end. Python, the price of using beets in-process, has a higher baseline
  than ren's Rust; S1 measures that baseline and sets the budgets.
- **A modular main view.** Every way of looking at the music is a module;
  adding a new one doesn't touch the others. "Whatever you want to see about
  your music, there is a way to see it."
- **Local only.** roquette talks to one beets library and plays local files.
  How the files get onto a machine (e.g. synced through Nextcloud) is not
  roquette's concern.

## Development data: read-only rule

The live beets library (`~/data/beets.blb`, config in `~/.config/beets/`)
and the music files (`/mnt/media/Music`) are **read-only** for development:

- Development runs against a **copy**: `just dev-library` (M0) copies the
  beets config directory and database into `dev/` (gitignored) and points
  the copied config's `library:` (and the `playlist` plugin's
  `playlist_dir`) at copies. roquette is started with `BEETSDIR=dev/beets`,
  the beets mechanism for picking the config directory. Every `beet`
  command run during development uses the same variable.
- The music files are read, never written. roquette writes no file tags at
  all; tests that need files use generated ones in a temporary directory.
- roquette refuses to write to a beets library unless its settings say
  `roquette.library.writable: yes`. The default is read-only, so a
  development build pointed at the live config by accident can't change
  anything. Only the `dev/` copy enables writing.
- Scrobbling is off unless configured, and the development config never
  holds real ListenBrainz/Last.fm credentials (see M14).

## Technology choices

Initial picks, validated by the spikes in phase 1; pivots are recorded in
`docs/decisions/`.

| Concern        | Choice | Why |
|----------------|--------|-----|
| Language       | **Python ≥ 3.12** | beets is a Python library. Its query parser, flexible attributes and their types, path templates, config and plugin system are only available in-process. |
| beets access   | **beets 2.x as a library** (`beets.library.Library`, `beets.config`, plugins loaded from the user's config) | No re-implementation of the query language; the library copy and the live one are the same code path. |
| beets plugin   | **`beetsplug/roquette.py`**, shipped with roquette | Declares the types of the fields roquette writes (so `beet ls play_count:10..` works without roquette running), maps the `FMPS_RATING` tag to a field, and holds the `roquette:` config defaults. Enabled by adding `roquette` to `plugins:`. |
| UI toolkit     | **Slint**, Python bindings (`slint` on PyPI, beta, 1.18.1b1) | Known from ren; light and fast; custom-drawn UI suits the module layout and the recording dropdowns better than stock desktop widgets; ren's components (tree, table, splitter, tab bar, theme, icons) can be reused. The event loop is an asyncio loop. Beta status is the main risk, hence S1. |
| UI fallback    | **PySide6 + Qt Quick (QML)** | If S1 fails: mature, LGPL, Qt 6 has a `TreeView` again; heavier. Qt Widgets is not considered: the emby-like browse and the multi-line playlist are custom-drawn either way. No GTK. |
| Playback       | **GStreamer `playbin3`** via PyGObject | Gapless through `about-to-finish`, ReplayGain via `rgvolume`/`rglimiter` or a `volume` element driven from beets' values, PipeWire/Pulse output, every format beets imports. The beets `replaygain` plugin already uses GStreamer here. |
| MPRIS          | **dbus-fast** (asyncio) | Media keys, Plasma's media controls; asyncio fits Slint's loop. |
| HTTP           | **urllib**, on a thread (decided in M14) | Scrobbling, later MusicBrainz and Wikipedia. aiohttp and httpx cost 10 to 13 MiB (`docs/decisions/0019-scrobbling.md`). |
| Settings       | The **`roquette:` section of the beets config** | One config file for beets and roquette, read through beets' own config layer (confuse), overridable the same way as any beets setting. |
| Secrets        | In the beets config where a beets plugin already keeps them (`listenbrainz.token`, `lastfm.api_key`); the Last.fm session key in the Secret Service via dbus-fast (`keyring` costs 17 MiB) | Follow beets' convention; the session key is created by roquette and has no beets equivalent. |
| Tooling        | `pyproject.toml`, ruff (lint + format), mypy, pytest, `just` | |

### What lives where

- **beets library** (flexible attributes on items): the rating, `play_count`,
  `skip_count`, `last_played`. The statistics fields use the names of the
  beets `mpdstats` plugin, so beets' ecosystem understands them. The
  rating is `fmps_rating` (float 0–1 in 0.1 steps, i.e. half stars): the
  same name and scale as the `FMPS_RATING` file tag, so syncing files to
  other players (e.g. on a phone) keeps the ratings, and already typed in
  the beets config. `rating` is taken: `mpdstats` uses it for a computed
  score. beets has no convention for ratings yet; if it gets one, roquette
  follows it. A track that isn't rated has no `fmps_rating`; 0.0 counts
  as not rated. Listening history comes from ListenBrainz
  and Last.fm, which have it anyway; beets' `listenbrainz` and `lastimport`
  plugins can import it.
- **beets config**: roquette's settings (`roquette:`), saved playlists
  through the `playlist` plugin's `playlist_dir`, smart playlists through
  the `smartplaylist` plugin's `playlists`.
- **Files outside beets**, all regenerable or small:
  - `$XDG_STATE_HOME/roquette/`: the UI state (`state.json`: the
    volume, repeat and shuffle, the window layout, the dynamic playlist's
    settings), the live playlist (an
    M3U8 file), the scrobble outboxes (listens not yet submitted, one JSON
    line each, a file for each service).
  - `$XDG_CACHE_HOME/roquette/`: responses from MusicBrainz, Wikidata,
    Wikipedia. Cover thumbnails use the shared freedesktop thumbnail cache
    (`$XDG_CACHE_HOME/thumbnails/`) instead of a private one.
- **Music files**: never written by roquette. The ratings in their
  `FMPS_RATING` tags (set by Amarok) are imported into beets once, with
  `scripts/import-ratings.py` (M9).
  Writing ratings back to the files is `beet write`'s job, through the
  field mapping in the roquette beets plugin, if you ever want it.

## UI concept

```
┌───────────────┬──────────────────────────────────┬──────────┐
│ Live playlist │                                  │ Nav      │
│               │   Main view: the active module   │          │
│ ▣ Album       │                                  │ Browse   │
│   Artist·Year │                                  │ Tree     │
│   1. Title ★★ │                                  │ Related  │
│   2. Title  ▾ │                                  │ Lyrics   │
│ ▣ Album       │                                  │ Wiki     │
│   …           │                                  │ Playlists│
│               │                                  │ Stats    │
├───────────────┴──────────────────────────────────┴──────────┤
│ ▣ Now playing · ⏮ ⏹ ⏯ ⏭ · ━━━━━━━●━━━━━━ 2:13 / 4:51 · 🔊  │
└─────────────────────────────────────────────────────────────┘
```

- **Transport bar** at the bottom: now playing (cover, title, artist,
  rating), play controls, seek bar, volume.
  - The controls include **Stop**, and later "stop after the current
    track" (see M3 for what they mean).
  - The **seek bar** is a component of its own with room to grow: it's
    meant to show the track's waveform eventually (see "Waveform"), so
    the layout gives it the height and width a waveform needs, rather
    than the space left over by everything else.
  - The **volume control** replaces a plain 0–100 slider: it goes above
    100% (the PipeWire/Pulse stream volume and MPRIS both allow it) and
    shows the ReplayGain applied to the playing track, e.g. the
    effective level, where the track would start to clip, the mode and
    whether the peak limited the gain. The exact UI was decided in M5
    (`docs/decisions/0007-main-window.md`).
- **Live playlist** on one side: the queue that is playing. Which side is a
  setting (M4); navigation is always opposite. The default is the
  playlist on the left, the main view in the middle and navigation on
  the right. A change of the side takes effect after a restart (Slint
  can't reorder a layout's children at run time), and the settings say
  so when it's changed.

### Waveform

The seek bar is meant to show the waveform of the playing track, the
progress moving along it. The idea is to keep the waveform in beets: a
beets plugin (the roquette plugin, or one of its own) computes it on
import, with a `beet` command for the existing library, and stores it as
a flexible attribute. Open, to be discussed before it's built:

- whether that is practical: a few KB per track in the beets database
  (tens of MB for the library), import time (decoding every file once,
  about 1–2 s of a core per track for FLAC), and the alternative of a
  regenerable cache in `$XDG_CACHE_HOME/roquette/`, computed when a track
  is queued;
- the resolution and format of the data;
- drawing: rendered once per track at the bar's size as an image, two
  colours for played and to come, progress as a clip; and how often the
  progress moves, against the "Playing" budget (the position display
  ticks once a second; a waveform wants about one step per pixel);
- Quod Libet has (had) a waveform seek bar plugin, as a reference for the
  interface and the computation.

The rest of the player doesn't depend on it, so it's a module-sized
milestone after the main player (see "Phase 5"), but the seek bar is
built for it from M5 on.
- **Navigation** on the other side, listing the modules, with the About
  dialog's entry at the bottom.
- **Main view**: the active module.

### Recording versions

Tracks are grouped by MusicBrainz recording (`mb_trackid` in beets) wherever
tracks are listed. The library has 11,276 recordings; 491 of them exist
in more than one version (1,064 tracks, up to five versions of one
recording).

- **Playlist.** An entry is a *recording*. A row with several versions in
  the library gets a collapsible dropdown listing them: the release with
  its cover, the length, and what's different about each. By default the
  best version plays, even if another one was added: highest quality
  first (lossless over lossy, then the bit depth and sample rate of
  lossless ones, the bitrate of lossy ones), then the most dynamic master, the longest and
  the oldest release. Picking a version in the dropdown pins it. The
  playing entry can't be changed.
- **Whole releases keep their own versions.** Tracks queued as part of a
  whole release (or medium) are pinned to that release, so gapless
  playback and album gain aren't broken by a track swapped in from a
  compilation. The best-version rule applies to tracks added on their own.
- **Collection browser.** A track is under every release it's on, with all
  the versions of its recording within it. (Showing a recording only
  once was dropped: releases would have holes.)
- Tracks without a recording ID are their own group.
- **A recording has one rating.** Setting or clearing it does so for all
  its versions; a track shows its own, also while the others have another
  or none from before.

The UI was an experiment (M11); what stays, what changed and what was
dropped is in `docs/decisions/0016-recording-versions.md`. The data model
supports it from the start: a playlist entry is a recording plus an
optional pinned item (M3), and the library layer indexes recordings (M1). The live playlist keeps pins as an
extended-M3U comment line other players ignore.

### Modules

A module is a view model in plain Python plus a Slint component, registered
with the module host. The host gives each module:

- the **library** (queries, releases, items, recordings), read-only, plus
  explicit operations for ratings and statistics;
- the **context**: the track/release/artist the user is looking at, which
  is either the current selection or the playing track (followed by
  default, pinnable per module, so "Lyrics" follows playback while you
  browse);
- **actions** on the live playlist (append, play next, replace);
- **another module beside it**, for the time it needs one (the tree, while
  a playlist is edited);
- access to the **external data services** (MusicBrainz, Wikipedia, cover
  art) with shared caching and rate limiting.

Modules are loaded when first shown, and only the visible one gets updates.
Planned modules:

- **Browse**: emby-like: grids of artists and releases with covers,
  a page for each artist, with the releases in sections by `albumtypes` as
  MusicBrainz has them, and for each release, with its tracks and details.
- **Tree**: the 2017 collection browser, done properly.
- **Playlists**: the M3U playlists in beets' `playlist_dir` and the
  `smartplaylist` queries (evaluated live, not from generated files), in
  tabs; the live playlist can be saved to one and loaded from one. Saved
  playlists are edited in place, next to the library's tree (M13). What's
  from the library looks like the tree, playlists look like the live one.
- **Related**: same artist, same album artist, other releases in the same
  release group, other recordings of the same work (covers, found locally
  through `mb_workid`), and MusicBrainz relationships (covers, samples,
  remixes) that go beyond the library, marking what's in the library.
- **Lyrics**: the beets `lyrics` field (75% of the library has it).
- **Wikipedia**: artist, release group and work articles, found through
  MusicBrainz URL relations and Wikidata.
- **Details**: everything beets knows about a track or release, including
  flexible attributes, technical data and MusicBrainz links.
- **Statistics**: from the beets fields (most played, top rated, "not
  played in a year", rating distribution) and from ListenBrainz's
  statistics API.

## Architecture

```
beetsplug/
  roquette.py  The beets plugin: field types, the FMPS_RATING mapping,
               config defaults.
roquette/
  library/     beets access: config discovery, read-only guard, queries,
               the release/medium/track grouping, the recording index,
               ratings and statistics.
  playback/    GStreamer engine: playbin3, gapless, ReplayGain, events.
  queue/       The live playlist: recording entries with optional pins,
               version choice, current track, repeat/shuffle, ReplayGain
               mode decisions, persistence as M3U8.
  playlists/   M3U playlists and smart playlists, following the beets
               `playlist` and `smartplaylist` plugins' config.
  scrobble/    ListenBrainz and Last.fm clients, the outbox.
  sources/     External data (MusicBrainz, Wikidata/Wikipedia, Cover Art
               Archive) with an on-disk cache and per-service rate limits.
  settings/    The `roquette:` config section, the UI state file, secrets.
  modules/     The module API and the modules (view models only).
  mpris/       MPRIS D-Bus service.
  instance.py  One Roquette at a time: a second start hands over.
  ui/          Slint glue: .slint files, models, adapters for the
               view models.
  app.py       Wiring.
```

Data flow: the UI and modules call view models; view models call `library`,
`queue` and `playback`. Blocking work (beets queries, writes to beets,
image decoding) runs on worker threads; results come back to the event
loop (asyncio `call_soon_threadsafe`, or Slint's equivalent; S1 checks
which works). GStreamer messages are taken off its bus and forwarded the
same way.

### Playback notes

- **Gapless**: `playbin3`'s `about-to-finish` signal fires in a streaming
  thread; the next URI must be set there, synchronously. The engine asks
  the queue (its provider) there, so the queue keeps "what plays next"
  (including the chosen version of the next recording) resolved ahead,
  available without the event loop. When it changes, the engine follows
  it at the track boundary: the next stream passes the filter about a
  second before it's heard (M2, `docs/decisions/0004-playback-engine.md`).
- **ReplayGain**: the gain has to change exactly at the track boundary, not
  when the bus message arrives on the event loop. A pad probe sets a
  `volume` element (on 32-bit floats) from the beets database when a new
  stream starts, so that a `beet replaygain` run is followed without
  depending on file tags; files without values in beets use their
  `REPLAYGAIN_*` tags. The peak limits the gain; no limiter. (S2, see
  `docs/decisions/0002-playback.md`.)
- **Mode**: album gain while consecutive tracks of the same release play in
  order, track gain otherwise (shuffle, mixed playlists, a swapped-in
  version from another release); pre-amp and clipping prevention via the
  peaks. Configurable: auto / track / album / off.

### Library notes

- The library has ~11,800 items in ~800 albums, almost all FLAC, with
  MusicBrainz recording IDs on every item. Grouping, sorting and the model
  must stay smooth at 10× that.
- beets connections are per thread; reads run on one worker thread,
  writes on another, never in parallel (S3: parallel reads are slower).
  The playlists' files are written on a third, which needs no database.
- Writing flexible attributes while `beet` runs on the same database (an
  import, `mbsync`) must not lose data or block the UI: short
  transactions through a `Library` of their own, retries on `database is
  locked` for reads and writes (S3, `docs/decisions/0003-library.md`).
- roquette loads the plugins of the beets config that add something it
  uses (its own, `types`, `inline`, `playlist`, `smartplaylist`; more
  with `roquette.beets_plugins`), so their field types are known.
  Loading a plugin only registers it, but the config's plugins together
  cost about 50 MiB (S3).
- Queries run as SQL for ids. Queries on flexible attributes, which
  beets matches in Python on every Item, get SQL query classes from the
  roquette plugin for its fields (S3).
- roquette's play-count/skip/last-played logic would conflict with
  `mpdstats` only if both ran for the same library at once; they don't.

## Performance

### Budgets

For the dev library (~11,800 tracks, ~800 releases), measured as RSS and
PSS on KDE with the FemtoVG renderer, from S1's measurements
(`docs/decisions/0001-ui-toolkit.md`; the floor, Python, beets, Slint and
GStreamer loaded with an empty window, is about 168 MiB RSS, 108 MiB PSS
at scale 2):

- **Idle** (window open, paused, a module showing): under 235 MiB RSS and
  165 MiB PSS, 0% CPU, no wake-ups beyond what the toolkit needs.
- **Playing**: CPU dominated by decoding (FLAC: well under 1% of a core);
  no more than a few wake-ups per second for the position display, none
  while the window is hidden or minimised. (S2: 2–4% CPU, about 12
  main-thread wake-ups a second shown and minimised, 140–200 in all
  threads; M2 and M5 work towards the budget. M2 on the desktop: 1.7 %
  CPU shown, 0.5 % hidden, 79 wake-ups a second in all threads (15 on
  the main thread) shown, 70 (7) hidden, with pulsesink; see
  `docs/decisions/0004-playback-engine.md`. M5 in the container, with
  a fakesink: the main thread wakes about 9.5 times a second instead of
  12, shown and hidden; `docs/decisions/0007-main-window.md`.)
- **After browsing** every release in Browse and back: idle plus the
  cover cache's limit (32 MiB by default) plus at most 10 MiB, not "idle
  plus every cover", with a cold thumbnail cache too.
- **Ten times the library**: idle within 10 MiB of the library's.
- **Long runs**: RSS flat over an 8-hour playback run.
- **Startup**: the window under 400 ms from starting `python3`, filled
  under 550 ms, on a warm cache; never over a second.
- **Scrolling**: 60 fps through lists and grids at `just measure`'s
  speeds; CPU is recorded at every milestone.

The budgets aren't raised in advance. A milestone that goes over reports by
how much and what uses it; whether the budget is raised is decided then.
Raised so far: after M13, idle RSS from 225 to 235 MiB (it's at 231) and
the filled window from 500 to 550 ms (517), as the UI Slint compiles at the
start grows with every module (record 0018).

### Design rules

- **Never hold the whole library as beets objects.** A beets `Item`
  carries every field and its flexible attributes. The resident index
  (releases, recordings, the tree) keeps ids and the numbers it sorts
  and groups by, as columns (`array`s); the text it shows is read by id
  for the rows on screen. Full `Item`s are fetched for what's visible
  in detail and dropped again: even briefly, an Item per track leaves
  its memory behind (S3).
- **Views are virtualised.** Models build rows when the view asks for
  them; nothing is materialised for rows that aren't on screen.
- **Modules are lazy.** A module is imported and built when first shown;
  hidden modules get no updates and drop their caches (covers, fetched
  articles) after a while. Heavy imports (dbus-fast, the external
  sources) happen on first use, not at startup.
- **Images at display size.** Covers are decoded off the UI thread
  straight to the size they're shown at (freedesktop thumbnails of the
  size class that fits the physical size: 256 px "large" for grids at
  scale 1, 512 px "x-large" at scale 2), into a bounded in-memory cache;
  full-size art is decoded only for the one cover shown large.
- **No polling.** Changes arrive as events (GStreamer bus, D-Bus, file
  watches on the beets database for outside changes); the position
  display ticks at a few Hz and only while visible.
- **Bounded caches everywhere**: size limits for memory caches, age
  limits for the on-disk ones.
- **Background work is cheap and polite.** Long-running work (indexing,
  fetching external data) runs on worker threads at low priority and in
  chunks, so it neither competes with audio nor blocks the UI. Audio
  runs in GStreamer's own threads and never waits for Python.

### Measuring

`scripts/measure.sh` (`just measure`, from S1 on) starts roquette with
the dev library, runs scripted scenarios (startup, idle, playing, browsing
everything, a long run with `--duration`) and samples RSS/PSS
(anonymous/file/shared), CPU time, thread count and wake-ups from `/proc`.
It prints a Markdown summary for the milestone report. roquette gets the
flags the scenarios need (`--measure` for startup timings, `--autoscroll`
or a scripted browse), as in ren. Python-side allocations are checked with
`tracemalloc` when a figure grows. Every milestone summary includes a
`just measure` run compared with the previous one.

## Designing for testability

- **Logic in plain Python, Slint only binds.** View models (collection
  grouping, playlist layout, recording versions, module context) don't
  import `slint` and are tested without a window.
- **The library layer works on any beets library.** Tests build small
  libraries and configs in a temporary directory, with albums, singletons,
  multi-disc releases, a same-named album and single, compilations, and
  one recording in several versions of different quality.
- **The playback engine is tested with real GStreamer** on generated audio
  files (short FLAC files with known content and ReplayGain values) and
  `appsink`, so gaplessness and gain can be checked sample-exactly.
- **Seams only where a second implementation exists**: `Clock` (statistics,
  scrobble rules), `ScrobbleService` (fake in tests), `SecretStore`, HTTP
  for external sources (recorded responses as fixtures).
- **No hidden paths.** The beets config directory, state and cache
  directories are passed in, never looked up deep in library code.

## Milestones

Work on **one milestone at a time**. Each ends with a short summary (what
was done, measurements, open issues) and a review before the next one
starts. Keep semantically different changes in separate commits.

### Phase 0 — Restart

- **M0 — Scaffold.** *(done)* `pyproject.toml` (Python ≥ 3.12; beets, slint,
  PyGObject as dependencies; `roquette` and `beetsplug` packages; a `dev`
  dependency group for CI), ruff, mypy, pytest, `.editorconfig`,
  `typos.toml`, `justfile` (`just check` runs what CI runs), and the CI
  workflows from "Conventions": general, dependencies and code tests,
  Codecov, Dependabot. `scripts/setup-ci.sh`, shared by CI and cloud
  sessions. Licensing and REUSE (see "Licensing").
  `just dev-library` creates the development copy of the beets config and
  library. The 2017 code is removed; it stays in the git history. The
  README is updated.
  *Done when:* `just check` passes locally and in CI, with one test that
  opens the dev library copy (skipped in CI).

### Phase 1 — Spikes

Goal: answer the risky questions with working code and numbers. Tests are
optional, module boundaries are not. Each spike ends with a decision record
`docs/decisions/NNNN-<topic>.md`.

- **S1 — Slint from Python.** *(done: Slint from Python with the
  FemtoVG renderer, see `docs/decisions/0001-ui-toolkit.md`)* The
  window from "UI concept" with placeholders: navigation with two dummy
  modules, a playlist pane, the transport bar. One module lists all
  tracks of the dev library through a custom `slint.Model` (rows built
  on demand); one shows a grid of ~800 album covers loaded and scaled on
  a worker thread. The playlist pane shows a few multi-line rows, one
  with an expandable list of versions.
  Check: asyncio and worker threads talking to the UI, custom models at 10×
  the library size, image loading, rows of different heights, reusing
  ren's `.slint` components, drag and drop, keyboard focus, the system
  colour scheme.
  Add `scripts/measure.sh` (see "Measuring") and measure the floor: an
  empty window with Python, beets, Slint and GStreamer loaded.
  *Done when:* the floor, startup time, RSS/PSS and CPU while idle and
  while scrolling the list and the cover grid, and RSS after scrolling the
  whole grid are recorded, with a list of what worked, what needed
  workarounds and what didn't. If S1 falls back to PySide6, the same
  measurements are taken there, for comparison.
  *Decides:* Slint-Python, or PySide6 + QML; the performance budgets.
- **S2 — Playback.** *(done: `playbin3` with ReplayGain from the beets
  database, see `docs/decisions/0002-playback.md`)*
  A minimal engine on `playbin3` under the S1 event loop:
  play a list of files, gapless across a live album, ReplayGain from tags
  and from the beets database (track and album), seek, position updates,
  output through PipeWire. An automated check renders a transition into an
  `appsink` and verifies there's no gap and the gain changes at the right
  sample.
  *Done when:* the automated check passes, a listening test on a few
  known gapless releases is clean, and CPU and wake-ups while playing
  (window shown and hidden) are recorded.
  *Decides:* ReplayGain source and mechanism, threading model of the engine.
- **S3 — beets as the only backend.** *(done: beets through narrow SQL
  and a columnar index, a write path of its own, see
  `docs/decisions/0003-library.md`)* On the dev copy: time to load and
  group the whole library and typical queries, and to build the recording
  index; the memory of the whole library as beets `Item`s against a compact
  index (see "Design rules"), and whether the compact index can be built
  through beets' API or needs a narrower query; per-thread connections; loading the configured plugins without
  side effects; writing flexible attributes while a `beet modify`/`mbsync`
  runs on the same copy; reading `FMPS_RATING` through a field registered
  by the roquette plugin (for M9's import, see there); reading
  `roquette:` settings through `beets.config`; the `playlist` plugin's
  M3U path handling.
  *Done when:* numbers and the locking behaviour are recorded.
  *Decides:* the library layer's structure and caching, the write strategy.

Order: S1 first (it decides the toolkit and the event loop S2 runs under),
then S2, the riskiest functionally, then S3.

### Phase 2 — Core, with tests

From here on every milestone ships with tests.

- **M1 — Library layer.** *(done: `roquette/library/`, as
  `docs/decisions/0003-library.md` decided; the views read their text by
  id)* Config discovery (`BEETSDIR`, `--beets-config`, default), the
  read-only guard (`mode=ro` connections), the plugins roquette loads,
  queries with sort (as ids from SQL, with the roquette plugin's SQL
  queries for its flexible fields), the release/medium/track grouping
  (releases by `album_id`, singletons in their own group, artist sort
  names) over a columnar index, the recording index with version
  ranking, incremental search, the reader and writer workers with the
  write path of S3, a file watch on the database for outside changes.
- **M2 — Playback engine.** *(done: the next source from a provider,
  errors skipped, playbin3 1.24's failed starts worked around, see
  `docs/decisions/0004-playback-engine.md`)* Hardened S2: state machine, gapless, ReplayGain
  modes, errors (missing file, unsupported format: skip and report),
  output device selection, events. Volume above 100% (the stream
  volume is no longer clamped to 1.0). With each track that starts, the
  engine reports the ReplayGain it applies: the factor, the mode, the
  peak and whether the peak limited the gain, for the volume control
  (M5).
- **M3 — Live playlist.** *(done: the next sources resolved ahead as a
  plan the engine reads, kept as M3U8, see
  `docs/decisions/0005-live-playlist.md`)* Entries are recordings with an optional pinned
  version; append, insert, move, remove, play next; current track; repeat
  (off/track/playlist) and shuffle (tracks, releases); the ReplayGain mode
  decision; next track resolved ahead for gapless (the engine's
  `Upcoming`, told of changes through `next_changed()`); persisted as
  M3U8.
  Version choice is in the model, but defaults to "the item that was
  added" until M11.
  The queue owns the current entry, not the engine (whose `stop()`
  forgets it): Stop keeps the current entry and goes back to its start,
  Play then plays it from there. "Stop after the current track" is a
  flag on the queue that stops at the next track boundary instead of
  going on (cleared once it has stopped).
- **M4 — Settings and state.** *(done: the settings read and checked
  before the window, the options set them for one run, the UI state in
  `state.json`, see `docs/decisions/0006-settings.md`)* The `roquette:` config section with defaults
  from the beets plugin and validation, the UI state file. The Slint
  renderer is a setting (FemtoVG by default, see
  `docs/decisions/0001-ui-toolkit.md`), read before Slint is imported. Settings are
  edited by hand in the beets config for now; a settings dialog would have
  to rewrite the YAML preserving comments (`ruamel.yaml` round-trip), which
  is decided when there is one.
  Among the settings: the audio output (a sink description, as
  `roquette --list-outputs` prints them) and the sink's buffer sizes,
  the ReplayGain mode, source and pre-amp, and which
  side the live playlist is on (left by default, see "UI concept"; it
  takes effect after a restart, and a changed value says so). The
  pre-amp defaults to about +4 dB: the library's ReplayGain values are
  for beets' default 89 dB reference (about −18 LUFS, an average track
  gain of −7.6 dB), which plays far quieter than other sources, which
  are normalised to about −14 LUFS or not at all. The cost: the peaks
  limit about 1,030 of 11,828 tracks at +4 dB (94 at 0 dB, about 2,290
  at +6 dB), which then play quieter than the rest; a limiter instead
  is in the backlog. The state file keeps the volume, 100% the first
  time (S2's default of 80 on the cubic curve is another −5.8 dB).

### Phase 3 — Minimum viable player

- **M5 — Main window.** *(done: modules with a global each on the
  module host, the transport bar's own, the volume to 150 % with the
  ReplayGain level, the rows on screen read on the event loop, see
  `docs/decisions/0007-main-window.md`)* The layout, the module host and module API
  (context, actions, lazy loading), the transport bar wired to the engine.
  The playlist on the left by default (M4's setting). The transport bar
  as in "UI concept": Stop (and "stop after the current track", e.g. in
  the Stop button's context menu), the seek bar as a component of its
  own with room for a waveform later, and the new volume control, its
  exact UI decided here with what M2 reports (`AppliedGain`: the factor,
  the values used, the peak, whether it limited the gain, the volume at
  which the track clips).
  Open from M2: a track is reported as started about the sink's buffer
  (0.4 s) before it's heard; the now-playing display can wait for it.
  A smoke test starts the window under Xvfb in CI (in the jobs for pull
  requests, `master` and weekly).
  Open from M1: the views read the text of their rows through the reader
  thread, and on the desktop the hand-over costs frames. The track list
  scrolls at 49 fps (S1, with the text in memory: 60), and at ten times
  the speed (`--scale 10`) at 28 fps with the rows empty, as the text
  arrives after they've scrolled past; the window is filled at 512 ms
  (budget 500). The option left: the views read the rows on screen on
  the main thread, through a read-only connection with a busy timeout
  of 0 that falls back to the reader while `beet` holds a lock, which
  would amend `docs/decisions/0003-library.md` ("a view waits for its
  rows without blocking the event loop").
- **M6 — Tree module.** *(done: the rows laid out only where expanded,
  a search with its own expansions, a double-click adds and plays only
  if nothing plays, see `docs/decisions/0008-tree.md`)* The collection
  tree with beets-query search, adding to the playlist (double-click,
  context menu, drag and drop). The Tracks module (S1's track list) is
  removed afterwards: the tree replaces it. Afterwards too, artists are
  their MusicBrainz ids, and a release of several is under each
  (`docs/decisions/0009-artists.md`).
- **M7 — Playlist pane, basic.** *(done: a line for each entry from a
  lazy model, the text of the rows on screen, only the rows that changed
  made again, a selection of entries, drops where they're dropped, see
  `docs/decisions/0011-playlist-pane.md`)* One line per track,
  reordering, removing, current track marker, jump to track.
- **M8 — Desktop integration.** *(done: MPRIS with dbus-fast, imported
  once the window is filled; one Roquette at a time through a socket in
  the runtime directory, a second start hands over to it; the window
  brought to the front on X11 only; see
  `docs/decisions/0012-desktop-integration.md`)* MPRIS (media keys,
  Plasma's media controls), single instance, `.desktop` file, icon,
  AppStream metadata; CI validates the `.desktop` file and the metadata.

**Milestone: MVP** — browse, queue and play music, gapless and with
ReplayGain, within the budgets, including the 8-hour run.

### Phase 4 — Minimum lovable player

- **M9 — Ratings and play statistics.** *(done: not rated is no field,
  a play is counted when half of the track was listened to, the tags
  imported by `scripts/import-ratings.py`, see
  `docs/decisions/0014-ratings.md`)* The one-time import of the
  `FMPS_RATING` tags into beets, run on the copy first and checked against
  the tags. Rating from the transport bar and the playlist's menu.
  `play_count`, `skip_count`, `last_played` updated in beets: a play
  counts at ≥ 50% or ≥ 4 minutes (the scrobbling rule), a skip is going
  on to another track before that (after a minimum, so skimming isn't a
  skip). Only with `roquette.library.writable`.
- **M10 — Playlist pane, Amarok-style.** *(done: rows of one height, a
  header stands for its group, a track on its own shows its release
  itself, stars and plays read with the rows on screen, see
  `docs/decisions/0015-grouped-playlist.md`)* Grouped by release: a header with
  cover, release, album artist and year, then multi-line track rows with
  rating, length and the track artist where it differs; editable ratings;
  play-count/last-played hints.
- **M11 — Recording versions (experiment).** *(done: an entry that isn't
  pinned plays the best version, the versions are rows below the entry
  and within the tree's tracks, the rule was changed after a look at the
  dev library, see `docs/decisions/0016-recording-versions.md`)* The
  dropdown of versions in the playlist, the "best version" rule, pinning,
  and the edge cases from "Recording versions". Then the same grouping in
  the tree. Ends with a decision record: what stays, what changes, what's
  dropped.
- **M12 — Browse module.** *(done: pages for artists and releases, one
  for each on top of them; the filter is a beets query of albums; a
  release's tracks are the tree's rows; it takes the place of S1's
  Covers; on the desktop "after browsing" is over its budget by 1 to
  2 MiB, see
  `docs/decisions/0017-browse.md`)* The emby-like browser: album artist and release
  grids with covers (freedesktop thumbnails, bounded cache; the "after
  browsing" budget is the done-criterion), `albumtypes` sections, sorting
  and filtering, a release page with tracklist, disc titles and details,
  a track's versions within it as in the tree (M11).
- **M13 — Playlists module.** *(done: beets' M3U and smart playlists in two
  tabs, shown as the live playlist is, played from any track and edited
  beside the tree; the live playlist saved from its own menu or the module;
  on the desktop idle was 6 MiB and the start 17 ms over their budgets,
  which were raised, see `docs/decisions/0018-playlists.md`)* M3U
  playlists in beets' `playlist_dir`
  (paths relative to the library, as the `playlist` plugin expects, so
  `beet ls playlist:name` works and beets keeps them current when files
  move), `smartplaylist` queries evaluated live, tabs, saving and loading
  the live playlist. Changed after trying it on the desktop:
  1. **A double-click on a playlist's track plays it there**: the playlist
     replaces the live one and starts at that track; on a playlist in the
     list, at its first. It asks first if the live playlist is playing,
     unless that's an unchanged copy of the same playlist: then it only
     jumps to the track. "Add to active playlist" is in the menu, next to
     dragging. The tree and Browse go on adding: the library has no order
     of its own to play.
  2. **"Add to playlist" in the menus** of tracks and releases, the live
     playlist's too: about 8 playlists used last, "New playlist…", and
     "Other playlist…", which opens a picker with a filter, so that the
     menu stays short.
  3. **Playlists look like the live playlist**, not like the tree. Its pane
     becomes a component that's used for both; only the live one marks the
     track playing.
  4. **Editing a saved playlist** without touching the live one: Edit puts
     the library's tree in the place of the list of playlists. Tracks are
     dragged in, moved and removed. Each change is saved right away, and
     can be undone. Entries that aren't in the library stay in the file.
     The live playlist loaded from a saved one stays a copy.
- **M14 — Scrobbling.** *(done: off unless `roquette.scrobbling` turns a
  service on, with the credentials where beets' plugins have them; a listen
  is a play that's counted; not tried with the services themselves yet, see
  `docs/decisions/0019-scrobbling.md`)* ListenBrainz (the token from the
  `listenbrainz` plugin's config; now-playing and listens, with MusicBrainz IDs) and
  Last.fm (desktop auth, session key in the Secret Service), both through
  the outbox so offline listens are submitted later. Tests against fakes
  only; the development config never has real credentials.
- **M15 — Dynamic playlists.** As Amarok's: the live playlist is filled
  with random recordings that match a rule, and gets a new one at its end
  whenever one was played, the oldest played one leaving at its start.
  - The rule is a smart playlist of the beets config ("Play dynamically"),
    for example everything rated above 2.5 stars. Editing rules in Roquette
    may come later.
  - It's about recordings, not tracks: one matches if any of its versions
    does, is added unpinned, and is in the playlist only once.
  - "Not played in the last …" is a time set in the UI, or off. It's not
    part of the query, which looks at each track by itself: a play of any
    version counts for the recording, and the setting says so. It's kept
    in the UI state.
  - No hidden rules: when nothing matches any more, nothing is added and
    the playlist says why.
  - Shuffle and repeat are off meanwhile.
  - Two numbers set in the UI, as in Amarok: how many played tracks stay
    in the playlist (0: they go as soon as they're played), and how many
    are kept coming up. Also in the UI state.
  - Not now: weighted rules (Amarok's biases), and keeping live versions
    and similar songs apart, which needs a measure of similarity.

**Milestone: main player** — roquette replaces whatever you use today.

### Phase 5 — Modules for music geeks

One milestone each, in an order decided at the time:

- **Details**, **Lyrics** (cheap, local data only).
- **Related**: local relations first (artist, album artist, release group,
  work), then MusicBrainz relationships through the API (1 request/s,
  cached, identified with a proper User-Agent).
- **Wikipedia** via MusicBrainz URL relations and Wikidata, in a
  configurable language.
- **Statistics** from the beets fields and ListenBrainz.
- **Credits**: composer, lyricist, arranger, remixer, performers from
  MusicBrainz.
- **Waveform** in the seek bar (see "Waveform"), starting with the
  discussion there of where the data comes from.

### Backlog

- Performance tracking in CI with Bencher, following ren's design
  (`docs/decisions/0019-ci.md` there, "Performance tracking"): memory
  under Xvfb from `just measure` per pull request, with the budgets as
  thresholds; time and CPU from runs on the desktop. After the MVP, and
  after ren has tried it out.
- A settings dialog (see M4).
- ListenBrainz recommendations and "fresh releases" for artists in the
  library.
- Synced (timed) lyrics.
- Several beets libraries; a second machine with the music synced via
  Nextcloud (works already if beets works there).
- `FMPS_RATING` support in mediafile itself instead of the roquette
  plugin's field mapping.
- Equalizer, crossfade (off by default; gapless takes precedence).
- A limiter for ReplayGain with a pre-amp, so the tracks the peaks limit
  (see M4) aren't quieter than the rest; off by default, with a
  look-ahead so it doesn't change passages that wouldn't clip (S2
  rejected `rglimiter`'s soft knee for that).
- Upstream (Slint): submenus open 500 ms after they're pointed at, which
  is noticeable with "Add to Playlist". It's hard-coded in Slint's popup
  menus (`open-sub-menu-after-timeout` in
  `internal/compiler/widgets/common/menus.slint`, 1.19.1b1 and master in
  December 2026). A click or the right arrow key opens them at once.
  Shorten it there, to about 200 ms; nothing to work around in roquette.

## Conventions

- **"Roquette" in what users see**: the README, window titles, menus,
  dialogs, About, notifications, MPRIS' identity, the `.desktop` file's
  name. Not the command, the package and module names, the beets plugin
  and its `roquette:` config section, paths (`$XDG_*/roquette`), or
  application and D-Bus ids. As in ren.
- Keep semantically different changes in separate commits.
- `just check` passes before each commit.
- No virtual environment and no installation for development: roquette
  runs from the checkout (`python3 -m roquette`), and beets finds the
  roquette plugin through `pluginpath:` in the dev config, which
  `just dev-library` points at the repository's `beetsplug/`. The
  dependencies and tools are system packages. Locally, `just check` skips
  a tool that isn't installed, with a note, and CI runs all of them.
- Cloud sessions (Claude Code on the web) are set up like CI: a
  throwaway Ubuntu container where `scripts/setup-ci.sh` (`just
  setup-ci`) installs GStreamer and PyGObject's system libraries with apt
  and the Python dependencies with pip. CI runs the same script, so the
  two can't drift. On Ubuntu's own Python (PEP 668) the script installs
  into a venv inside the container. The cloud environment runs it when
  a session starts (its setup script, or a `SessionStart` hook limited
  to remote sessions; M0 picks one). Without the dev library, music, a
  display or a sound card, cloud sessions suit work covered by the tests
  (library layer, queue, settings, CI). Spikes, listening tests,
  `just measure` and anything against the dev library run locally.
- In CI, pip installs into the runner's Python (thrown away after each
  run). Runtime dependencies are ranges in `pyproject.toml` (no lock
  file); the development tools (ruff, mypy, pytest, …) are pinned exactly
  in the `dev` dependency group (`pip install --group dev`), so their
  findings don't change between runs. The oldest supported versions are
  tested through a pip constraints file (`ci/oldest.txt`) with the
  minimum of each range.
- CI (`.github/workflows/`) is split by when the checks run, and its jobs
  run the `justfile`'s recipes, so `just check` runs what CI runs:
  - `general.yml`, on every push: REUSE, typos, EditorConfig, shellcheck
    (`scripts/`), zizmor (the workflows), the `.desktop` file and the
    AppStream metadata (from M8).
  - `dependencies.yml`, on every push and weekly: the dependencies'
    licences (`pip-licenses`, the list from "Licensing"), security
    advisories (`pip-audit`), unused, missing and transitive-only
    dependencies (`deptry`).
  - `code-tests.yml`, on every push and weekly: ruff check, ruff format,
    mypy, pytest with GStreamer from the runner's packages, for the
    oldest supported Python (3.12) and the newest the dependencies
    support (3.14, as beets 2.14 requires < 3.15), and for the oldest
    supported beets 2.x and the newest; coverage and JUnit results to
    Codecov (OIDC, tokenless for forks); building the sdist and wheel and
    checking them (`twine check`, `validate-pyproject`).
  - `release.yml`, for tags `v*`: the sdist and the wheel in a draft
    release on GitHub (see `docs/decisions/0013-release.md`, with the
    steps to release).
  - From M5, jobs that need a display (the Xvfb smoke test) run for pull
    requests, `master`, weekly and on demand.

  Keep it green. Actions are pinned by commit, jobs ask for their
  permissions (`permissions: {}` at the top), checkouts don't keep
  credentials, a new push cancels the branch's previous run (not on
  `master`), scheduled runs skip forks, and zizmor must pass. Dependabot
  updates the actions and the pinned development tools weekly, with a
  7-day cooldown; the runtime ranges are only raised when needed
  (`increase-if-necessary`). A new check gets a recipe of its own, which CI runs.
- Each milestone is developed on a branch with a draft pull request,
  opened with the first push so CI runs on it, and marked ready when the
  milestone is done.
- Task automation goes into the `justfile`; longer scripts into `scripts/`.
- Prefer small, maintained dependencies; justify heavy ones in the commit
  message, including what they cost at startup and in RSS. Before adding
  one, check whether beets or a beets plugin already covers it.
- Milestone summaries include a `just measure` run, compared with the
  previous milestone; a regression against the budgets is either fixed or
  explained.

## Licensing

The project stays **MIT**, like beets, and follows the
[REUSE specification](https://reuse.software/) from M0 on.

- roquette doesn't bundle Slint; it's a dependency installed alongside.
  MIT code is compatible with Slint under either of its licences: GPLv3
  (the combination is then GPLv3, as for any GPL-compatible code) or the
  royalty-free licence for desktop applications (which asks for
  attribution, e.g. Slint's `AboutSlint` element in the about dialog).
  The about dialog shows the attribution either way.
- The fallback, PySide6, is LGPL; PyGObject and GStreamer are LGPL;
  dbus-fast is MIT. All fine with MIT.
- beets brings **mutagen** (through mediafile) and **Unidecode**, which
  are GPL-2.0-or-later: beets, MIT itself, is in the same position. As
  roquette doesn't bundle its dependencies, its own code stays MIT; the
  running program is under the GPL's terms, as with Slint's GPLv3.
- Allowed licences for dependencies (`just licenses`, in CI): MIT, BSD,
  Apache-2.0, ISC, MPL-2.0, LGPL, PSF, Zlib, Unlicense, CC0, and
  GPL-2.0-or-later / GPL-3.0-or-later. Not allowed: GPL-2.0-only (it
  can't be combined with GPLv3 code such as Slint's, or with Apache-2.0),
  proprietary or non-commercial licences, and anything unclear. Slint is
  the one exception, decided above: its metadata names GPLv3 and its
  proprietary licences, so `just licenses` leaves it out.
- ren's `.slint` components are GPL-3.0-or-later. Copies taken into
  roquette are relicensed as MIT by their copyright holder (Heinz, the
  sole author) in the commit that adds them, with a note where they came
  from.
- If a dependency ever forces it, switching to GPL-3.0-or-later (as in
  ren) is the fallback.

Every file carries SPDX headers (comment syntax adapted to the file type):

```
# SPDX-FileCopyrightText: Copyright 2017-2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT
```

Trivial files (build and tool configuration, CI workflows) use `CC0-1.0`,
as in ren. Files that can't carry a header are annotated in `REUSE.toml`.
`reuse lint` must pass before each commit. The 2017 icons are dropped
with the old code (or their origin checked and annotated, if they come
back).
