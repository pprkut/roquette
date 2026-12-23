# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

from pathlib import Path

import confuse
import pytest

from roquette import __version__, app
from roquette.__main__ import main, parse_args
from roquette.settings import AudioSettings, ReplayGainSettings, SettingsError


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"roquette {__version__}\n"


def test_defaults() -> None:
    args = parse_args([])
    assert args.beets_config is None
    # The UI state's.
    assert args.module is None
    assert args.scale == 1
    assert args.autoscroll is None
    assert not args.measure
    assert args.play is None
    # The settings'.
    assert args.audio_sink is None
    assert (args.replaygain, args.replaygain_source, args.preamp) == (None,) * 3
    assert (args.audio_buffer, args.audio_latency) == (None, None)
    assert (args.repeat, args.shuffle) == (None, None)
    assert not args.list_outputs


def test_beets_config() -> None:
    assert parse_args(["--beets-config", "x.yaml"]).beets_config == Path("x.yaml")


def test_playback() -> None:
    args = parse_args(
        [
            "--play",
            "album:Foo",
            "--audio-sink",
            "pipewiresink",
            "--replaygain",
            "track",
            "--replaygain-source",
            "tags",
            "--preamp",
            "-3",
            "--audio-buffer",
            "200",
            "--audio-latency",
            "10",
            "--repeat",
            "playlist",
            "--shuffle",
            "releases",
        ]
    )
    assert args.play == "album:Foo"
    assert args.audio_sink == "pipewiresink"
    assert args.replaygain == "track"
    assert args.replaygain_source == "tags"
    assert args.preamp == -3.0
    assert (args.audio_buffer, args.audio_latency) == (200, 10)
    assert (args.repeat, args.shuffle) == ("playlist", "releases")


@pytest.mark.parametrize(
    "options",
    [
        ["--audio-buffer", "0"],
        ["--audio-buffer", "-5"],
        ["--audio-latency", "nan"],
        ["--audio-latency", "inf"],
        ["--audio-latency", "ten"],
        ["--preamp", "nan"],
        ["--preamp", "loud"],
    ],
)
def test_numbers_checked(
    options: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        parse_args(options)
    assert options[0] in capsys.readouterr().err


def test_settings_for_a_run(beets_dir: Path) -> None:
    """The command line's settings over the config's."""
    (beets_dir / "config.yaml").write_text(
        "roquette:\n"
        "  audio: {output: pulsesink, buffer: 300}\n"
        "  replaygain: {mode: track, preamp: 2}\n",
        encoding="utf-8",
    )
    _, settings = app.read_settings(parse_args([]))
    assert settings.audio == AudioSettings("pulsesink", 300.0, 100.0)
    assert settings.replaygain == ReplayGainSettings("track", "beets", 2.0)
    _, settings = app.read_settings(
        parse_args(
            [
                *("--audio-sink", " ", "--audio-latency", "20"),
                *("--replaygain", "off", "--replaygain-source", "tags"),
                *("--preamp", "-1"),
            ]
        )
    )
    assert settings.audio == AudioSettings(None, 300.0, 20.0)
    assert settings.replaygain == ReplayGainSettings("off", "tags", -1.0)
    # The latency checked against the buffer, wherever each comes from.
    with pytest.raises(SettingsError, match=r"latency \(400 ms\) .* buffer \(300"):
        app.read_settings(parse_args(["--audio-latency", "400"]))
    # A config whose latency is too large, rescued for one run.
    (beets_dir / "config.yaml").write_text(
        "roquette:\n  audio: {buffer: 50}\n", encoding="utf-8"
    )
    _, settings = app.read_settings(parse_args(["--audio-buffer", "400"]))
    assert settings.audio == AudioSettings(None, 400.0, 100.0)


def test_failed_starts_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    """In a window, where there's a display and nothing is measured."""
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert not app.shows_errors(parse_args([]))
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert app.shows_errors(parse_args([]))
    assert not app.shows_errors(parse_args(["--measure"]))
    assert not app.shows_errors(parse_args(["--autoscroll", "tree"]))


def test_settings_checked_first(
    beets_dir: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A setting roquette can't use stops it before the window is made;
    one it doesn't know is reported."""
    # Not shown in a window.
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    (beets_dir / "config.yaml").write_text(
        "roquette:\n  ui: {renderer: qt, sidebar: left}\n", encoding="utf-8"
    )
    assert main([]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "roquette: unknown setting roquette.ui.sidebar ignored",
        "roquette: in the beets config, roquette.ui.renderer: must be one of"
        " ['femtovg', 'software', 'skia', 'skia-software'], not 'qt'",
    ]
    (beets_dir / "config.yaml").write_text(
        "roquette:\n  audio: {buffer: 10}\n", encoding="utf-8"
    )
    assert main([]) == 1
    assert "roquette.audio.latency (100 ms) can't be larger than" in (
        capsys.readouterr().err
    )


def test_list_outputs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from roquette.playback import outputs

    found = [
        outputs.Output("Speakers", "pulsesink device=speakers", True),
        outputs.Output("USB DAC", 'pulsesink device="usb dac"'),
        outputs.Output("Kim's", "alsasink device='kim'"),
    ]
    monkeypatch.setattr(outputs, "list_outputs", lambda: found)
    assert main(["--list-outputs"]) == 0
    printed = capsys.readouterr().out
    assert printed == (
        "Speakers (default)\n"
        "    output: 'pulsesink device=speakers'\n"
        "    --audio-sink 'pulsesink device=speakers'\n"
        "USB DAC\n"
        "    output: 'pulsesink device=\"usb dac\"'\n"
        "    --audio-sink 'pulsesink device=\"usb dac\"'\n"
        "Kim's\n"
        "    output: 'alsasink device=''kim'''\n"
        "    --audio-sink 'alsasink device='\"'\"'kim'\"'\"''\n"
        "\n"
        "An output: line goes in the audio: part of the beets config's"
        " roquette: section.\n"
    )
    # Each output: line is the setting, as YAML reads it.
    settings = [line for line in printed.splitlines() if "output: '" in line]
    for line, output in zip(settings, found, strict=True):
        root = confuse.RootView([])
        root.set(confuse.yaml_util.load_yaml_string(line.strip(), "test"))
        assert root["output"].get() == output.sink
    monkeypatch.setattr(outputs, "list_outputs", lambda: [])
    assert main(["--list-outputs"]) == 0
    assert capsys.readouterr().out == "No audio outputs found.\n"


def test_measuring() -> None:
    args = parse_args(["--measure", "--autoscroll", "covers", "--scale", "10"])
    assert args.measure
    assert args.autoscroll == "covers"
    assert args.scale == 10
    assert parse_args(["--autoscroll", "playlist"]).autoscroll == "playlist"


def test_measured_runs_leave_the_ui_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from roquette.settings import state

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    path = tmp_path / "roquette" / state.FILE_NAME
    state.write(path, state.UiState(module="covers"))
    assert app.read_ui_state(parse_args([])) == (state.UiState(module="covers"), path)
    for args in (["--measure"], ["--autoscroll", "tree"]):
        assert app.read_ui_state(parse_args(args)) == (state.UiState(), None)
