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

"""Find "probably the same sound" patch/performance pairs, for review only.

This module ranks near-duplicate Wavestation patches and performances by
comparing documented byte regions of their canonical library rows.  It never
decides anything and never touches the store, MIDI, or UI: it returns scored
pairs and the reasons, and the caller shows them to a person.

Candidates must share a wave/identity key, because two sounds that play
different waves or reference different patches are not "the same sound".
Patches whose writable wave-sequence closure is incomplete are counted as
unverified and left out rather than guessed at.  Pairs that the exact
duplicate check (identical ``sound_digest``) already reports are skipped.

The ranking engine is vinsynlib.similarity (0.7.0); kwsed supplies one
SimilaritySpec per kind (byte-region comparison as compare, identity key as
bucket_key) and merges the patch and performance reports; the data types are
vinsynlib's.
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable, Hashable, Iterable, Optional, Sequence, Tuple

from kws import libcodec
from kws import records as rec
from vinsynlib import similarity as _engine
from vinsynlib.similarity import (
    DEFAULT_LIMIT,
    DEFAULT_MIN_SCORE,
    Difference,
    SimilarityReport,
    SimilarPair,
)

__all__ = [
    "DEFAULT_MIN_SCORE",
    "DEFAULT_LIMIT",
    "Difference",
    "SimilarPair",
    "SimilarityReport",
    "compare_patches",
    "compare_performances",
    "find_similar",
]

#: A change always costs at least this share of a byte's weight; the rest
#: scales with how far the value moved.
_CHANGE_FLOOR = 0.35


def _byte_cost(weight: float, a: int, b: int) -> float:
    return weight * (_CHANGE_FLOOR + (1.0 - _CHANGE_FLOOR) * (abs(a - b) / 255.0))


def _compare_bytes(
    a: bytes,
    b: bytes,
    *,
    page: str,
    name_prefix: str,
    weight: float,
    start_index: int = 1,
) -> Tuple[float, list[Difference]]:
    """Compare two equal-length byte regions, one Difference per differing byte."""
    distance = 0.0
    diffs: list[Difference] = []
    for i, (va, vb) in enumerate(zip(a, b), start=start_index):
        if va == vb:
            continue
        cost = _byte_cost(weight, va, vb)
        distance += cost
        diffs.append(
            Difference(
                page=page,
                name=f"{name_prefix}{i}",
                a=str(va),
                b=str(vb),
                weight=cost,
            )
        )
    return distance, diffs


def _validate_row(row: bytes, size: int, kind: str) -> None:
    if len(row) != size:
        raise ValueError(f"a {kind} canonical row is {size} bytes; got {len(row)}")


def compare_patches(a: bytes, b: bytes) -> tuple[float, tuple[Difference, ...]]:
    """Weighted byte-region distance between two canonical patch rows.

    The header, name, and private wave-sequence bank are ignored.  The patch
    settings region (patch bytes 16..90) is compared at weight 1.0 per byte and
    the four oscillator blocks (patch bytes 90..426) at weight 2.0 per byte.
    Distance 0 means identical after masking.  ``score`` is ``100 - distance``
    clamped at zero.
    """
    _validate_row(a, libcodec.PATCH_ROW_SIZE, "patch")
    _validate_row(b, libcodec.PATCH_ROW_SIZE, "patch")

    differences = []
    distance = 0.0

    # Settings: patch offsets 16..90 => row offsets 20..94.
    settings_a = a[libcodec.HEADER_SIZE + 16 : libcodec.HEADER_SIZE + 90]
    settings_b = b[libcodec.HEADER_SIZE + 16 : libcodec.HEADER_SIZE + 90]
    d, diffs = _compare_bytes(
        settings_a,
        settings_b,
        page="settings",
        name_prefix="settings byte ",
        weight=1.0,
    )
    distance += d
    differences.extend(diffs)

    # Oscillator blocks: patch offsets 90..426 => row offsets 94..430.
    for osc in range(rec.OSCILLATORS_PER_PATCH):
        base = rec.OSC_BASE + osc * rec.OSC_SIZE  # patch offset
        row_base = libcodec.HEADER_SIZE + base
        block_a = a[row_base : row_base + rec.OSC_SIZE]
        block_b = b[row_base : row_base + rec.OSC_SIZE]
        d, diffs = _compare_bytes(
            block_a,
            block_b,
            page="osc",
            name_prefix=f"osc{osc + 1} byte ",
            weight=2.0,
        )
        distance += d
        differences.extend(diffs)

    score = max(0.0, 100.0 - distance)
    return score, tuple(differences)


def _part_byte_differs(index: int, a: int, b: int) -> Optional[Tuple[int, int]]:
    """Return the comparable (a,b) values for a part byte, or None if masked."""
    if index in (0, 1):
        return None
    if index == 4:
        aa = a & 0x3F
        bb = b & 0x3F
        return (aa, bb) if aa != bb else None
    return (a, b) if a != b else None


def compare_performances(a: bytes, b: bytes) -> tuple[float, tuple[Difference, ...]]:
    """Weighted byte-region distance between two canonical performance rows.

    The header and name are ignored.  The FX block (performance bytes 16..37)
    is compared at weight 2.0 per byte.  Each part's settings are compared at
    weight 1.0 per byte, masking out pointer bytes (byte 0, byte 1, and the
    high two bits of byte 4) that are rewritten by canonicalization.  The
    trailing ref bytes are ignored (identity is enforced by the bucket key).
    """
    _validate_row(a, libcodec.PERFORMANCE_ROW_SIZE, "performance")
    _validate_row(b, libcodec.PERFORMANCE_ROW_SIZE, "performance")

    differences = []
    distance = 0.0

    # FX block: performance offsets 16..37 => row offsets 20..41.
    fx_a = a[libcodec.HEADER_SIZE + 16 : libcodec.HEADER_SIZE + rec.PART_BASE]
    fx_b = b[libcodec.HEADER_SIZE + 16 : libcodec.HEADER_SIZE + rec.PART_BASE]
    d, diffs = _compare_bytes(
        fx_a,
        fx_b,
        page="fx",
        name_prefix="fx byte ",
        weight=2.0,
    )
    distance += d
    differences.extend(diffs)

    # Parts: mask pointer bytes (0,1, high two bits of 4).
    for part in range(rec.PARTS_PER_PERFORMANCE):
        base = rec.PART_BASE + part * rec.PART_SIZE
        row_base = libcodec.HEADER_SIZE + base
        for i in range(rec.PART_SIZE):
            va = a[row_base + i]
            vb = b[row_base + i]
            comp = _part_byte_differs(i, va, vb)
            if comp is None:
                continue
            ca, cb = comp
            cost = _byte_cost(1.0, ca, cb)
            distance += cost
            differences.append(
                Difference(
                    page=f"part {part + 1}",
                    name=f"part {part + 1} byte {i + 1}",
                    a=str(ca),
                    b=str(cb),
                    weight=cost,
                )
            )

    score = max(0.0, 100.0 - distance)
    return score, tuple(differences)


def _patch_identity_key(row: bytes) -> Hashable:
    """Identity key for a canonical patch row.

    Two patches are comparable only when they play the same waves/sequences.
    """
    patch, private_waveseq, _flags = libcodec.decode_patch_row(row)
    waves = rec.patch_waves(patch)
    key: list[Hashable] = []
    for wave in waves:
        if not wave.used:
            key.append(("unused",))
        elif wave.wave >= rec.ROM_WAVE_BASE:
            key.append(("pcm", wave.wave))
        elif wave.bank == libcodec.CANONICAL_SEQ_BANK and wave.wave < rec.ROM_WAVE_BASE:
            key.append(("seq", hashlib.sha256(private_waveseq).hexdigest()))
        elif wave.bank != libcodec.CANONICAL_SEQ_BANK and wave.wave < rec.ROM_WAVE_BASE:
            key.append(("romseq", wave.bank, wave.wave))
        else:
            key.append(("ref", wave.bank, wave.wave))
    return tuple(key)


def _performance_identity_key(row: bytes) -> Hashable:
    """Identity key for a canonical performance row.

    Two performances are comparable only when they reference the same patches.
    """
    _performance, refs, _flags = libcodec.decode_performance_row(row)
    key: list[Hashable] = []
    for ref in refs:
        rtype = ref[0]
        if rtype == libcodec.REF_UNUSED:
            key.append(("unused",))
        elif rtype == libcodec.REF_DIGEST:
            key.append(("digest", ref[1:33].hex()))
        elif rtype == libcodec.REF_ROM:
            key.append(("rom", ref[1], ref[2]))
        elif rtype == libcodec.REF_MISSING:
            key.append(("missing",))
        else:
            key.append(("unknown", rtype, bytes(ref[1:]).hex()))
    return tuple(key)


def _record(row: object) -> bytes:
    data = getattr(row, "record", b"")
    if isinstance(data, memoryview):
        return data.tobytes()
    return bytes(data)


def _as_distance(
    result: tuple[float, tuple[Difference, ...]],
) -> tuple[float, tuple[Difference, ...]]:
    """Return (sum of weights, differences) from (score, differences) pair."""
    _score, differences = result  # score unused; kept for api compatibility
    return (sum(d.weight for d in differences), differences)


def _patch_bucket(row: Any) -> Hashable | None:
    """Identity key for a patch row, or None when the row is incomplete."""
    data = _record(row)
    if libcodec.patch_row_is_incomplete(data):
        return None
    return _patch_identity_key(data)


def _performance_bucket(row: Any) -> Hashable:
    """Identity key for a performance row."""
    data = _record(row)
    return _performance_identity_key(data)


_PATCH_SPEC = _engine.SimilaritySpec(
    kind="patch",
    record_bytes=libcodec.PATCH_ROW_SIZE,
    bucket_key=_patch_bucket,
    compare=lambda a, b: _as_distance(compare_patches(a, b)),
    max_differing_bytes=None,
)
#: Patch comparison using byte-region comparison as compare, identity key as
#: bucket_key, no byte pre-filter.

_PERFORMANCE_SPEC = _engine.SimilaritySpec(
    kind="performance",
    record_bytes=libcodec.PERFORMANCE_ROW_SIZE,
    bucket_key=_performance_bucket,
    compare=lambda a, b: _as_distance(compare_performances(a, b)),
    max_differing_bytes=None,
)
#: Performance comparison using byte-region comparison as compare, identity key as
#: bucket_key, no byte pre-filter.

_SPECS = (_PATCH_SPEC, _PERFORMANCE_SPEC)


def _offset_progress(
    progress: Callable[[int, int], None] | None,
    offset: int,
    total: int,
) -> Callable[[int, int], None] | None:
    """None when progress is None, else progress callback with offset."""
    if progress is None:
        return None
    return lambda done, _kind_total: progress(offset + done, total)


def _merge(
    reports: Sequence[SimilarityReport],
    unverified: int,
    limit: int,
) -> SimilarityReport:
    """Merge multiple similarity reports into one, respecting the limit.

    All pairs from all reports are sorted by (-score, a.id, b.id), kept =
    first max(0, limit); scanned = sum of scanned across reports;
    unverified = given count + sum of unverified across reports;
    truncated = sum of reports' truncated + (pairs found - pairs kept);
    cancelled = any report is cancelled.
    """
    all_pairs: list[SimilarPair] = []
    total_scanned = 0
    total_unverified_from_reports = 0
    sum_reports_truncated = 0
    any_cancelled = False

    for report in reports:
        all_pairs.extend(report.pairs)
        total_scanned += report.scanned
        total_unverified_from_reports += report.unverified
        sum_reports_truncated += report.truncated
        if report.cancelled:
            any_cancelled = True

    all_pairs.sort(key=lambda p: (-p.score, p.a.id, p.b.id))

    kept = max(0, limit)
    kept_pairs = all_pairs[:kept]

    truncated = sum_reports_truncated + len(all_pairs) - len(kept_pairs)

    return SimilarityReport(
        pairs=tuple(kept_pairs),
        scanned=total_scanned,
        unverified=unverified + total_unverified_from_reports,
        truncated=truncated,
        cancelled=any_cancelled,
    )


def find_similar(
    rows: Iterable[Any],
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    limit: int = DEFAULT_LIMIT,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SimilarityReport:
    """Rank near-duplicate patch/performance pairs for human review.

    ``rows`` are objects with ``id``, ``kind`` ("patch" or "performance"),
    ``record`` (canonical row bytes) and optional ``sound_digest`` attributes.
    Other kinds are ignored.  Wrong-width rows and incomplete patches are
    counted as unverified and not compared.  Pairs with equal non-empty
    ``sound_digest`` are skipped (exact duplicates).  Nothing is written
    anywhere.

    Patches are ranked first, then performances, each by
    ``vinsynlib.similarity.find_similar``, merged best first and cut to
    ``limit``.  Progress counts the compared rows of both kinds.
    """
    patch_rows: list[Any] = []
    perf_rows: list[Any] = []
    unverified = 0

    for row in rows:
        kind = str(getattr(row, "kind", ""))
        if kind not in ("patch", "performance"):
            continue
        data = _record(row)
        if kind == "patch":
            if len(data) != libcodec.PATCH_ROW_SIZE:
                unverified += 1
                continue
            if libcodec.patch_row_is_incomplete(data):
                unverified += 1
                continue
            patch_rows.append(row)
        else:  # performance
            if len(data) != libcodec.PERFORMANCE_ROW_SIZE:
                unverified += 1
                continue
            perf_rows.append(row)

    total = len(patch_rows) + len(perf_rows)
    offset = 0
    reports: list[SimilarityReport] = []

    # Process patches first, then performances.
    # Each engine call keeps up to ``limit`` pairs; _merge applies the final cut.
    _engine_limit = max(0, limit)
    if patch_rows:
        report = _engine.find_similar(
            patch_rows,
            _PATCH_SPEC,
            min_score=min_score,
            limit=_engine_limit,
            cancel=cancel,
            progress=_offset_progress(progress, offset, total),
        )
        reports.append(report)
        offset += len(patch_rows)

    if perf_rows and (not reports or not reports[-1].cancelled):
        report = _engine.find_similar(
            perf_rows,
            _PERFORMANCE_SPEC,
            min_score=min_score,
            limit=_engine_limit,
            cancel=cancel,
            progress=_offset_progress(progress, offset, total),
        )
        reports.append(report)

    return _merge(reports, unverified, limit)
