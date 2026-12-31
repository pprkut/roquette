<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0019 — Scrobbling (M14)

Status: proposed (2026-12-31)

## Context

M14 (`docs/PLAN.md`) tells ListenBrainz and Last.fm what's played, through
an outbox, so that listens made offline are sent later. It left two choices
open or provisional: aiohttp or httpx, and `keyring` for Last.fm's session
key.

It was built in a cloud session, against fakes only: no request has reached
either service, and no real wallet or keyring was used.

## What beets has already

Checked in beets 2.14 and 2.15, before anything was built:

- **No plugin submits listens.** `listenbrainz` (`beet lbimport`) and
  `lastimport` (`beet lastimport`) import how often each track was listened
  to; `lastgenre` and `fetchart` read from Last.fm. So the sending is
  Roquette's, and importing stays the plugins' business.
- **They don't count twice.** They import into `listenbrainz_play_count` and
  `lastfm_play_count`, not into `play_count`, which Roquette counts. They
  set the total rather than add to it. `lbimport` looks tracks up by the
  listen's `recording_mbid` first, which Roquette sends; a test feeds
  Roquette's listens to the plugin.
- **Their settings are used**: `listenbrainz.token`, and `lastfm.api_key` of
  the section the Last.fm plugins share. beets has no use for the key's
  secret, so that's new: `lastfm.api_secret`, beside it, and `beet config`
  hides it as it does the key. beets' own API key, which its plugins fall
  back to, can't be used: its secret isn't public.
- **Their HTTP isn't used**: `beetsplug._utils.requests` is private, says
  it's beets, and blocks while it tries again up to six times. `lastimport`'s
  `pylast` can scrobble, but is an optional dependency on httpx.

## Decision

### Turning it on

    roquette:
      scrobbling:
        listenbrainz: yes
        lastfm: yes

- **Two switches, off by default.** A token in the beets config may be there
  for `lbimport`; it doesn't mean that Roquette should publish what's played.
- **A service turned on without what it needs stops the start**, with the
  setting's name, as any setting that can't be used (record 0006).
- **The library may be read-only**: scrobbling writes nothing to beets.
  Measured runs don't scrobble.
- **`just dev-library` takes the credentials out of the copy.** It copied
  them before, with the rest of the config. A copy made earlier still has
  the token, but nothing turns scrobbling on there.

### What's sent

- **A listen is what counts as a play** (record 0014), with the time the
  track was started: the services' own rule. Last.fm gets no tracks of 30
  seconds or less, which it doesn't take.
- **What's playing now** is told after 5 seconds, when leaving the track
  would be a skip, on the timer that counts plays. It isn't sent again if it
  fails.
- **MusicBrainz ids** of the recording, the track, the release, its group,
  the work and the artists. Fields with another source's id (Discogs,
  Spotify) are left out: ListenBrainz refuses the listen otherwise.
- The track is read when it starts being told, and the listen is of that.

### The outbox

- **A file for each service** in the state directory, a JSON line for each
  listen, on disk before it's sent and removed once it's taken. One file for
  both would need to say which service still wants which line.
- **Trying again**: with the next listen, when the service answers again, and
  after a minute, then twice as long each time, up to an hour, or when the
  service says. No timer runs with an empty outbox.
- **Lost is only what a service says it won't take**: listens it calls
  invalid (found by sending a refused batch one by one), and those Last.fm
  ignores. Each is reported. Anything unexpected, such as a hotel's login
  page or an error in Roquette, counts as "later".
- **If Roquette ends between sending and removing**, the listen is sent again
  at the next start, with the same time. Both services are expected to take
  such a listen once; that's to be checked with them.
- **A refused account** isn't asked again until the next start. The listens
  are kept, and the reason is shown below the modules: started from the
  desktop, nobody sees stderr.

### HTTP: urllib on a thread

Neither aiohttp nor httpx, as the plan had it. Loaded into a process that has
Roquette's imports, in the container:

| | RSS, MiB | import, ms |
|---|---|---|
| urllib, with the certificates | 3 | 6 |
| aiohttp, with the certificates | 10 to 12 | 65 to 166 |
| httpx, a client | 10 to 13 | 78 to 302 |

Idle has 4 MiB left in its budget. Scrobbling makes a request every few
minutes, so there's nothing to gain from asyncio. `requests` is loaded by beets
anyway, but takes a password from `~/.netrc` over the token it's given.
Redirects aren't followed, as the token would go along.

The thread is one Python doesn't wait for when it exits. With a server that
never answers, quitting takes 0.1 s.

The modules of phase 5 that read from MusicBrainz and Wikipedia can use the
same, or decide anew if they need many requests at once.

### Last.fm's session key: the Secret Service, without `keyring`

`keyring` reaches it through SecretStorage and `cryptography`: 16 to 18 MiB.
dbus-fast is there for MPRIS, and the few calls that are needed are in
`roquette/settings/secrets.py`. The key crosses the user's own session bus
unencrypted, which the specification allows. KDE's wallet has the Secret
Service too, so `keyring`'s other backends aren't missed.

The key is read when it's first needed, so a locked wallet asks when the first
track plays, not at the start.

### `roquette --lastfm-login`

On the command line, as there's no settings dialog: it opens Last.fm in the
browser, waits for Enter, and keeps the key. `--lastfm-logout` removes it. A
running Roquette takes it over at its next start.

## Measurements

In the container, under Xvfb, M13 (b439ec4) and M14 on the fake library.
Idle after 8 s, two runs each; the start is the median of 12 in turns, with
the software renderer. This isn't `just measure`, whose runs don't scrobble:
nothing of the UI changed, so scrolling wasn't measured.

| what | M13 | M14, scrobbling off |
|---|---|---|
| femtovg: idle RSS, MiB | 297.2, 296.4 | 296.4, 297.0 |
| femtovg: idle PSS, MiB | 209.1, 207.4 | 208.5, 208.0 |
| software: idle RSS, MiB | 153.6, 152.8 | 152.8, 152.6 |
| idle CPU, % | 0.0 | 0.0 to 0.1 |
| window created, ms | 244 | 247 |
| library loaded, ms | 378 | 382 |

After four tracks were played and scrobbled to a server on the same machine,
with the software renderer, two runs each:

| what | off | on |
|---|---|---|
| RSS, MiB | 154.1, 154.1 | 157.9, 157.8 |
| threads | 10 | 11 |

- **Off, it costs nothing** that can be told from the runs' spread.
- **On, it's about 4 MiB**, mostly the certificates. Added to M13's 231 MiB on
  the desktop, that's right at the budget of 235.

## Consequences and open issues

- **Nothing was tried with the services themselves**, nor with KDE's wallet.
- **`just measure` on the desktop** is still to be done, and idle with
  scrobbling on.
- **Last.fm needs an API account**, which its owner registers. Other players
  have theirs in the source; Roquette could, instead of each user having to
  get one.
- **Another program that scrobbles from MPRIS** would send the same listens
  again.
- **beets' `lbimport` leaves out listens without a release**, so singletons
  without an album aren't imported.
