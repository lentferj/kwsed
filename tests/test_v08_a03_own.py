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

"""Factory regressions: Path-opened stores get the default backup directory."""

from pathlib import Path

from kws import syxdb
from kwsed import libraryscreen


def test_path_opened_store_gets_default_backup_dir(tmp_path: Path) -> None:
    library = syxdb.SyxLibrary(tmp_path / "lib.db")  # type: ignore[arg-type]
    try:
        screen = libraryscreen.build_library_screen(library)
        provider = screen._backup_dir
        assert provider is not None
        assert provider() == tmp_path / "backups"
    finally:
        library.close()
