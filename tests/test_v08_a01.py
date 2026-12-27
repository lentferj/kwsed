# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026 kwsed contributors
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

"""Shared snapshots through the instrument binding; invented rows only."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from kws import libcodec
from kws.syxdb import SyxLibrary
from tests.test_libraryscreen import make_patch


def test_delegates_arguments_and_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with SyxLibrary(str(tmp_path / "source.db")) as library:
        result = [(tmp_path / "a", tmp_path / "b")]
        delegate = Mock(return_value=result)
        monkeypatch.setattr(library._store, "backup_to", delegate)
        destination = tmp_path / "backup"
        companions = (tmp_path / "extra.json",)
        assert (
            library.backup_to(destination, companions=companions, force=True) is result
        )
        delegate.assert_called_once_with(destination, companions=companions, force=True)


def test_open_library_snapshot_preserves_rows(tmp_path: Path) -> None:
    path = tmp_path / "source.db"
    with SyxLibrary(str(path)) as library:
        record = libcodec.encode_patch_row(make_patch("Invented"))
        row_id = library.insert_record(record, kind="patch", rating=4, note="memo")
        library.hide(row_id)
        copied = library.backup_to(tmp_path / "snapshots")
        assert len(copied) == 1
        assert Path(copied[0][0]) == path
        with SyxLibrary(str(copied[0][1])) as snapshot:
            row = snapshot.get(row_id)
            assert row is not None
            assert row.record == record and row.note == "memo" and row.rating == 4
            assert not row.active
        assert library.count(inactive=True) == 1
