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

This module is the parse half for kwsed: it stages a source, groups companion
files, and turns each logical bank into a :class:`vinsynlib.ingest.ParsedUnit`.
The commit half is :func:`vinsynlib.ingest.commit_units`, which stores the
units one transaction per bank.  :func:`import_path` does both in one thread,
with the staging directory open until the commit is done.

The parse half touches files only (safe in a worker thread).  Staging is
handled by :func:`vinsynlib.staging.stage_import_source`; its temporary
extraction directory is cleaned when the staging context exits, before this
function returns.  A plain file's stored provenance is its absolute path.  A
file extracted from an archive keeps the durable ``archive-v1:`` JSON chain
produced by staging (see
:func:`vinsynlib.staging.encode_archive_provenance`).

Companion files (for example the performances/patches/waveseq splits of the
same bank) are merged before rows are built, so a complete bank can be
assembled from several staged files.  "All Data" / mixed sources keep their
own scope as supplied by the grouped source.

Each bank is stored in one transaction: a bank that cannot be stored is rolled
back whole, reported once as an issue and the import continues with the next
bank.  A hidden sound is never re-imported unless the duplicate policy is
``BYPASS``.  Cooperative cancel stops before the next bank and keeps the banks
already stored.
"""

from __future__ import annotations

from typing import Callable

from kws.libcodec import build_library_rows
from kws.syxdb import SyxLibrary
from kwsed.ingest_sources import group_staged_files, source_context
from vinsynlib import ingest, staging
from vinsynlib.ingest import (
    IngestIssue,
    IngestSummary,
    ParsedBatch,
    ParsedRecord,
    ParsedUnit,
)
from vinsynlib.syxdb import DuplicatePolicy, SyxMatch

__all__ = ["IngestIssue", "IngestSummary", "import_path", "parse_banks"]


def _staging_issues(staged: staging.StagedImport) -> list[IngestIssue]:
    """Return one ingest issue per staging issue, in order."""
    return [
        IngestIssue(
            path=issue.path,
            reason=issue.reason,
            unsupported_archive=issue.unsupported_archive,
        )
        for issue in staged.issues
    ]


def parse_banks(
    staged: staging.StagedImport,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> ParsedBatch:
    """Parse staged files into one unit per logical bank (files only).

    This is the parse half of the ingest: it reads staged files, groups
    companion files and builds canonical rows, but never touches the store, so
    it is safe to run in a worker thread.

    Staging issues come first, in staging order, followed by grouping issues in
    grouping order.  Each grouped bank becomes one :class:`ParsedUnit` with
    ``container="file"``, the bank's provenance and label, and one
    :class:`ParsedRecord` per row carrying the row's kind, record bytes, name
    and the bank label.

    ``progress``, when given, is called after each processed bank as
    ``progress(done, total, label)`` where ``done`` counts from 1 and ``total``
    is the number of grouped banks.  ``cancel``, when given, is checked before
    each bank; a true result stops the parse before that bank and returns a
    batch with ``cancelled=True``.

    ``scanned`` counts staged files plus staging issues.  ``files_failed``
    counts staging issues plus grouping issues.
    """
    issues = _staging_issues(staged)
    grouped, group_issues = group_staged_files(staged.files)
    for gissue in group_issues:
        issues.append(IngestIssue(path=gissue.provenance, reason=gissue.reason))

    units: list[ParsedUnit] = []
    cancelled = False
    total = len(grouped)
    for done, bank in enumerate(grouped, start=1):
        if cancel is not None and cancel():
            cancelled = True
            break
        rows = build_library_rows(bank.source, sources=source_context(bank, grouped))
        units.append(
            ParsedUnit(
                label=bank.label,
                provenance=bank.provenance,
                container="file",
                records=tuple(
                    ParsedRecord(
                        kind=row.kind,
                        record=row.record,
                        name=row.name,
                        label=bank.label,
                    )
                    for row in rows
                ),
            )
        )
        if progress is not None:
            progress(done, total, bank.label)

    return ParsedBatch(
        units=tuple(units),
        issues=tuple(issues),
        scanned=len(staged.files) + len(staged.issues),
        cancelled=cancelled,
        files_failed=len(staged.issues) + len(group_issues),
    )


def import_path(
    path: str,
    library: SyxLibrary,
    *,
    recursive: bool = True,
    policy: DuplicatePolicy = DuplicatePolicy.DISCARD_SOUND,
    limits: staging.ArchiveLimits | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    on_ask: Callable[[ParsedRecord, list[SyxMatch]], bool] | None = None,
) -> IngestSummary:
    """Import a file, directory tree or archive into ``library``.

    The source is staged first (expanding archives safely), then parsed into
    one :class:`ParsedUnit` per logical bank by :func:`parse_banks`, then
    committed by :func:`vinsynlib.ingest.commit_units` one transaction per
    bank.  The staging directory stays open until the commit is done.

    ``progress``, when given, is called once per stored bank as
    ``progress(done, total, label)``.  ``cancel``, when given, stops the run
    before the next bank and keeps the banks already stored.

    ``on_ask`` is consulted only when ``policy`` yields an ask decision.  It
    receives the :class:`ParsedRecord` and the matching library rows and should
    return ``True`` to insert the row or ``False`` to skip it.  When ``on_ask``
    is ``None``, asked rows are skipped (the safe default).

    A bank whose rows fail to store is rolled back whole, reported once as an
    issue (``"record store failed: ..."``) and the import continues with the
    next bank.
    """
    with staging.stage_import_source(
        path,
        recursive=recursive,
        limits=limits or staging.ArchiveLimits(),
        temp_prefix="kwsed-stage-",
    ) as staged:
        batch = parse_banks(staged, cancel=cancel)
        if batch.cancelled:
            return ingest.combine(batch, IngestSummary())
        committed = ingest.commit_units(
            library,
            batch.units,
            policy=policy,
            hidden="auto",
            on_ask=on_ask,
            on_store_error="rollback-unit",
            progress=progress,
            cancel=cancel,
        )
        return ingest.combine(batch, committed)
