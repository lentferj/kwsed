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

"""The issue trackers record the vinsynlib 0.7.0 adoption."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_todo_32_is_closed() -> None:
    todo = (ROOT / "TODO.md").read_text(encoding="utf-8")
    section = _flat(
        _section(todo, "## 32. vinsynlib 0.7 upstreaming of generic modules")
    )
    assert "**Status:** closed — kwsed adopted vinsynlib 0.7.0." in section
    assert "**Blocked on:** nothing (done)." in section


def test_todo_30_names_the_shared_helpers() -> None:
    todo = (ROOT / "TODO.md").read_text(encoding="utf-8")
    section = _flat(_section(todo, "## 30. Library TUI wiring and app split"))
    assert "`vinsynlib.ui.busy`, `vinsynlib.ui.help`" in section
    assert "project-local busy/help/statusline" not in section


def test_the_notes_record_the_adoption() -> None:
    notes = (ROOT / "docs" / "RESOLUTION_NOTES.md").read_text(encoding="utf-8")
    assert "### vinsynlib 0.7.0 adoption" in notes
    adoption = _flat(_section(notes, "### vinsynlib 0.7.0 adoption"))
    assert "`vinsynlib[ui]>=0.7.1`" in adoption
    assert "Upstream the generic staged modules" not in notes
