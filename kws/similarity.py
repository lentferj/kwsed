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
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, Hashable, Iterable, Optional, Sequence, Tuple

from kws import libcodec
from kws import records as rec
from vinsynlib.syxdb import SyxRecord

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

#: Pairs scoring below this are not reported unless the caller asks.
DEFAULT_MIN_SCORE = 75.0

#: The most pairs a report keeps, best first.
DEFAULT_LIMIT = 500

#: A change always costs at least this share of a byte's weight; the rest
#: scales with how far the value moved.
_CHANGE_FLOOR = 0.35

_ROW_KINDS = frozenset({"patch", "performance"})


@dataclass(frozen=True)
class Difference:
    """One byte region/field that differs between two records."""

    page: str
    name: str
    a: str
    b: str
    weight: float

    def text(self) -> str:
        return f"{self.name}: {self.a} -> {self.b}"


@dataclass(frozen=True)
class SimilarPair:
    """Two records that probably sound alike, and why they are not identical."""

    a: SyxRecord
    b: SyxRecord
    score: float
    distance: float
    differences: tuple[Difference, ...] = field(default_factory=tuple)

    @property
    def reason(self) -> str:
        """The heaviest changes in one line."""
        ordered = sorted(self.differences, key=lambda d: -d.weight)
        shown = [d.text() for d in ordered[:2]]
        more = len(ordered) - len(shown)
        if more > 0:
            shown.append(f"+{more} more")
        return "; ".join(shown) if shown else "no parameter differs"


@dataclass(frozen=True)
class SimilarityReport:
    """The outcome of one scan."""

    pairs: tuple[SimilarPair, ...] = ()
    scanned: int = 0
    unverified: int = 0
    truncated: int = 0
    cancelled: bool = False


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

    differences: list[Difference] = []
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

    differences: list[Difference] = []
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


def _row_id(row: object) -> Any:
    return getattr(row, "id", 0)


def _sound_digest(row: object) -> str:
    value = getattr(row, "sound_digest", "") or ""
    return str(value)


def _kind(row: object) -> str:
    return str(getattr(row, "kind", ""))


def _record(row: object) -> bytes:
    data = getattr(row, "record", b"")
    if isinstance(data, memoryview):
        return data.tobytes()
    return bytes(data)


def _same_sound_digest(a: object, b: object) -> bool:
    da = _sound_digest(a)
    return bool(da) and da == _sound_digest(b)


def find_similar(  # noqa: C901
    rows: Iterable[SyxRecord],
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
    """
    patch_buckets: dict[Hashable, list[SyxRecord]] = {}
    perf_buckets: dict[Hashable, list[SyxRecord]] = {}
    scanned = 0
    unverified = 0

    for row in rows:
        kind = _kind(row)
        if kind not in _ROW_KINDS:
            continue
        data = _record(row)
        if kind == "patch":
            if len(data) != libcodec.PATCH_ROW_SIZE:
                unverified += 1
                continue
            if libcodec.patch_row_is_incomplete(data):
                unverified += 1
                continue
            key = _patch_identity_key(data)
            patch_buckets.setdefault(key, []).append(row)
            scanned += 1
        else:
            if len(data) != libcodec.PERFORMANCE_ROW_SIZE:
                unverified += 1
                continue
            key = _performance_identity_key(data)
            perf_buckets.setdefault(key, []).append(row)
            scanned += 1

    buckets: list[tuple[str, list[SyxRecord]]] = []
    for members in patch_buckets.values():
        if len(members) > 1:
            buckets.append(("patch", members))
    for members in perf_buckets.values():
        if len(members) > 1:
            buckets.append(("performance", members))

    total = sum(len(members) for _, members in buckets)
    done = 0
    found: list[SimilarPair] = []

    for kind, members in buckets:
        for index, first in enumerate(members):
            if cancel is not None and cancel():
                return _report(found, scanned, unverified, limit, cancelled=True)
            done += 1
            if progress is not None:
                progress(done, total)
            first_data = _record(first)
            for second in members[index + 1 :]:
                if _same_sound_digest(first, second):
                    continue
                second_data = _record(second)
                if kind == "patch":
                    score, differences = compare_patches(first_data, second_data)
                else:
                    score, differences = compare_performances(first_data, second_data)
                if score < min_score:
                    continue
                ordered = sorted((first, second), key=_row_id)
                distance = sum(d.weight for d in differences)
                found.append(
                    SimilarPair(
                        a=ordered[0],
                        b=ordered[1],
                        score=score,
                        distance=distance,
                        differences=differences,
                    )
                )

    return _report(found, scanned, unverified, limit, cancelled=False)


def _report(
    found: Sequence[SimilarPair],
    scanned: int,
    unverified: int,
    limit: int,
    *,
    cancelled: bool,
) -> SimilarityReport:
    ordered = sorted(
        found,
        key=lambda p: (-p.score, _row_id(p.a), _row_id(p.b)),
    )
    capped = max(0, limit)
    kept = ordered[:capped]
    return SimilarityReport(
        pairs=tuple(kept),
        scanned=scanned,
        unverified=unverified,
        truncated=len(ordered) - len(kept),
        cancelled=cancelled,
    )
