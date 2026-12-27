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

"""Snapshot no-op and error ownership."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from kws.syxdb import SyxLibrary


def test_memory_snapshot_is_empty(tmp_path: Path) -> None:
    with SyxLibrary(":memory:") as library:
        assert library.backup_to(tmp_path / "absent") == []
        assert not (tmp_path / "absent").exists()


def test_error_propagates_and_store_remains_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with SyxLibrary(str(tmp_path / "source.db")) as library:
        error = OSError("invented refusal")
        delegate = Mock(side_effect=error)
        monkeypatch.setattr(library._store, "backup_to", delegate)
        with pytest.raises(OSError) as caught:
            library.backup_to(tmp_path / "backup")
        assert caught.value is error
        delegate.assert_called_once_with(
            tmp_path / "backup", companions=(), force=False
        )
        assert library.count() == 0
