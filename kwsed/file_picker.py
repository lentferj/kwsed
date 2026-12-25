# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  kwsed contributors
#
# This file is part of kwsed.
#
# kwsed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
#
# kwsed is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.

"""The import file browser, as the shared picker.

The screen is ``vinsynlib.ui.picker.FilePickerScreen`` (one directory at
a time, typing filters the listing, ``⌫`` erases the filter or with an
empty filter opens the parent folder, ``home`` returns to the start
folder, ``r`` re-reads, ``ctrl+d`` answers with the current folder where
folders are allowed, every file is listed with the importers' suffixes
first); this module only fixes kwsed's suffixes and default title.
"""

from vinsynlib.ui import picker as _picker
from vinsynlib.ui.picker import start_folder

__all__ = ["PRIORITY_SUFFIXES", "FilePickerScreen", "start_folder"]

#: Extensions the importers understand, sorted ahead of every other file.
#: They are still listed with a name like any other; the suffix only
#: decides the order.
PRIORITY_SUFFIXES = (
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


class FilePickerScreen(_picker.FilePickerScreen):
    """Choose an import file, one directory at a time."""

    def __init__(
        self,
        *,
        start: str = "",
        title: str = "Open an import file",
        start_row: int = 0,
        allow_directories: bool = False,
    ) -> None:
        super().__init__(
            start=start,
            title=title,
            start_row=start_row,
            allow_directories=allow_directories,
            priority_suffixes=PRIORITY_SUFFIXES,
        )
