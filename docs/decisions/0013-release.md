<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0013 — Release automation

**Status:** proposed (2026-12-23). Built by the pull request's run of
`release.yml`; not yet released from a tag.

## Context

ren drafts its releases from tags (its decision 0020): a check of the
version, the files built by CI, checksums and build provenance, and a
draft on GitHub to publish by hand. Roquette should be released the same
way. It's pure Python, so there's nothing to build per architecture and
nothing to vendor: a release is the sdist and one wheel, which
`just package` builds and checks already.

## Decision

A workflow, `release.yml`, for tags `v*`:

- **`just release-check TAG`** (`scripts/release-check.sh`): the tag is
  `v` and the version, and the version is the same in
  `roquette/__init__.py` and the newest release of the AppStream
  metadata. Between releases the version is a development version
  (`0.2.0.dev0`), which needs no release in the metadata and can't be
  tagged.
- **`just package`**, then the wheel is installed in place of the
  checkout and started (`roquette --version`), so a file missing from it
  has a chance to show before the release.
- A last job, which runs none of roquette's or its dependencies' code,
  writes `SHA256SUMS`, attests the build provenance (`gh attestation
  verify FILE --repo pprkut/roquette`) and makes a **draft** release with
  GitHub's notes. Versions such as `0.2.0rc1` are marked as pre-releases.

**Pull requests** that change the workflow, the script, the `justfile` or
the version run it without the last job; the packages are the run's artifacts for a
week.

The tests aren't part of it: the other workflows run for the tag as for
every push. Look at them before publishing the draft.

Not now:

- **PyPI.** The name is free (2026-12-23). Uploading from the workflow
  with PyPI's trusted publishing would be one more job, but what's
  uploaded there can't be replaced, so it's a decision of its own.
- **Flatpak, AppImage:** each would have to bring GStreamer, Slint and
  beets with its plugins.

## Releasing

1. Set the version in `roquette/__init__.py` (`0.1.0`), and add the
   release to the AppStream metadata, newest first (version, date, the
   notes). `just release-check` and `just validate-data` check them. The
   README's installation names the wheel's file, with the version.
2. Tag `master` with the version (`git tag -s v0.1.0`) and push the tag.
3. When `release.yml` and the tests have run, read the draft release, add
   what the notes miss, and publish it.
4. Set the next development version (`0.2.0.dev0`).
