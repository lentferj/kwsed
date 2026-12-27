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

"""Wavestation seams for the shared dedupe and library UI.

These adapters keep the instrument-specific facts in one place: how similar
records are compared, how a comparison is rendered as plain text, and how a
patch's live dependency on a stored performance is checked before deletion.
They never open a device, start a thread, or write to the library.
"""

from __future__ import annotations

from collections.abc import Callable

from kws import libcodec, similarity, syxdb
from kws.similarity import SimilarityReport, SimilarPair
from kws.syxdb import SyxLibrary, SyxRecord

__all__ = [
    "similar_provider",
    "compare_pair_lines",
    "make_discard_guard",
]

_KNOWN_REF_TYPES = frozenset(
    {
        libcodec.REF_UNUSED,
        libcodec.REF_DIGEST,
        libcodec.REF_ROM,
        libcodec.REF_MISSING,
    }
)
_CANNOT_CHECK = "cannot check performance dependencies"
_REQUIRED = "patch is required by a stored performance"


def similar_provider(
    rows: tuple[SyxRecord, ...],
    cancel: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SimilarityReport:
    """Run the Wavestation similarity engine over an immutable snapshot.

    Both kinds, the engine's defaults and kwsed's incomplete-row rules stay in
    :func:`kws.similarity.find_similar`; this seam only forwards the snapshot
    and its callbacks and returns the report unchanged.
    """
    return similarity.find_similar(rows, cancel=cancel, progress=progress)


def compare_pair_lines(pair: SimilarPair) -> list[str]:
    """Render one similar pair as plain, unescaped lines for the shared UI."""
    lines = [
        f"row {pair.a.id} '{pair.a.name}' ↔ row {pair.b.id} '{pair.b.name}'",
        f"score: {pair.score:.1f}",
    ]
    lines.extend(difference.text() for difference in pair.differences)
    return lines


def make_discard_guard(
    library: SyxLibrary,
) -> Callable[[SyxRecord], str | None]:
    """Build a UI-thread guard that checks fresh dependencies before erasing.

    On every call the guard re-reads the target and all active and hidden
    performances.  A performance target is always allowed.  A patch target is
    refused when a stored performance references its current sound digest,
    unless another active, complete, decodable patch has the same digest.
    Missing targets and any unprovable store state fail closed.
    """

    def guard(candidate: SyxRecord) -> str | None:
        return _check_discard(library, candidate)

    return guard


def _check_discard(library: SyxLibrary, candidate: SyxRecord) -> str | None:
    """Re-read one candidate and check its current dependency state."""
    try:
        fresh = library.get(candidate.id)
    except Exception:
        return _CANNOT_CHECK
    if fresh is None:
        return "record no longer exists"
    try:
        return _check_fresh_target(library, fresh)
    except Exception:
        return _CANNOT_CHECK


def _check_fresh_target(library: SyxLibrary, fresh: SyxRecord) -> str | None:
    """Check a freshly read target row, allowing performances outright."""
    if fresh.kind == syxdb.PERFORMANCE:
        return None
    if fresh.kind != syxdb.PATCH:
        return _CANNOT_CHECK

    libcodec.decode_patch_row(fresh.record)
    target_digest = bytes.fromhex(syxdb.sound_digest(fresh.record, "patch"))

    referenced = _performance_references(library, target_digest)
    if referenced is None:
        return _CANNOT_CHECK
    if not referenced:
        return None
    if _has_live_duplicate(library, fresh.id, target_digest):
        return None
    return _REQUIRED


def _performance_references(library: SyxLibrary, target_digest: bytes) -> bool | None:
    """Whether any active or hidden performance references ``target_digest``.

    ``None`` means an incomplete performance or unknown reference type makes
    the dependency unprovable.  Every stored performance is inspected even
    after a matching reference is found.
    """
    found = False
    for row in library.list_records(kind=syxdb.PERFORMANCE, inactive=True):
        if row.kind != syxdb.PERFORMANCE:
            continue
        _performance, refs, flags = libcodec.decode_performance_row(row.record)
        if flags & libcodec.FLAG_INCOMPLETE:
            return None
        for ref in refs:
            ref_type = ref[0]
            if ref_type not in _KNOWN_REF_TYPES:
                return None
            if ref_type == libcodec.REF_DIGEST and ref[1:33] == target_digest:
                found = True
    return found


def _has_live_duplicate(
    library: SyxLibrary, target_id: int, target_digest: bytes
) -> bool:
    """Whether an active, complete patch other than the target shares its digest."""
    for row in library.list_records(kind=syxdb.PATCH, inactive=True):
        if _is_live_duplicate(row, target_id, target_digest):
            return True
    return False


def _is_live_duplicate(row: SyxRecord, target_id: int, target_digest: bytes) -> bool:
    """Whether one candidate replacement patch is usable and matches."""
    if row.id == target_id or row.kind != syxdb.PATCH or not row.active:
        return False
    try:
        _patch, _waveseq, flags = libcodec.decode_patch_row(row.record)
        if flags & libcodec.FLAG_INCOMPLETE:
            return False
        return bytes.fromhex(syxdb.sound_digest(row.record, "patch")) == target_digest
    except Exception:
        return False
