# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""scripts/release-check.sh, on a checkout made up of the files it reads."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "release-check.sh"


def _check(
    root: Path, version: str, releases: list[str], tag: str = ""
) -> subprocess.CompletedProcess[str]:
    for name in ("scripts", "roquette", "data"):
        (root / name).mkdir()
    script = shutil.copy(SCRIPT, root / "scripts")
    (root / "roquette/__init__.py").write_text(f'__version__ = "{version}"\n')
    entries = "".join(
        f'    <release date="2027-01-01" version="{release}"/>\n'
        for release in releases
    )
    (root / "data/io.github.pprkut.roquette.metainfo.xml").write_text(
        f"<component>\n  <releases>\n{entries}  </releases>\n</component>\n"
    )
    return subprocess.run([script, tag], capture_output=True, text=True)


@pytest.mark.parametrize(
    ("version", "releases", "tag"),
    [
        ("0.2.0", ["0.2.0", "0.1.0"], "v0.2.0"),
        ("0.2.0rc1", ["0.2.0rc1"], "v0.2.0rc1"),
        ("0.2.0", ["0.2.0"], ""),
        ("0.2.0.dev0", ["0.1.0"], ""),
        ("0.1.0.dev0", [], ""),
    ],
)
def test_prints_the_version(
    tmp_path: Path, version: str, releases: list[str], tag: str
) -> None:
    result = _check(tmp_path, version, releases, tag)
    assert (result.returncode, result.stdout) == (0, f"{version}\n"), result.stderr


@pytest.mark.parametrize(
    ("version", "releases", "tag", "message"),
    [
        ("0.2.0", ["0.2.0"], "v0.3.0", "the tag v0.3.0 isn't v0.2.0"),
        ("0.2.0", ["0.2.0"], "0.2.0", "the tag 0.2.0 isn't v0.2.0"),
        ("0.2.0", ["0.1.0"], "v0.2.0", "newest release is 0.1.0"),
        ("0.2.0", [], "v0.2.0", "no <release"),
        ("0.2.0.dev0", ["0.1.0"], "v0.2.0.dev0", "a development version"),
    ],
)
def test_refuses(
    tmp_path: Path, version: str, releases: list[str], tag: str, message: str
) -> None:
    result = _check(tmp_path, version, releases, tag)
    assert result.returncode == 1
    assert result.stdout == ""
    assert message in result.stderr
