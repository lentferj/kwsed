# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  kwsed contributors
#
# This file is part of kwsed.
#
# kwsed is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software
# Foundation, either version 2 of the License, or (at your option) any later
# version.
#
# kwsed is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.
#
# This module's behaviour and public API are ported from tg500ed.ui.status
# (tg500ed, GPL-2.0-or-later), adapted to Wavestation terminology.  Nothing
# here knows about MIDI, the bridge, stores or Textual, so it can move to
# ``vinsynlib`` unchanged.

"""One status palette for the TUI: attention vs refusal.

A status line is either ordinary, a transient operation the user should
notice (connecting, scanning, reading, loading, probing), or a refusal or
failure.  The screens share this classifier so the same sentence is
coloured the same way everywhere; each screen only supplies the CSS for the
``attention`` and ``refused`` classes.
"""

from __future__ import annotations

__all__ = ["ATTENTION_WORDS", "WARNING_WORDS", "status_class"]

#: Work is in progress; the user should not think the app is idle.
ATTENTION_WORDS: tuple[str, ...] = (
    "connecting",
    "scanning",
    "reading",
    "reloading",
    "loading",
    "importing",
    "resolving",
    "probing",
    "preparing",
    "writing",
    "taking",
    "checking",
    "cancelling",
    "please wait",
    "still resolving",
    "found ",
    "staging",
    "waiting",
)

#: Something was refused or failed; this is the red alarm.
WARNING_WORDS: tuple[str, ...] = (
    "refused",
    "failed",
    "failure",
    "error",
    "locked",
    "offline",
    "cannot",
    "no unit",
    "write gate",
    "write gate locked",
    "mismatch",
    "timeout",
    "not ready",
    "not armed",
    "missing",
    "unsupported",
    "incomplete",
    "corrupt",
    "truncated",
)


def status_class(
    text: str,
    *,
    refused: bool = False,
    attention: bool = False,
) -> str:
    """Return ``"refused"``, ``"attention"`` or ``""`` for a status line.

    Explicit flags win over the wording so a caller can force a red refusal
    or an orange operation (``refused`` takes precedence over ``attention``).
    Otherwise a refusal word is checked first: a sentence such as
    "import refused: reading ..." must stay red.  Matching is a
    case-insensitive substring search.  Non-string input is coerced with
    ``str()``.
    """
    if refused:
        return "refused"
    if attention:
        return "attention"
    lowered = str(text).lower()
    if any(word in lowered for word in WARNING_WORDS):
        return "refused"
    if any(word in lowered for word in ATTENTION_WORDS):
        return "attention"
    return ""
