# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""roquette's settings: the `roquette:` section of the beets config.

The defaults are the roquette beets plugin's (`beetsplug.roquette.DEFAULTS`),
which `roquette.library.config.read_config` adds whether the config loads
the plugin or not. The settings are read once, at the start, and checked
here: a value that isn't one of the choices, or not a number where one
is needed, stops roquette with the setting's name and what's wrong with
it. Names the section doesn't have are reported, as they're likely typos.

They're edited by hand in the beets config for now (docs/PLAN.md, M4);
a change takes effect at the next start.
"""

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import confuse

from beetsplug.roquette import DEFAULTS

# The Slint renderers of the winit backend (docs/decisions/0001-ui-toolkit.md).
RENDERERS = ("femtovg", "software", "skia", "skia-software")
SIDES = ("left", "right")
REPLAYGAIN_MODES = ("auto", "track", "album", "off")
REPLAYGAIN_SOURCES = ("beets", "tags")


class SettingsError(Exception):
    """A setting with a value roquette can't use; the message names it."""


@dataclass(frozen=True, slots=True)
class UiSettings:
    renderer: str
    # "left" or "right".
    playlist_side: str


@dataclass(frozen=True, slots=True)
class AudioSettings:
    # A GStreamer sink description, or None for autoaudiosink's choice.
    output: str | None
    # In milliseconds.
    buffer: float
    latency: float


@dataclass(frozen=True, slots=True)
class ReplayGainSettings:
    mode: str
    source: str
    # In dB.
    preamp: float


@dataclass(frozen=True, slots=True)
class ScrobblingSettings:
    """What the services need is outside of roquette's section, where
    beets' plugins for them have it; None if it isn't there."""

    listenbrainz: bool = False
    lastfm: bool = False
    # `listenbrainz.token`.
    listenbrainz_token: str | None = field(default=None, repr=False)
    # `lastfm.api_key`, and `lastfm.api_secret`, which beets has no use for.
    lastfm_api_key: str | None = field(default=None, repr=False)
    lastfm_api_secret: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Settings:
    ui: UiSettings
    audio: AudioSettings
    replaygain: ReplayGainSettings
    scrobbling: ScrobblingSettings = field(default_factory=ScrobblingSettings)


def read_settings(section: confuse.ConfigView) -> Settings:
    """The settings of the `roquette:` section; raises `SettingsError`."""
    try:
        ui, audio, replaygain = (
            section["ui"],
            section["audio"],
            section["replaygain"],
        )
        settings = Settings(
            UiSettings(
                ui["renderer"].get(confuse.Choice(RENDERERS)),
                ui["playlist_side"].get(confuse.Choice(SIDES)),
            ),
            AudioSettings(
                _output(audio["output"]),
                _duration(audio["buffer"]),
                _duration(audio["latency"]),
            ),
            ReplayGainSettings(
                _off(replaygain["mode"], REPLAYGAIN_MODES),
                replaygain["source"].get(confuse.Choice(REPLAYGAIN_SOURCES)),
                _number(replaygain["preamp"]),
            ),
            _scrobbling(section),
        )
    except confuse.ConfigError as error:
        raise SettingsError(str(error)) from error
    # That the latency isn't larger than the buffer is checked with the
    # command line's values (`roquette.app.with_arguments`).
    return settings


def unknown_settings(section: confuse.ConfigView) -> list[str]:
    """The names in the section that roquette doesn't have, such as
    `roquette.replaygain.pre_amp`; for warnings."""
    try:
        return list(_unknown(section, DEFAULTS))
    except confuse.ConfigError:
        # A section that isn't a mapping is reported when it's read.
        return []


def _unknown(view: confuse.ConfigView, known: Mapping[str, Any]) -> Iterator[str]:
    # Not `in view`: a list view would iterate over its items.
    for key in view.keys():  # noqa: SIM118
        if key not in known:
            yield view[key].name
        elif isinstance(known[key], Mapping) and isinstance(view[key].get(), dict):
            yield from _unknown(view[key], known[key])


def _scrobbling(section: confuse.ConfigView) -> ScrobblingSettings:
    view = section["scrobbling"]
    beets = section.root()
    settings = ScrobblingSettings(
        view["listenbrainz"].get(bool),
        view["lastfm"].get(bool),
        _secret(beets["listenbrainz"]["token"]),
        _secret(beets["lastfm"]["api_key"]),
        _secret(beets["lastfm"]["api_secret"]),
    )
    for wanted, needed, value in [
        ("listenbrainz", "listenbrainz.token", settings.listenbrainz_token),
        ("lastfm", "lastfm.api_key", settings.lastfm_api_key),
        ("lastfm", "lastfm.api_secret", settings.lastfm_api_secret),
    ]:
        if getattr(settings, wanted) and value is None:
            raise confuse.ConfigValueError(f"{view[wanted].name}: needs {needed}")
    return settings


def _secret(view: confuse.ConfigView) -> str | None:
    """A key or token; errors don't show it."""
    if not view.exists():
        return None
    value = view.get()
    # YAML has one of digits only as a number.
    return (str(value).strip() or None) if value is not None else None


def _number(view: confuse.ConfigView) -> float:
    value = view.get()
    # YAML's yes and no are numbers to Python.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise confuse.ConfigTypeError(f"{view.name}: must be a number, not {value!r}")
    if not math.isfinite(value):
        raise confuse.ConfigValueError(f"{view.name}: must be finite, not {value!r}")
    return float(value)


def _duration(view: confuse.ConfigView) -> float:
    value = _number(view)
    if value <= 0:
        raise confuse.ConfigValueError(
            f"{view.name}: must be above 0 (milliseconds), not {value:g}"
        )
    return value


def _output(view: confuse.ConfigView) -> str | None:
    value = view.get(confuse.Optional(confuse.String()))
    return value.strip() or None if value is not None else None


def _off(view: confuse.ConfigView, choices: Sequence[str]) -> str:
    # An unquoted `off` is false to YAML 1.1, which beets reads.
    if view.get() is False:
        return "off"
    return str(view.get(confuse.Choice(choices)))
