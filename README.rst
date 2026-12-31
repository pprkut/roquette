..
   SPDX-FileCopyrightText: Copyright 2017-2026  Heinz Wiesinger, Amsterdam, The Netherlands
   SPDX-License-Identifier: MIT

Roquette
========

Roquette is the music player for obsessive-compulsive music geeks, powered by
`beets <https://beets.io/>`_.

beets manages the music, and everything Roquette knows about it: ratings and
play counts are beets fields, playlists are the M3U files of beets' ``playlist``
plugin, settings are a section of the beets config. Roquette plays the music
(gapless, with ReplayGain) and shows everything beets, MusicBrainz, ListenBrainz
and the rest of the MetaBrainz universe know about it, in modules for every way
of looking at a collection.

.. image:: https://raw.githubusercontent.com/pprkut/roquette/master/docs/screenshots/covers.png
   :alt: Roquette with the live playlist, the covers of the collection and the
         transport bar

Current status
--------------

Roquette is young: it browses a beets library, queues and plays it, and not much
more yet. The Tree shows the collection by artist (a
release of several artists under each of them, as MusicBrainz credits them),
release, disc and track, and searches it with a beets query as you type
(``artist:floyd year:1970..1979``; Escape clears it). A double click (or Return)
on a row adds its tracks to the playlist and plays them if nothing plays; the
context menu appends, plays next or replaces the playlist, and rows can be
dragged onto it, where they're dropped. Browse shows the artists and the releases as
grids of covers, filtered with a beets query of releases and sorted by name, date
or when they were added; a click (or Return) opens an artist's page (as does one on
the name below a release's cover), with the releases in sections by type or all
of the artist's recordings, or a release's, with its details and its tracks, and Alt+Left (or Backspace) goes back. Playlists has beets' playlists: those saved, and the
smart ones, whose queries run when they're shown. A double click (or Return) on one,
or on a track of it, plays it from there in the playlist's place, after asking if
something plays. "Edit" shows the Tree beside a saved one: tracks are dragged in (or
added with a double click), moved and removed, each change is saved right away, and
Ctrl+Z undoes it. "Add to Playlist" in the menus of tracks and releases adds them to
a saved playlist, and "Save Playlist…" in the playlist's context menu saves it as one.
The playlist is grouped by release, each
with its cover, and shows the tracks' ratings and how often they were played: a
double click (or Return) plays a track, Delete removes the tracks selected (click,
Ctrl+click, Shift+click, Shift and the arrow keys, Ctrl+A), dragging moves them
(with Ctrl, copies them), as Alt+Up and Alt+Down do; a release's header stands
for its tracks. A track added on its own plays in the best version the library has
of its recording; the triangle of a track with several versions, in the playlist,
the Tree and on a release's page, shows them, and a click on one in the playlist picks it. Playback is
gapless and with ReplayGain; the playlist is kept from one start to the next. The
transport bar has Stop (its menu stops after the current track), repeat and
shuffle (a click goes to the next mode, the menu to any), a seek bar, and the volume up to 150 %, with the
playing track's ReplayGain: the level, where it starts to clip, and the
details behind a click on the speaker. The stars under the playing track, and those
of the playlist's tracks, rate it in half stars (a click on the rating it has clears
it). Space plays and
pauses, except in the search fields. The media keys and the desktop's media controls work through
MPRIS. What's played can be scrobbled to ListenBrainz and Last.fm. The roadmap is in
`docs/PLAN.md <docs/PLAN.md>`_.

Installing
----------

Roquette runs on Linux and needs:

- a beets library: if you don't have one, `set beets up
  <https://beets.readthedocs.io/en/stable/guides/main.html>`_ and import your
  music with ``beet import``;
- Python 3.12 or later and beets 2.14 or later;
- PyGObject and GStreamer with its base and good plugins, from your
  distribution. GStreamer 1.28 is the version Roquette is tested with.

There are no distribution packages yet. Each `release
<https://github.com/pprkut/roquette/releases>`_ has a wheel, to be installed with
`pipx <https://pipx.pypa.io/>`_, which gets the rest from PyPI. First, what comes
from the distribution::

    # Arch Linux
    sudo pacman -S python-pipx python-gobject gst-plugins-base gst-plugins-good libxkbcommon-x11
    # Fedora
    sudo dnf install pipx python3-gobject gstreamer1-plugins-base gstreamer1-plugins-good libxkbcommon-x11
    # Ubuntu 26.04
    sudo apt install pipx python3-gi gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good libxkbcommon-x11-0

These play FLAC, MP3, Ogg Vorbis, Opus and WavPack; AAC and ALAC need
GStreamer's libav plugin (``gst-libav``, ``gstreamer1-plugin-libav`` or
``gstreamer1.0-libav``).

Then beets, and Roquette into the same environment, so that both use the same
version of beets and ``beet`` finds Roquette's plugin::

    pipx install --system-site-packages beets
    pipx inject --include-apps beets ./roquette-0.1.0-py3-none-any.whl

``--system-site-packages`` is for the distribution's PyGObject. If you have beets
from pipx without it, run the first command with ``--force`` added; what you
injected into it stays.

pipx doesn't put an application into the desktop's launcher; Roquette does that
itself, for you alone (``roquette --uninstall-desktop`` removes it again, before
you uninstall Roquette)::

    roquette --install-desktop

If your beets config is in a ``$BEETSDIR``, set it for this command too: the
launcher then uses it.

``roquette`` starts it from a terminal. If it can't start, it says why in a
window.

On the desktop
--------------

Roquette's ``.desktop`` file, its icon and its AppStream metadata have the id
``io.github.pprkut.roquette``.

One Roquette runs at a time: starting it again brings the running one's window
to the front, and ``roquette --play QUERY`` makes the running one play what the
query finds. The other options only apply when Roquette starts, and a start on
another beets config (``BEETSDIR``, ``--beets-config``) than the running one's
says so and ends: quit the running one first. On Wayland the
window can't be brought to the front (Slint's Python bindings don't let
Roquette pass the launcher's activation token on); on X11 it comes to the front,
minimised or not.

Roquette is an MPRIS player (``org.mpris.MediaPlayer2.roquette``), so the media
keys and the desktop's media controls (Plasma's, ``playerctl``) play,
pause, skip, seek and set the volume, which is the volume control's percentage
(up to 150 %). Repeat and shuffle are MPRIS' loop status and shuffle; turning
shuffle on there shuffles tracks.

Your beets library
------------------

Roquette finds the beets config as ``beet`` does (``$BEETSDIR``, or beets'
default directory); ``--beets-config FILE`` reads a file over it, like
``beet -c``. It reads the library through read-only connections and doesn't
write to it unless the config says so::

    roquette:
      library:
        writable: yes

With that, it keeps the ratings (``fmps_rating``, 0.1 to 1.0; a track that isn't
rated has none) and counts plays and skips (``play_count``, ``skip_count``,
``last_played``, as beets' ``mpdstats`` plugin has them). A play is half of the
track, or 4 minutes, listened to; a skip is going on to another track before
that, after 5 seconds. Without it, ratings are only shown. In a checkout,
``scripts/import-ratings.py`` imports the ratings Amarok wrote into the files'
``FMPS_RATING`` tags; ``--pretend`` says what it would do.

Of the config's plugins, Roquette loads only those listed in
``roquette.beets_plugins`` (by default ``roquette``, ``types``, ``inline``,
``playlist`` and ``smartplaylist``) that the config enables; the rest are
``beet``'s business. Add ``roquette`` to ``plugins:``: it declares the types of the ratings and
play statistics Roquette keeps in beets, so that ``beet ls play_count:10..``
works, and runs queries on them in SQL.

The playlists are those of beets' plugins, set up as their documentation says;
Roquette shows them whether the plugins are enabled or not::

    playlist:
      playlist_dir: ~/Music/Playlists
      auto: yes
    smartplaylist:
      playlist_dir: ~/Music/Smart Playlists
      playlists:
        - name: Favourites.m3u
          query: 'fmps_rating:0.9.. artist+'

Playlists are saved in ``playlist.playlist_dir``, only if ``writable`` is set (see
above), with paths as the ``playlist`` plugin expects them: ``beet ls
playlist:name`` finds their tracks (with beets 2.15 or later), and with the plugin's ``auto`` beets changes the
paths when it moves files. The smart playlists' queries run in Roquette, on the
library as it is: the files ``beet splupdate`` makes aren't needed.

If ``beet`` often writes to the library
while Roquette plays, switching the database to SQLite's WAL journal
(``sqlite3 library.db 'PRAGMA journal_mode=WAL'``) keeps Roquette's reads from
waiting for it; that changes the file for every program using it, so it's your
choice, not Roquette's.

Settings
--------

Roquette's settings are the ``roquette:`` section of the beets config, edited
by hand for now. They're read at the start: a change takes effect at the next
one. These are the defaults::

    roquette:
      ui:
        # The Slint renderer: femtovg (OpenGL), software, skia (on OpenGL)
        # or skia-software. $SLINT_BACKEND overrides it.
        renderer: femtovg
        # The live playlist on the left, navigation on the right, or the
        # other way round.
        playlist_side: left
      audio:
        # The audio output, as `roquette --list-outputs` prints them;
        # none for GStreamer's choice.
        output:
        # The output's buffer, and the size of the segments it writes, in
        # milliseconds (where it has them and the output doesn't set them).
        buffer: 400
        latency: 100
      replaygain:
        # auto: album gain for a track played next to others of its
        # release, in their order, else track gain; or track, album, off.
        mode: auto
        # The ReplayGain values of the beets database, or of the files' tags;
        # files without values in beets use their tags either way.
        source: beets
        # Added to the gain, in dB. beets' values are for an 89 dB reference
        # (about -18 LUFS), quieter than most other sources; the peaks keep
        # the loudest tracks from clipping.
        preamp: 4.0
      scrobbling:
        # Tell ListenBrainz and Last.fm what's played; see "Scrobbling".
        listenbrainz: no
        lastfm: no

Write ``mode: 'off'`` in quotes or not: YAML reads an unquoted ``off`` as
false, which Roquette takes for ``off``. A value Roquette can't use stops it
with the setting's name and what's wrong with it; names it doesn't know are
reported, as they're likely typos. The playback options (``--audio-sink``,
``--replaygain``, …; ``roquette --help``) set a setting for one run.

What Roquette was left with is kept in ``$XDG_STATE_HOME/roquette/``
(``~/.local/state/roquette/``): the live playlist (``playlist.m3u8``) and the
window's state (``state.json``: the volume, repeat and shuffle, the module
shown, the sizes of the window and its panes), and the listens that weren't sent
yet, if it scrobbles (``listens-listenbrainz.jsonl``, ``listens-lastfm.jsonl``).

Scrobbling
----------

Roquette can tell `ListenBrainz <https://listenbrainz.org/>`_ and `Last.fm
<https://www.last.fm/>`_ what's playing and what was listened to: the plays it
counts (see above), also from a library it doesn't write to. Listens made offline
are sent later. It's off unless you turn it on, also if beets has your token
already, and both services can be on::

    listenbrainz:
      token: YOUR-TOKEN
    lastfm:
      api_key: YOUR-KEY
      api_secret: YOUR-SECRET
    roquette:
      scrobbling:
        listenbrainz: yes
        lastfm: yes

- **ListenBrainz**: the token of your account (`its settings
  <https://listenbrainz.org/settings/>`_) goes where beets' ``listenbrainz``
  plugin has it. Listens have the MusicBrainz ids beets knows.
- **Last.fm**: the key and the secret of an `API account
  <https://www.last.fm/api/account/create>`_, the key where beets' ``lastgenre``
  and ``lastimport`` plugins have it. Then ``roquette --lastfm-login`` opens
  Last.fm in the browser, where you allow Roquette to use your account; the key it
  gets is kept in the desktop's wallet or keyring (``roquette --lastfm-logout``
  removes it). Last.fm takes no tracks of 30 seconds or less.

If a service doesn't accept your account, Roquette says so below the modules, and
keeps the listens until the next start.

beets' plugins do the other direction: ``beet lbimport`` and ``beet lastimport``
import how often you listened to each track, into fields of their own
(``listenbrainz_play_count``, ``lastfm_play_count``). Roquette's plays aren't
counted twice.

Development
-----------

Roquette needs Python 3.12 or later, beets 2.14 or later, the Python bindings of
`Slint <https://slint.dev/>`_ (1.18.1b1 or later), Pillow, PyGObject with
GStreamer, and dbus-fast (4.0 or later). It runs from the checkout, without installing; tasks are recipes of a
``justfile`` (`just <https://just.systems/>`_):

- ``just dev-library`` copies your beets config and library into ``dev/beets``.
  Development uses this copy: the live library is only read, never changed.
  Music files are never written.
- ``just run`` starts Roquette on that copy; ``just run --play QUERY`` plays
  what a beets query finds (``just run --help`` lists the options).
- ``just install-desktop`` installs the ``.desktop`` file and the icons into
  ``~/.local/share`` for Roquette run from the checkout on that copy, so that the
  launcher starts it and the task bar and media controls show its icon
  (``just uninstall-desktop`` removes them). ``just validate-data`` validates
  the ``.desktop`` file and the AppStream metadata.
- ``just fake-library`` makes a fake library of the same size with generated
  covers in ``build/fake-library``, for running Roquette without one
  (``BEETSDIR=build/fake-library/beets``).
- ``just measure`` measures startup, memory, CPU and wake-ups of the window,
  idle, scrolling and playing; it needs a graphical session.
- ``just measure-library``, ``just library-locking`` and ``just beets-plugins``
  measure the library layer: loading and querying the library, writing to it
  while ``beet`` does, and loading the beets plugins.
- ``just check`` runs the checks CI runs (ruff, mypy, pytest, REUSE, typos, …);
  tools that aren't installed are skipped locally.
- ``just test-display`` runs the tests that open windows, under Xvfb: smoke
  tests that start Roquette, play and scroll each module, hand a second start
  over to a running Roquette, and drive it through MPRIS. ``python3 -m
  tests.playable DIR`` makes the small library it plays, with generated FLAC
  files, for ``BEETSDIR=DIR/beets``.

The beets plugin ``roquette`` is in ``beetsplug/``; the development copy's config
loads it from the checkout.

License
-------

Roquette is licensed under the MIT license and follows the
`REUSE specification <https://reuse.software/>`_; see ``LICENSES/`` and the
headers of the files. The covers in the screenshots belong to their owners.
