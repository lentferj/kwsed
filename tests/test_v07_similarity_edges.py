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

"""Edges of the shared-engine similarity: counts, progress, cancel, no copies."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

from kws import libcodec, similarity
from tests.test_similarity import canon_patch, canon_perf, row

ROOT = Path(__file__).resolve().parents[1]


def _rows() -> list[Any]:
    def patch(ident: int, value: int) -> Any:
        record = bytearray(canon_patch(f"Tone{ident}"))
        record[libcodec.HEADER_SIZE + 16] = value
        return row(ident, "patch", bytes(record), f"d{ident}")

    def perf(ident: int, value: int) -> Any:
        record = bytearray(canon_perf(f"Mix{ident}"))
        record[libcodec.HEADER_SIZE + 16] = value
        return row(ident, "performance", bytes(record), f"p{ident}")

    return [patch(1, 10), patch(2, 11), perf(5, 3), perf(6, 4)]


def test_progress_counts_both_kinds_in_one_total() -> None:
    calls: list[tuple[int, int]] = []
    similarity.find_similar(
        _rows(), min_score=0.0, progress=lambda d, t: calls.append((d, t))
    )
    assert calls == [(1, 4), (2, 4), (3, 4), (4, 4)]


def test_a_cancel_before_the_patches_stops_both_kinds() -> None:
    report = similarity.find_similar(_rows(), min_score=0.0, cancel=lambda: True)
    assert report.cancelled is True
    assert report.pairs == ()


def test_unverified_rows_of_both_kinds_are_counted() -> None:
    incomplete = row(
        3, "patch", canon_patch("Gap", flags=libcodec.FLAG_INCOMPLETE), "d3"
    )
    short = row(7, "performance", b"short", "p7")
    report = similarity.find_similar([*_rows(), incomplete, short], min_score=0.0)
    assert (report.scanned, report.unverified) == (4, 2)


def test_exact_duplicates_are_left_to_dedupe() -> None:
    a, b, *_ = _rows()
    same = row(b.id, "patch", b.record, a.sound_digest)
    assert similarity.find_similar([a, same], min_score=0.0).pairs == ()


def test_no_copy_of_the_engine_remains() -> None:
    source = inspect.getsource(similarity)
    for name in (
        "class Difference",
        "class SimilarPair",
        "class SimilarityReport",
        "def _report",
        "def _same_sound_digest",
        "_ROW_KINDS",
    ):
        assert name not in source
    assert set(similarity.__all__) >= {
        "find_similar",
        "compare_patches",
        "compare_performances",
        "Difference",
        "SimilarPair",
        "SimilarityReport",
    }


def test_the_notes_name_the_engine() -> None:
    text = " ".join(
        (ROOT / "docs" / "RESOLUTION_NOTES.md").read_text(encoding="utf-8").split()
    )
    assert "The ranking engine is `vinsynlib.similarity` (0.7.0)" in text
    assert "`name: a → b`" in text


def test_truncated_counts_the_pairs_found_across_both_kinds() -> None:
    def patch(ident: int, value: int) -> Any:
        record = bytearray(canon_patch(f"Tone{ident}"))
        record[libcodec.HEADER_SIZE + 16] = value
        return row(ident, "patch", bytes(record), f"d{ident}")

    def perf(ident: int, value: int) -> Any:
        record = bytearray(canon_perf(f"Mix{ident}"))
        record[libcodec.HEADER_SIZE + 16] = value
        return row(ident, "performance", bytes(record), f"p{ident}")

    rows = [
        patch(1, 10),
        patch(2, 11),
        patch(3, 12),
        perf(5, 3),
        perf(6, 4),
    ]
    report = similarity.find_similar(rows, min_score=0.0, limit=1)
    assert len(report.pairs) == 1
    # 3 patch pairs + 1 performance pair were found; 1 kept, 3 cut.
    assert report.truncated == 3
