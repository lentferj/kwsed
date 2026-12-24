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

"""Import a file, directory tree or archive into the sysex library.

This module is pure service code: it stages a source, groups companion
files, canonicalises each logical bank into library rows and inserts them
into a :class:`kws.syxdb.SyxLibrary`.  It never opens MIDI, never touches
Textual, and writes nothing except through the given library.  The caller
owns the library's lifetime; this module does not close it.

Staging is handled by :func:`kws.staging.stage_import_source`; its
temporary extraction directory is cleaned when the staging context exits,
before this function returns.  A plain file's stored provenance is its
absolute path.  A file extracted from an archive keeps the durable
``archive-v1:`` JSON chain produced by staging (see
:func:`kws.staging.encode_archive_provenance`).

Companion files (for example the performances/patches/waveseq splits of
the same bank) are merged before rows are built, so a complete bank can be
assembled from several staged files.  "All Data" / mixed sources keep their
own scope as supplied by the grouped source.

A hidden sound is never re-imported: rows whose sound digest is already
present among hidden rows of the same kind are counted as skipped and not
inserted.  Duplicate policy is applied per row via
:func:`vinsynlib.syxdb.apply_policy`.  Cooperative cancel stops the run at
the next row boundary and returns a summary with ``cancelled=True``; rows
already inserted remain in the library.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple

from kws.libcodec import LibraryRow, build_library_rows
from kws.staging import ArchiveLimits, stage_import_source
from kws.syxdb import HiddenSounds, SyxLibrary
from kwsed.ingest_sources import group_staged_files, source_context
from vinsynlib.syxdb import (
    Ask,
    DuplicatePolicy,
    Insert,
    Skip,
    SyxMatch,
    apply_policy,
)

__all__ = ["IngestSummary", "import_path"]


@dataclass(frozen=True)
class IngestSummary:
    """Outcome of one library import run.

    ``scanned`` is the number of staged candidate files yielded by staging.
    ``imported`` / ``skipped`` count library rows.  ``files_failed`` counts
    staged files that could not be read or grouped plus rows that failed to
    insert (it is a failure count, not a file-name count).  ``issues``
    carries human-readable descriptions of those failures.  ``hidden_skipped``
    counts rows skipped because their sound was previously hidden.
    """

    scanned: int = 0
    imported: int = 0
    skipped: int = 0
    files_failed: int = 0
    issues: Tuple[str, ...] = ()
    cancelled: bool = False
    hidden_skipped: int = 0


def _is_cancelled(cancel: Callable[[], bool] | None) -> bool:
    return bool(cancel is not None and cancel())


def _source_path(provenance: Tuple[str, ...]) -> str:
    # Store the first provenance entry: the absolute file path for a plain
    # file, or the archive-v1: JSON chain for an archive member.  Grouped
    # banks may carry several provenance entries (merged companions); the
    # first identifies the group's primary staged file.
    if not provenance:
        return ""
    return provenance[0]


def import_path(  # noqa: C901
    path: str,
    library: SyxLibrary,
    *,
    recursive: bool = True,
    policy: DuplicatePolicy = DuplicatePolicy.DISCARD_SOUND,
    limits: ArchiveLimits | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    on_ask: Callable[[LibraryRow, list[SyxMatch]], bool] | None = None,
) -> IngestSummary:
    """Import a file, directory tree or archive into ``library``.

    The source is staged first (expanding archives safely), then grouped
    into logical banks, then each bank's canonical rows are inserted.
    Progress, when given, is called after each processed group as
    ``progress(processed_groups, total_groups)`` where ``total_groups`` is
    the number of grouped banks (``max(1, len(grouped))`` when there are no
    groups is not used; an empty grouped list simply yields no calls).  The
    counter is the number of groups completed, which is monotonic and
    reaches the total on a non-cancelled run.

    ``cancel``, when given, is checked before each row; a true result stops
    the run immediately with ``cancelled=True``.

    ``on_ask`` is consulted only when ``policy`` yields an :class:`Ask`
    decision (i.e. ``PER_HIT``, or a remap hit under another checking
    policy).  It receives the row and the matching library rows and should
    return ``True`` to insert the row or ``False`` to skip it.  When
    ``on_ask`` is ``None``, asked rows are skipped (the safe default).

    Per-row insert errors are recorded as issues and counted in
    ``files_failed``; the run continues with the next row.
    """
    issues: List[str] = []
    scanned = 0
    imported = 0
    skipped = 0
    hidden_skipped = 0
    files_failed = 0
    cancelled = False

    # Hidden-sound index is built lazily per kind so we don't scan kinds
    # that never appear.  The index is a snapshot for the run; rows inserted
    # during this run are not added to it (they are handled by duplicate
    # policy instead).
    hidden_by_kind: Dict[str, HiddenSounds] = {}

    def hidden_index(kind: str) -> HiddenSounds:
        idx = hidden_by_kind.get(kind)
        if idx is None:
            idx = library.hidden_sounds(kind=kind)
            hidden_by_kind[kind] = idx
        return idx

    with stage_import_source(
        path, recursive=recursive, limits=limits or ArchiveLimits()
    ) as staged:
        scanned = len(staged.files)
        for issue in staged.issues:
            issues.append(f"{issue.path}: {issue.reason}")
        files_failed += len(staged.issues)

        grouped, group_issues = group_staged_files(staged.files)
        for gissue in group_issues:
            issues.append(f"{gissue.provenance}: {gissue.reason}")
        files_failed += len(group_issues)

        total_groups = len(grouped)
        for processed, bank in enumerate(grouped, start=1):
            rows = build_library_rows(
                bank.source, sources=source_context(bank, grouped)
            )
            for row in rows:
                if _is_cancelled(cancel):
                    cancelled = True
                    summary = IngestSummary(
                        scanned=scanned,
                        imported=imported,
                        skipped=skipped,
                        files_failed=files_failed,
                        issues=tuple(issues),
                        cancelled=True,
                        hidden_skipped=hidden_skipped,
                    )
                    # Progress not reported for the partial group; the run
                    # stopped mid-way.
                    return summary

                if policy is not DuplicatePolicy.BYPASS:
                    hidden = hidden_index(row.kind)
                    if hidden.find(row.record, row.kind):
                        skipped += 1
                        hidden_skipped += 1
                        continue

                matches = library.find_matches(row.record, row.kind)
                decision = apply_policy(matches, policy)

                if isinstance(decision, Insert):
                    try:
                        library.insert_record(
                            row.record,
                            kind=row.kind,
                            source_kind="file",
                            source_path=_source_path(bank.provenance),
                            source_label=bank.label,
                            name=row.name,
                        )
                        imported += 1
                    except ValueError as exc:
                        issues.append(f"{bank.label}: {exc}")
                        files_failed += 1
                    continue

                if isinstance(decision, Skip):
                    skipped += 1
                    continue

                if isinstance(decision, Ask):
                    do_insert = (
                        bool(on_ask(row, list(decision.matches)))
                        if on_ask is not None
                        else False
                    )
                    if do_insert:
                        try:
                            library.insert_record(
                                row.record,
                                kind=row.kind,
                                source_kind="file",
                                source_path=_source_path(bank.provenance),
                                source_label=bank.label,
                                name=row.name,
                            )
                            imported += 1
                        except ValueError as exc:
                            issues.append(f"{bank.label}: {exc}")
                            files_failed += 1
                    else:
                        skipped += 1
                    continue

                # Defensive: unknown decision type -> skip safely.
                skipped += 1

            if progress is not None:
                progress(processed, total_groups)

    return IngestSummary(
        scanned=scanned,
        imported=imported,
        skipped=skipped,
        files_failed=files_failed,
        issues=tuple(issues),
        cancelled=cancelled,
        hidden_skipped=hidden_skipped,
    )
