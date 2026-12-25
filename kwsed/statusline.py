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
# The classifier and its device-neutral word lists are vinsynlib's
# (vinsynlib.ui.status, GPL-2.0-or-later); this module adds the Wavestation
# refusal phrases.

"""One status palette for the TUI: attention vs refusal.

The classifier and its device-neutral word lists are ``vinsynlib.ui.status``;
this module adds kwsed's refusal phrases (``KWSED_WARNING_WORDS``) and binds
them.  A status line is either ordinary, a transient operation the user should
notice (connecting, scanning, reading, loading, probing), or a refusal or
failure.  The screens share this classifier so the same sentence is coloured
the same way everywhere; each screen only supplies the CSS for the
``attention`` and ``refused`` classes.
"""

from __future__ import annotations

from vinsynlib.ui import status as _shared
from vinsynlib.ui.status import ATTENTION_WORDS

__all__ = [
    "ATTENTION_WORDS",
    "KWSED_WARNING_WORDS",
    "WARNING_WORDS",
    "status_class",
]

#: The unit's own refusals, which the shared list leaves to each project.
KWSED_WARNING_WORDS: tuple[str, ...] = ("no unit", "write gate", "write gate locked")

#: The shared refusal words plus kwsed's own refusal phrases.
WARNING_WORDS: tuple[str, ...] = (*_shared.WARNING_WORDS, *KWSED_WARNING_WORDS)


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
    return _shared.status_class(
        text, refused=refused, attention=attention, warning_words=WARNING_WORDS
    )
