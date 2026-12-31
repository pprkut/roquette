# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""scripts/dev-library.py, on a config of the tests' own."""

import subprocess
import sys
from pathlib import Path

from confuse import yaml_util

from tests.conftest import Library

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "dev-library.py"


def test_no_credentials_in_the_copy(
    library: Library, beets_dir: Path, tmp_path: Path
) -> None:
    """Development mustn't scrobble to the user's accounts."""
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as config:
        config.write(
            "listenbrainz: {token: secret-1, username: secret-2}\n"
            "lastfm: {user: secret-3, api_key: secret-4, api_secret: secret-5}\n"
            "roquette:\n"
            "  replaygain: {mode: track}\n"
            "  scrobbling: {listenbrainz: yes, lastfm: yes}\n"
        )
    target = tmp_path / "dev"
    result = subprocess.run(
        [sys.executable, "-I", SCRIPT, "--source", beets_dir, "--target", target],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    text = (target / "config.yaml").read_text(encoding="utf-8")
    assert "secret" not in text
    copied = yaml_util.load_yaml_string(text, "the copy")
    # beets' plugin doesn't load without one.
    assert copied["listenbrainz"]["token"]
    assert copied["roquette"] == {
        "replaygain": {"mode": "track"},
        "library": {"writable": True},
    }
