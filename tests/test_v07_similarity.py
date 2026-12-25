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

"""vinsynlib 0.7.0: similar sounds are ranked by the shared engine."""

from __future__ import annotations

from typing import Any

import pytest

from kws import libcodec, similarity
from tests.test_similarity import canon_patch, canon_perf, row
from vinsynlib import similarity as engine


def _near_patches() -> list[Any]:
    def mk(ident: int, value: int) -> Any:
        record = bytearray(canon_patch(f"Tone{ident}"))
        record[libcodec.HEADER_SIZE + 16] = value
        return row(ident, "patch", bytes(record), f"d{ident}")

    return [mk(1, 10), mk(2, 11)]


def _near_performances() -> list[Any]:
    def mk(ident: int, value: int) -> Any:
        record = bytearray(canon_perf(f"Mix{ident}"))
        record[libcodec.HEADER_SIZE + 16] = value
        return row(ident, "performance", bytes(record), f"p{ident}")

    return [mk(5, 3), mk(6, 4)]


def test_the_data_types_are_the_shared_ones() -> None:
    assert similarity.Difference is engine.Difference
    assert similarity.SimilarPair is engine.SimilarPair
    assert similarity.SimilarityReport is engine.SimilarityReport
    assert similarity.DEFAULT_MIN_SCORE == engine.DEFAULT_MIN_SCORE
    assert similarity.DEFAULT_LIMIT == engine.DEFAULT_LIMIT


def test_each_kind_runs_through_the_shared_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    specs: list[engine.SimilaritySpec] = []
    original = engine.find_similar

    def spy(rows: Any, spec: engine.SimilaritySpec, **kwargs: Any) -> Any:
        specs.append(spec)
        return original(rows, spec, **kwargs)

    monkeypatch.setattr(engine, "find_similar", spy)
    report = similarity.find_similar(
        _near_patches() + _near_performances(), min_score=0.0
    )
    assert [spec.kind for spec in specs] == ["patch", "performance"]
    assert [spec.record_bytes for spec in specs] == [
        libcodec.PATCH_ROW_SIZE,
        libcodec.PERFORMANCE_ROW_SIZE,
    ]
    assert {spec.max_differing_bytes for spec in specs} == {None}
    assert all(spec.compare is not None for spec in specs)
    assert {(p.a.id, p.b.id) for p in report.pairs} == {(1, 2), (5, 6)}
    assert report.scanned == 4


def test_scores_are_unchanged_by_the_engine() -> None:
    a, b = _near_patches()
    score, differences = similarity.compare_patches(a.record, b.record)
    (pair,) = similarity.find_similar([a, b], min_score=0.0).pairs
    assert pair.score == score
    assert pair.distance == sum(d.weight for d in differences)
    assert pair.differences == differences


def test_a_difference_reads_with_the_family_arrow() -> None:
    a, b = _near_patches()
    (pair,) = similarity.find_similar([a, b], min_score=0.0).pairs
    assert pair.reason == "settings byte 1: 10 → 11"


def test_the_merged_report_keeps_the_best_pairs_and_counts_the_rest() -> None:
    report = similarity.find_similar(
        _near_patches() + _near_performances(), min_score=0.0, limit=1
    )
    assert len(report.pairs) == 1
    assert report.truncated == 1
    best = max(
        similarity.find_similar(rows, min_score=0.0).pairs[0].score
        for rows in (_near_patches(), _near_performances())
    )
    assert report.pairs[0].score == best
