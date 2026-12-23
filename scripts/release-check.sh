#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT
#
# Checks that a release's version is the same everywhere it's written:
# roquette/__init__.py, the newest release in the AppStream metadata and,
# if given, the tag (v and the version). Prints the version.
#
# A development version (0.2.0.dev0) needs no release in the metadata,
# and can't be tagged.
#
# Usage: scripts/release-check.sh [TAG]

set -euo pipefail

cd "$(dirname "$0")/.."
tag=${1:-}
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' roquette/__init__.py)
metainfo=$(grep -o -m 1 '<release [^>]*version="[^"]*"' data/io.github.pprkut.roquette.metainfo.xml \
    | sed 's/.*version="\([^"]*\)"/\1/' || true)

failed=false
fail() {
    echo "$1" >&2
    failed=true
}
if [[ -z "$version" ]]; then
    fail "no __version__ in roquette/__init__.py"
elif [[ "$version" == *.dev* ]]; then
    [[ -z "$tag" ]] || fail "$version is a development version, not one to release"
elif [[ -z "$metainfo" ]]; then
    fail "no <release version=\"...\"> in the AppStream metadata"
elif [[ "$metainfo" != "$version" ]]; then
    fail "the AppStream metadata's newest release is $metainfo, roquette's version $version"
fi
if [[ -n "$tag" && "$tag" != "v$version" ]]; then
    fail "the tag $tag isn't v$version"
fi
if $failed; then
    exit 1
fi
echo "$version"
