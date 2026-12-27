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

"""Wavestation-only seams for the shared dedupe UI."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from kws import libcodec, similarity, syxdb
from tests.test_libraryscreen import make_patch, make_performance


def test_provider_preserves_snapshot_callbacks_and_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kwsed import libraryadapters as adapters

    report = similarity.find_similar(())
    engine = Mock(return_value=report)
    monkeypatch.setattr(similarity, "find_similar", engine)
    rows = ()
    cancel = Mock(return_value=False)
    progress = Mock()
    assert adapters.similar_provider(rows, cancel, progress) is report
    engine.assert_called_once_with(rows, cancel=cancel, progress=progress)


def test_guard_keeps_last_referenced_patch_but_allows_exact_fold(
    tmp_path: Path,
) -> None:
    from kwsed.libraryadapters import make_discard_guard

    patch = libcodec.encode_patch_row(make_patch("Invented"))
    digest = bytes.fromhex(syxdb.sound_digest(patch, "patch"))
    perf = libcodec.canonicalize_performance(
        make_performance("Scene", parts=((0, 0),)),
        resolve_patch=lambda _bank, _slot: digest,
    )
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch_id = library.insert_record(patch, kind="patch")
        perf_id = library.insert_record(perf, kind="performance")
        target = library.get(patch_id)
        performance = library.get(perf_id)
        assert target is not None and performance is not None
        guard = make_discard_guard(library)
        assert guard(target) == "patch is required by a stored performance"
        assert guard(performance) is None
        other_id = library.insert_record(patch, kind="patch")
        assert guard(target) is None
        library.hide(other_id)
        assert guard(target) == "patch is required by a stored performance"
        library.restore(other_id)
        assert guard(target) is None
        assert library.count(inactive=True) == 3


def test_comparison_is_plain_ordered_and_does_not_change_pair(tmp_path: Path) -> None:
    from kwsed.libraryadapters import compare_pair_lines

    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch_a = bytearray(make_patch("Alpha"))
        patch_b = bytearray(make_patch("[bold]"))
        patch_b[20] = 4
        a = library.insert_record(
            libcodec.encode_patch_row(bytes(patch_a)), kind="patch"
        )
        b = library.insert_record(
            libcodec.encode_patch_row(bytes(patch_b)), kind="patch"
        )
        pair = similarity.find_similar(library.list_records()).pairs[0]
        assert {pair.a.id, pair.b.id} == {a, b}
        lines = compare_pair_lines(pair)
        assert lines == [
            f"row {pair.a.id} '{pair.a.name}' ↔ row {pair.b.id} '{pair.b.name}'",
            f"score: {pair.score:.1f}",
            *[difference.text() for difference in pair.differences],
        ]
        assert "[bold]" in lines[0]
        assert pair.differences
