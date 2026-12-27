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

"""Fresh dependency checks, malformed state, hidden references and alternatives."""

import sqlite3
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from kws import libcodec, syxdb
from tests.test_libraryscreen import make_patch, make_performance


@pytest.mark.parametrize("hidden", [False, True])
def test_late_reference_and_deleted_target_are_rechecked(
    tmp_path: Path, hidden: bool
) -> None:
    from kwsed.libraryadapters import make_discard_guard

    patch = libcodec.encode_patch_row(make_patch("Invented"))
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        target_id = library.insert_record(patch, kind="patch")
        target = library.get(target_id)
        assert target is not None
        guard = make_discard_guard(library)
        assert guard(target) is None
        perf = libcodec.canonicalize_performance(
            make_performance("Scene", parts=((0, 0),)),
            resolve_patch=lambda _b, _p: bytes.fromhex(target.sound_digest),
        )
        perf_id = library.insert_record(perf, kind="performance")
        if hidden:
            library.hide(perf_id)
        assert guard(target) == "patch is required by a stored performance"
        # A stale UI object must not keep guarding its former digest.
        changed = bytearray(make_patch("Changed"))
        changed[20] = 12
        library.set_record(target_id, libcodec.encode_patch_row(bytes(changed)))
        assert guard(target) is None
        library.discard(target_id)
        assert guard(target) == "record no longer exists"


@pytest.mark.parametrize("failure", ["store", "version", "incomplete", "unknown-ref"])
def test_unprovable_performance_dependency_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from kwsed.libraryadapters import make_discard_guard

    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        target_id = library.insert_record(
            libcodec.encode_patch_row(make_patch()), kind="patch"
        )
        target = library.get(target_id)
        assert target is not None
        perf = libcodec.canonicalize_performance(
            make_performance(), resolve_patch=lambda _b, _p: None
        )
        perf_id = library.insert_record(perf, kind="performance")
        stored = library.get(perf_id)
        assert stored is not None
        rows = library.list_records(inactive=True)
        if failure == "store":
            monkeypatch.setattr(
                library,
                "list_records",
                Mock(side_effect=sqlite3.OperationalError("busy")),
            )
        else:
            data = bytearray(perf)
            if failure == "version":
                data[0] = 255
            elif failure == "incomplete":
                data[1] |= libcodec.FLAG_INCOMPLETE
            else:
                data[libcodec.HEADER_SIZE + len(make_performance())] = 255
            rows = [
                replace(row, record=bytes(data)) if row.id == perf_id else row
                for row in rows
            ]
            monkeypatch.setattr(library, "list_records", Mock(return_value=rows))
        assert (
            make_discard_guard(library)(target)
            == "cannot check performance dependencies"
        )
        assert library.get(target_id) is not None


def test_incomplete_alternative_does_not_release_last_patch(tmp_path: Path) -> None:
    from kwsed.libraryadapters import make_discard_guard

    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch = libcodec.encode_patch_row(make_patch())
        target_id = library.insert_record(patch, kind="patch")
        target = library.get(target_id)
        assert target is not None
        perf = libcodec.canonicalize_performance(
            make_performance(parts=((0, 0),)),
            resolve_patch=lambda _b, _p: bytes.fromhex(target.sound_digest),
        )
        library.insert_record(perf, kind="performance")
        incomplete = libcodec.encode_patch_row(
            make_patch(), flags=libcodec.FLAG_INCOMPLETE
        )
        library.insert_record(incomplete, kind="patch")
        assert make_discard_guard(library)(target) == (
            "patch is required by a stored performance"
        )


def test_invalid_target_refuses_and_exports_are_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kwsed import libraryadapters as adapters

    assert set(adapters.__all__) == {
        "similar_provider",
        "compare_pair_lines",
        "make_discard_guard",
    }
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        row_id = library.insert_record(
            libcodec.encode_patch_row(make_patch()), kind="patch"
        )
        row = library.get(row_id)
        assert row is not None
        monkeypatch.setattr(library, "get", lambda _id: replace(row, record=b"broken"))
        assert adapters.make_discard_guard(library)(row) == (
            "cannot check performance dependencies"
        )
