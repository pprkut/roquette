# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""MPRIS: the desktop's media controls and media keys.

`model` is what the player shows and is asked to do, in plain Python;
`service` puts it on the session bus with dbus-fast, imported once the
window is filled.
"""
