# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The `roquette:` section of the beets config."""

import re
from pathlib import Path

import confuse
import pytest
from beets import config

from beetsplug.roquette import DEFAULTS
from roquette.library.config import read_config
from roquette.settings import (
    AudioSettings,
    ReplayGainSettings,
    ScrobblingSettings,
    SettingsError,
    UiSettings,
    read_settings,
    unknown_settings,
)


def section(yaml: str = "") -> confuse.ConfigView:
    """The `roquette:` section of a config of `yaml`, over the defaults."""
    root = confuse.RootView([])
    if yaml:
        root.set(confuse.yaml_util.load_yaml_string(yaml, "test"))
    root["roquette"].add(DEFAULTS)
    return root["roquette"]


def test_defaults() -> None:
    settings = read_settings(section())
    assert settings.ui == UiSettings("femtovg", "left")
    assert settings.audio == AudioSettings(None, 400.0, 100.0)
    assert settings.replaygain == ReplayGainSettings("auto", "beets", 4.0)
    assert settings.scrobbling == ScrobblingSettings()


def test_scrobbling() -> None:
    """With what beets' plugins have in their sections; a token alone
    turns nothing on."""
    beets = (
        "listenbrainz: {token: ' the-token ', username: me}\n"
        "lastfm: {api_key: 1234, api_secret: the-secret}\n"
    )
    off = read_settings(section(beets)).scrobbling
    assert off == ScrobblingSettings(False, False, "the-token", "1234", "the-secret")
    on = "roquette:\n  scrobbling: {listenbrainz: yes, lastfm: yes}\n"
    scrobbling = read_settings(section(beets + on)).scrobbling
    assert scrobbling.listenbrainz and scrobbling.lastfm
    # Nothing prints them by accident.
    assert "the-" not in repr(scrobbling)


@pytest.mark.parametrize(
    ("yaml", "message"),
    [
        (
            "listenbrainz: yes",
            "roquette.scrobbling.listenbrainz: needs listenbrainz.token",
        ),
        ("lastfm: yes", "roquette.scrobbling.lastfm: needs lastfm.api_key"),
        ("lastfm: maybe", "roquette.scrobbling.lastfm"),
    ],
)
def test_scrobbling_needs(yaml: str, message: str) -> None:
    beets = "listenbrainz: {token: ''}\n"
    with pytest.raises(SettingsError, match=message):
        read_settings(section(f"{beets}roquette:\n  scrobbling: {{{yaml}}}\n"))


def test_from_the_beets_config(beets_dir: Path) -> None:
    """Through the beets config, with the plugin's defaults."""
    (beets_dir / "config.yaml").write_text(
        "roquette:\n  replaygain:\n    preamp: -1.5\n", encoding="utf-8"
    )
    read_config()
    settings = read_settings(config["roquette"])
    assert settings.replaygain == ReplayGainSettings("auto", "beets", -1.5)
    assert settings.ui.renderer == "femtovg"


def test_values() -> None:
    settings = read_settings(
        section(
            "roquette:\n"
            "  ui: {renderer: skia-software, playlist_side: right}\n"
            "  audio:\n"
            "    output: ' pulsesink device=\"usb dac\" '\n"
            "    buffer: 200.5\n"
            "    latency: 200.5\n"
            "  replaygain: {mode: album, source: tags, preamp: 0}\n"
        )
    )
    assert settings.ui == UiSettings("skia-software", "right")
    assert settings.audio == AudioSettings('pulsesink device="usb dac"', 200.5, 200.5)
    assert settings.replaygain == ReplayGainSettings("album", "tags", 0.0)


@pytest.mark.parametrize("yaml", ["mode: off", "mode: 'off'", "mode: no"])
def test_replaygain_off(yaml: str) -> None:
    """YAML 1.1 reads an unquoted off (or no) as false."""
    settings = read_settings(section(f"roquette:\n  replaygain:\n    {yaml}\n"))
    assert settings.replaygain.mode == "off"


@pytest.mark.parametrize("output", ["''", "'  '", "~"])
def test_no_output(output: str) -> None:
    settings = read_settings(section(f"roquette:\n  audio:\n    output: {output}\n"))
    assert settings.audio.output is None


@pytest.mark.parametrize(
    ("yaml", "message"),
    [
        (
            "ui: {renderer: qt}",
            re.escape(
                "roquette.ui.renderer: must be one of ['femtovg', 'software',"
                " 'skia', 'skia-software'], not 'qt'"
            ),
        ),
        ("ui: {playlist_side: Left}", "roquette.ui.playlist_side: must be one of"),
        ("replaygain: {mode: yes}", "roquette.replaygain.mode: must be one of"),
        ("replaygain: {source: files}", "roquette.replaygain.source: must be one of"),
        (
            "replaygain: {preamp: 4 dB}",
            "roquette.replaygain.preamp: must be a number, not '4 dB'",
        ),
        ("replaygain: {preamp: yes}", "roquette.replaygain.preamp: must be a number"),
        ("replaygain: {preamp: .nan}", "roquette.replaygain.preamp: must be finite"),
        ("audio: {output: 3}", "roquette.audio.output: must be a string"),
        (
            "audio: {buffer: 0}",
            r"roquette.audio.buffer: must be above 0 \(milliseconds\), not 0",
        ),
        ("audio: {latency: -10}", "roquette.audio.latency: must be above 0"),
        ("ui: left", "roquette.ui"),
    ],
)
def test_checked(yaml: str, message: str) -> None:
    with pytest.raises(SettingsError, match=message):
        read_settings(section(f"roquette:\n  {yaml}\n"))


def test_unknown_settings() -> None:
    view = section(
        "roquette:\n"
        "  replaygain: {pre_amp: 4, mode: track}\n"
        "  library: {writable: yes}\n"
        "  sidebar: right\n"
        "  ui: left\n"
    )
    assert unknown_settings(view) == ["roquette.replaygain.pre_amp", "roquette.sidebar"]
    assert unknown_settings(section()) == []
    # A section that isn't a mapping is reported when it's read.
    assert unknown_settings(section("roquette: right\n")) == []


def test_the_readme_has_the_defaults() -> None:
    """README.rst lists the settings with the plugin's defaults."""
    readme = Path(__file__).resolve().parent.parent / "README.rst"
    text = readme.read_text(encoding="utf-8")
    block = text.split("These are the defaults::\n\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line and not line.startswith(" "):
            break
        lines.append(line[4:])
    root = confuse.RootView([])
    root.set(confuse.yaml_util.load_yaml_string("\n".join(lines), "README"))
    listed = root["roquette"].get()
    documented = ("ui", "audio", "replaygain", "scrobbling")
    assert listed == {key: DEFAULTS[key] for key in documented}
