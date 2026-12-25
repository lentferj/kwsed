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

"""The picker module keeps no copy of the screen; callers stay untouched."""

from __future__ import annotations

import inspect
from pathlib import Path

from kwsed import file_picker
from vinsynlib.ui import picker

ROOT = Path(__file__).resolve().parents[1]


def test_no_copy_of_the_screen_remains() -> None:
    source = inspect.getsource(file_picker)
    for name in ("def _read_entries", "def on_key", "def action_open", "BINDINGS"):
        assert name not in source
    assert file_picker.start_folder is picker.start_folder
    assert file_picker.__all__ == [
        "PRIORITY_SUFFIXES",
        "FilePickerScreen",
        "start_folder",
    ]
    assert file_picker.PRIORITY_SUFFIXES == (
        ".syx",
        ".sysex",
        ".mid",
        ".midi",
        ".sqs",
        ".lib",
        ".img",
        ".zip",
        ".bnk",
    )


def test_the_app_is_not_changed_by_this_card() -> None:
    source = (ROOT / "kwsed" / "app.py").read_text(encoding="utf-8")
    assert source.count("FilePickerScreen(") == 2
    assert "from kwsed.file_picker import FilePickerScreen" in source


def test_the_readme_describes_the_family_keys() -> None:
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert "typing filters the listing" in text
    assert "`home` returns to the start folder" in text
    assert "`⌫` erases the filter" in text
