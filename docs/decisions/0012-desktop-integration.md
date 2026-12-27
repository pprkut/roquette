<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0012 — Desktop integration (M8)

**Status:** proposed (2026-12-02).

## Context

M8 is "MPRIS (media keys, Plasma's media controls), single instance,
`.desktop` file, icon, AppStream metadata; CI validates the `.desktop`
file and the metadata" (`docs/PLAN.md`). The plan picked dbus-fast for
MPRIS (asyncio, as Slint's event loop is), and its design rules ask for
heavy imports on first use, no polling, and nothing woken while idle.
ren, whose conventions roquette follows, has its `.desktop` file,
AppStream metadata and single instance already.

M8 was built in a cloud session, without the dev library, music, a
sound card or a desktop. What needs a desktop was tried under Xvfb:
the window with openbox as its window manager, MPRIS on a session bus
of its own (`dbus-daemon`, `dbus-run-session`).

## What was built

- **`roquette/desktop/`**: `io.github.pprkut.roquette.desktop` and the
  symbolic icon; the icon is `roquette/ui/roquette.svg`, the window's
  too. **`data/`**: `io.github.pprkut.roquette.metainfo.xml`. The wheel
  installs them under `share/`. `just validate-data` validates the `.desktop`
  file and the metadata (desktop-file-utils, appstream), in `just
  check` and in CI's general workflow.
- **`roquette --install-desktop`** (and `--uninstall-desktop`) installs
  the `.desktop` file and the icons into `~/.local/share`, for
  installations whose `share/` no desktop looks in: pipx links commands
  and man pages only, and [won't link these](https://github.com/pypa/pipx/issues/717).
  The `Exec` line gets the command's full path, as `~/.local/bin` isn't
  in every session's `$PATH`, and `$BEETSDIR` if it's set. KDE's
  programs are told to read their icons again (the `iconChanged` signal
  of `KIconLoader`): those that run only look in the icon directories
  that were there when they started, so that Plasma didn't show an icon
  in a new `scalable/` until the next login. `just install-desktop` is
  the same for Roquette run from the checkout.
- **`roquette/instance.py`**: one Roquette at a time.
- **`roquette/ui/activation.py`**: the window brought to the front, on
  X11.
- **`roquette/mpris/`** (`model.py` without D-Bus, `service.py` with
  dbus-fast) and **`roquette/ui/mpris.py`**, the window as an MPRIS
  player.
- `LivePlaylist.resume()` and `pause()` (MPRIS' Play and Pause, each
  one way), `Engine.on_seeked`, the transport bar's `on_changed`,
  `set_volume` and `seek`.
- SIGTERM quits as closing the window does, the live playlist and the
  UI state kept (the end of a desktop session).

## Decisions

### The application's id

`io.github.pprkut.roquette`, as ren's: the `.desktop` file's name and
the icon's, the AppStream component's, MPRIS' `DesktopEntry`, and the
window's, set with `slint.set_xdg_app_id` before it's shown (Wayland's
app id; X11's WM_CLASS, which `StartupWMClass` names), so the task bar
finds the `.desktop` file, and its icon, of the window.

The icon, a rocket leaf on a record, is drawn for roquette (no icon
came back from 2017); one SVG for every size, which the desktops scale.
The window has it too (`Window.icon`), for the task bar where the
`.desktop` file isn't installed. The record is mid-grey (#4d535c) with
lighter grooves and rim, and two reflections: a black one (the first try) disappeared on
Breeze Dark's title bar (about #2a2e32), leaving the leaf. Grey stands
out from dark and light title bars and windows down to 16 px; a black
record with a light rim and reflections did down to 32 px only. Its symbolic version
(`io.github.pprkut.roquette-symbolic.svg`, in `hicolor/symbolic`), for
a tray icon one day, is the record as a solid disc with the leaf on it,
a groove and the leaf's midrib cut out, in the desktop's text colour
(`ColorScheme-Text`): at 22 px the leaf shows on the disc, at 16 px it's
mostly a round button. Of the other designs tried (a note with a leaf
for its flag, a tile with a leaf and a play sign, a waveform in the
leaf's outline, the leaf as a rock guitar with lightning bolts), the
rock guitar was liked in colour, but none held up as well in the tray.

The AppStream metadata has no releases yet, which `appstreamcli validate
--pedantic` notes; they come with the first one.

### One Roquette at a time

Two Roquettes would play over each other and write the same live
playlist and UI state. As in ren, the running Roquette listens on a
Unix socket, `$XDG_RUNTIME_DIR/roquette/instance`; a start connects to
it before beets and Slint are imported (the standard library only), so
a second start costs about as much as Python's.

- **The request** is a line of JSON: the launcher's activation token
  (`XDG_ACTIVATION_TOKEN`, `DESKTOP_STARTUP_ID`) and `--play`'s query.
  The running Roquette brings its window to the front and plays what
  the query finds once its library and GStreamer are loaded, then
  answers `ok`, or `error` and why: a query beets refuses, or one that
  finds nothing (the live playlist stays as it was), which the second
  start prints and exits with 1. The other options only apply to a
  start; the second start names those given.
- **On another beets config**: the request names the one the start
  would run on (`$BEETSDIR` or beets' default directory, and
  `--beets-config`, resolved without importing beets). A Roquette on
  another answers `other` and its own, and the start says so and exits
  with 1: a query handed over would play from the wrong library, and a
  socket per library would bring back two Roquettes on the one live
  playlist and UI state, which aren't the library's.
- **Measured runs stay apart** (`--measure`, `--floor`, `--autoscroll`,
  `--scale`): `just measure` and the smoke tests run beside a Roquette
  in use. So does a session without a runtime directory.
- **What can go wrong**: a socket left by a Roquette that ended without
  removing it refuses connections and is replaced, holding a lock
  (`instance.lock` beside it), so that of two starts replacing it at
  once, the second hands over to the first. One whose Roquette
  doesn't answer within 3 s (hung), or a socket that can't be made,
  lets the start open a second window, with a note: a player that
  can't start is worse than two. Each Roquette removes only its own
  socket (by inode), in case another replaced it.
- **D-Bus wasn't used for it** (a well-known name, `Raise`): it would
  import dbus-fast and connect to the bus before the window, about
  20 ms and 4 MiB at startup, where the socket costs nothing.

### Bringing the window to the front

Slint's Python bindings have no call for it (`Window` has
`take_snapshot` only), and hiding the window to show it again doesn't
work: hiding the last window ends the event loop. So, as ren does, but
in Python:

- **On X11**, the window manager is asked as a pager (the task bar)
  asks it: a `_NET_ACTIVE_WINDOW` client message with source 2, which
  window managers obey despite focus stealing prevention (KWin's
  included, by ren). The window is the one among the window manager's
  clients (`_NET_CLIENT_LIST`, without one the root window's children)
  whose `_NET_WM_PID` is Roquette's, which winit sets. Through libxcb
  with ctypes, in about 4 ms: libxcb is on every X11 desktop (winit
  loads it), and its errors come back with the replies, where Xlib's
  would go to the process-wide handler that winit installs (or end the
  process). Under Xvfb with openbox, a minimised window was restored
  and made the active one.
- **On Wayland**, a compositor activates a window only with a token
  given for its surface (xdg-activation), which Slint doesn't let
  Python reach; ren reaches winit's surface from Rust. Nothing happens,
  the second start says so, and MPRIS' `CanRaise` is false. An API for
  it in Slint's Python bindings would fix it; the token is passed on
  already.

### MPRIS

`org.mpris.MediaPlayer2` and `org.mpris.MediaPlayer2.Player` at
`/org/mpris/MediaPlayer2`, as `org.mpris.MediaPlayer2.roquette`; a
second player on the bus (a measured run) takes
`org.mpris.MediaPlayer2.roquette.instance<pid>`, as the specification
asks. No track list (`HasTrackList` false): the live playlist isn't
offered to other programs yet.

- **What it shows is the transport bar's**: the state, and the track
  shown, so a gapless track change is announced once it's heard (M5),
  not 0.4 s early. The metadata is what beets has of it: title,
  artist and album artist, album, disc and track number, length, the
  file and the release's cover as `file://` URLs (`mpris:artUrl`, the
  cover the transport bar shows, once read); empty values are left
  out. A track's id is `/io/github/pprkut/roquette/track/<item id>`.
- **The controls act as the transport bar's.** Play and Pause go one
  way each (`LivePlaylist.resume` and `pause`), also for a start on its
  way. Seek past the end goes to the next track, `SetPosition` only
  within the track it names. `OpenUri` isn't offered
  (`SupportedUriSchemes` is empty): only the beets library plays.
- **Volume** is the volume control's percentage over 100: 1.0 is
  100 %, up to 1.5. Not the linear factor the engine gets (the control
  is on a cubic curve): clients show MPRIS' volume as a percentage, and
  it's then the same as Roquette's.
- **LoopStatus and Shuffle** are the live playlist's repeat and shuffle
  modes. Shuffle on keeps "releases" if that's the mode, else shuffles
  tracks.
- **Changes are announced, nothing is polled**: the window tells the
  bridge when what the transport bar shows changes (`on_changed`); the
  bridge compares the properties with the last ones and announces those
  that differ (PropertiesChanged). The position is read from the engine
  when a client asks, in the track shown: while a gapless track change
  waits for the sink's buffer, the engine's is the next track's, and
  the one shown ends as the delay does. Seeks (the seek bar, Previous
  back to the start, MPRIS) are announced with `Seeked`
  (`Engine.on_seeked`), after a track change waiting is shown. dbus-fast
  reads the bus' socket through the event loop's selector: no thread,
  no timer.
- **Started once GStreamer is loaded**, after the window is filled:
  dbus-fast is imported then (about 20 ms and 4.1 MiB RSS with asyncio
  loaded). Without a session bus, Roquette says so and goes on.
- **`Raise`** brings the window to the front where it can (X11);
  **`Quit`** quits as closing the window does.

dbus-fast's properties have setters as `property` has, which mypy
knows only of `property`: the four writable ones carry a
`type: ignore[no-redef]`. Its typed signatures (`typing.Annotated`)
need 4.0, the lowest version allowed.

## Tests

- `tests/test_instance.py`: the hand-over, a refused query, a start on
  another beets config, a socket left behind (and two starts replacing
  it) or not answering, measured runs apart, the messages of a second
  start.
- `tests/test_mpris.py`: the properties and their changes, metadata,
  Seek and SetPosition; and on a session bus of its own (`dbus-daemon`,
  which `scripts/setup-ci.sh` installs; skipped without it) the
  interfaces, every method and writable property, PropertiesChanged
  and Seeked, a second player's name, no bus.
- `tests/test_transport.py`: what the bridge is told and what its
  controls do; `tests/test_live.py`: Play and Pause.
- Display tests: the window of this process found by its
  `_NET_WM_PID`; a second start handing `--play` over to a running
  Roquette, which plays it and keeps it, and a query refused; a
  Roquette on a session bus driven through MPRIS (playing, its
  metadata, Pause, Volume, Quit).

## Measurements

`SCENARIOS="startup idle" just measure femtovg software` under Xvfb
(llvmpipe) with a session bus of its own (`dbus-run-session`) on the
fake library, M7 (`master`, b6bddb8) and M8 in turns, twice (M7, M8,
M7, M8); startup the median of 5 runs in ms from starting `python3`,
idle after 5 s for 30 s. Each cell is the two rounds:

| variant | what | M7 | M8 |
|---|---|---|---|
| femtovg | window created | 329.8, 310.9 | 354.5, 321.3 |
| femtovg | library loaded | 544.4, 471.9 | 530.3, 533.6 |
| femtovg | idle RSS / PSS MiB | 237.6 / 213.2, 232.7 / 208.3 | 235.7 / 211.3, 235.1 / 210.7 |
| femtovg | the floor's RSS MiB | 184.1, 183.8 | 184.1, 183.9 |
| software | window created | 344.4, 322.9 | 330.9, 322.1 |
| software | library loaded | 502.4, 489.1 | 474.1, 453.3 |
| software | idle RSS / PSS MiB | 120.2 / 114.8, 120.4 / 114.9 | 123.0 / 117.5, 123.2 / 117.7 |
| software | the floor's RSS MiB | 88.0, 87.7 | 88.1, 88.1 |

- **MPRIS costs 2.8 MiB** RSS and PSS idle (the software renderer,
  whose figures vary by 0.2 MiB between runs); with FemtoVG the rounds
  vary by 5 MiB, more than that. Against the idle budget (225 MiB RSS,
  165 MiB PSS, on the desktop with FemtoVG) it's to be checked on the
  desktop, which these Xvfb figures don't stand for.
- **Idle stays at 0.0 % CPU**, with the threads of M7 (19 with
  FemtoVG, 10 with the software renderer): dbus-fast adds no thread and
  no timer.
- **Startup** is M7's within the runs' spread: the claim of the socket
  is before beets is imported and costs well under a millisecond;
  MPRIS is on the bus about 500 ms from the start, after the window is
  filled, and doesn't delay it.
- Playing isn't measured: MPRIS announces a change only when the
  transport bar shows one (a track, the state), so the wake-ups of M5's
  figures stand. Not measured on the desktop's session bus either,
  where Plasma's media controls read the properties.

## Consequences and open issues

- **Wayland**: the window isn't brought to the front by a second start
  or MPRIS' Raise. Needs window activation in Slint's Python API (or
  winit's surface); the token is already passed on.
- **Tried on the desktop** (Plasma 6.7 on X11, 2026-12-26): MPRIS'
  controls, the launcher and the task bar. Not tried: media keys, KWin's
  handling of the activation (focus stealing prevention, other virtual
  desktops), Wayland.
- **No track list** over MPRIS, no `Fullscreen`. The rating
  (`xesam:userRating`) came with M9.
- **The AppStream metadata** has no releases; the screenshots (since
  2026-12-25) are in `docs/screenshots/`, read from `master`.
- **dbus-fast on the development machine** is a new system package.
