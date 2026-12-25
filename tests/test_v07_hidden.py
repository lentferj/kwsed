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

"""vinsynlib 0.7.0: hidden rows come from the shared store and index."""

from __future__ import annotations

from pathlib import Path

import pytest

from kws import libcodec as lc
from kws import syxdb
from tests.test_cli_db import _make_db, _run
from tests.test_syxdb import make_performance, patch_row
from vinsynlib import syxdb as shared


def test_hide_and_restore_report_whether_anything_changed(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        record_id = library.insert_record(patch_row("Keep"), kind="patch")
        assert library.hide(record_id) is True
        assert library.hide(record_id) is False
        assert library.restore(record_id) is True
        assert library.restore(record_id) is False


def test_list_records_and_search_can_ask_for_hidden_rows_only(
    tmp_path: Path,
) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        hidden = library.insert_record(patch_row("Bright"), kind="patch")
        library.insert_record(
            patch_row("Brite", waves=((0, 9), (0, 8), (0, 7), (0, 6))), kind="patch"
        )
        library.hide(hidden)
        assert [r.id for r in library.list_records(hidden_only=True)] == [hidden]
        assert [r.id for r in library.search("bri", hidden_only=True)] == [hidden]
        assert len(library.list_records()) == 1


def test_the_index_is_the_shared_class_and_keeps_fx(tmp_path: Path) -> None:
    base = bytearray(make_performance("Hidden FX"))
    variant = bytearray(base)
    variant[16 + 10] ^= 0x3F
    row_a = lc.canonicalize_performance(bytes(base), resolve_patch=lambda b, p: None)
    row_b = lc.canonicalize_performance(bytes(variant), resolve_patch=lambda b, p: None)
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        hidden_id = library.insert_record(row_a, kind="performance")
        library.hide(hidden_id)
        index = library.hidden_sounds(kind="performance")
    assert isinstance(index, shared.HiddenSounds)
    assert [row.id for row in index.find(row_a, "performance")] == [hidden_id]
    assert index.find(row_b, "performance") == []


@pytest.mark.parametrize(
    ("command", "first", "second"),
    [
        ("db-hide", "record {id} hidden", "record {id} was already hidden"),
    ],
)
def test_db_hide_uses_the_family_wording(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    first: str,
    second: str,
) -> None:
    db, id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")
    code, out, _err = _run([command, str(id_a), "--db", db], capsys)
    assert code == 0
    assert out.strip() == first.format(id=id_a)
    code, out, _err = _run([command, str(id_a), "--db", db], capsys)
    assert code == 0
    assert out.strip() == second.format(id=id_a)


def test_db_restore_uses_the_family_wording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db, id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")
    code, out, _err = _run(["db-restore", str(id_a), "--db", db], capsys)
    assert code == 0
    assert out.strip() == f"record {id_a} was not hidden"
    _run(["db-hide", str(id_a), "--db", db], capsys)
    code, out, _err = _run(["db-restore", str(id_a), "--db", db], capsys)
    assert code == 0
    assert out.strip() == f"record {id_a} restored"
