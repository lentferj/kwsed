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

"""vinsynlib 0.7.0: the busy popup, help modal and status palette are shared."""

from __future__ import annotations

from pathlib import Path

from kwsed import statusline
from vinsynlib.ui import status as shared

ROOT = Path(__file__).resolve().parents[1]


def test_the_unused_copies_are_gone() -> None:
    for name in (
        "kwsed/busy.py",
        "kwsed/helpmodal.py",
        "tests/test_busy.py",
        "tests/test_helpmodal.py",
    ):
        assert not (ROOT / name).exists(), name


def test_the_shared_popup_and_help_window_import() -> None:
    from vinsynlib.ui.busy import BusyScreen, run_busy
    from vinsynlib.ui.help import HelpModal, render_help

    assert callable(run_busy)
    assert BusyScreen.prefix == "busy"
    assert render_help((("Keys", (("q", "quit"),)),)).startswith("Keys")
    assert HelpModal.__name__ == "HelpModal"


def test_the_kwsed_phrases_stay_red() -> None:
    assert statusline.KWSED_WARNING_WORDS == (
        "no unit",
        "write gate",
        "write gate locked",
    )
    assert statusline.status_class("no unit answered on port 2") == "refused"
    assert statusline.status_class("Write Gate is closed") == "refused"


def test_the_word_lists_are_built_from_the_shared_ones() -> None:
    assert statusline.ATTENTION_WORDS is shared.ATTENTION_WORDS
    assert statusline.WARNING_WORDS == (
        shared.WARNING_WORDS + statusline.KWSED_WARNING_WORDS
    )
