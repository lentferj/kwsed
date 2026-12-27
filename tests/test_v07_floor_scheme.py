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

"""vinsynlib 0.7.0: the dependency floor and the shared digest-scheme stamp.

Existing libraries carry ``kwsed_digest_scheme = canonical-1``; the codec must
name exactly that, or every library would re-index on its next open.
"""

from __future__ import annotations

import sqlite3
import tomllib
from pathlib import Path

import pytest

import vinsynlib
from kws import syxdb
from kws.libcodec import CODEC, WavestationCodec
from kwsed import entry
from tests.test_syxdb import patch_row
from vinsynlib import syxdb as shared

ROOT = Path(__file__).resolve().parents[1]


def _count_reindex(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = shared.SyxLibrary.reindex

    def counting(self: shared.SyxLibrary) -> int:
        count = original(self)
        calls.append(count)
        return count

    monkeypatch.setattr(shared.SyxLibrary, "reindex", counting)
    return calls


def test_the_dependency_floor_is_vinsynlib_080_with_the_ui_extra() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = data["project"]["dependencies"]
    assert "vinsynlib[ui]>=0.8.0" in dependencies
    assert "textual>=0.80" in dependencies
    assert not [d for d in dependencies if d.startswith("vinsynlib>=")]


def test_the_start_up_guard_asks_for_080(monkeypatch: pytest.MonkeyPatch) -> None:
    assert entry.MINIMUM == (0, 8, 0)
    assert entry.SOURCE == "vinsynlib[ui]>=0.8.0"
    monkeypatch.setattr(vinsynlib, "__version__", "0.7.1")
    problem = entry._diagnose("kwsed")
    assert problem is not None
    assert "0.8.0" in problem
    assert "0.7.1" in problem
    monkeypatch.setattr(vinsynlib, "__version__", "0.8.0")
    assert entry._diagnose("kwsed") is None


def test_the_codec_names_the_existing_scheme() -> None:
    assert WavestationCodec.digest_scheme == "canonical-1"
    assert WavestationCodec.digest_scheme_key == "kwsed_digest_scheme"
    assert CODEC.digest_scheme == "canonical-1"


def test_a_library_already_stamped_is_not_reindexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = str(tmp_path / "lib.db")
    with syxdb.SyxLibrary(path) as library:
        library.insert_record(patch_row("One"), kind="patch")
    calls = _count_reindex(monkeypatch)
    with syxdb.SyxLibrary(path) as again:
        assert again.count() == 1
    assert calls == []


def test_a_library_without_the_stamp_is_reindexed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = str(tmp_path / "lib.db")
    with syxdb.SyxLibrary(path) as library:
        record_id = library.insert_record(patch_row("One"), kind="patch")
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "UPDATE records SET sound_digest = 'stale' WHERE id = ?", (record_id,)
        )
        connection.execute("DELETE FROM library_meta WHERE key = 'kwsed_digest_scheme'")
        connection.commit()
    finally:
        connection.close()
    calls = _count_reindex(monkeypatch)
    with syxdb.SyxLibrary(path) as reopened:
        row = reopened.get(record_id)
    assert calls == [1]
    assert row is not None
    assert row.sound_digest == syxdb.sound_digest(row.record, row.kind)
    with syxdb.SyxLibrary(path):
        pass
    assert calls == [1]
