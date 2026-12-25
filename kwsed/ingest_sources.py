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

"""Group staged files into merged logical bank sources.

This module is pure: it reads file bytes only through an injectable reader
and performs no MIDI, Textual, or SQLite work.  Companion files of the same
bank (for example a performances, patches and waveseq dump split across
files) are merged into one :class:`GroupedBank` when they carry
complementary components.  Files that provide the same component are kept
as separate candidate banks.  Byte-identical duplicates are collapsed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Sequence, Tuple

from kws import deps, importers
from kws.exceptions import UnsupportedFormat
from kws.types import ImportedBank
from kwsed import import_companions as companions
from kwsed import import_source as isrc
from vinsynlib.staging import ImportFile

__all__ = [
    "GroupIssue",
    "GroupedBank",
    "group_staged_files",
]


@dataclass(frozen=True)
class GroupIssue:
    """A staged file that could not be read into a bank source."""

    provenance: str
    reason: str


@dataclass(frozen=True)
class GroupedBank:
    """One logical bank source assembled from one or more staged files."""

    label: str
    scope: str
    format: str
    source: deps.Source
    provenance: Tuple[str, ...]
    notes: str = ""
    group_key: Tuple[str, str] = ("", "")


def _display_dir(display_path: str) -> str:
    """Return the directory part of a display path.

    ``display_path`` may contain POSIX separators and archive ``!`` joins;
    we split on ``/`` and ``\\`` so the result is stable on Linux while
    still tolerating backslash-bearing names.
    """
    normalized = display_path.replace("\\", "/")
    if "/" not in normalized:
        return ""
    return normalized.rsplit("/", 1)[0]


def _source_content_key(source: deps.Source) -> Tuple[object, ...]:
    """A content key used only for duplicate detection.

    It covers the bank payload (performances, patches, waveseq) so a
    byte-identical duplicate file is recognised even when it was read as a
    separate ImportedBank object.
    """
    return (
        tuple(source.performances),
        tuple(source.patches),
        source.waveseq,
    )


def _merge_notes(existing: str, incoming: str) -> str:
    if not incoming or incoming == existing:
        return existing
    if not existing:
        return incoming
    return existing + "; " + incoming


def _group_key(item: ImportFile) -> Tuple[str, str]:
    display_dir = _display_dir(item.display_path)
    # Normalize separators so basename/stem handling is stable.
    stem = companions.normalized_stem(item.display_path.replace("\\", "/"))
    return (display_dir, stem)


def group_staged_files(
    files: Sequence[ImportFile],
    *,
    reader: Callable[[str], List[ImportedBank]] = importers.read_file,
) -> Tuple[List[GroupedBank], List[GroupIssue]]:
    """Group staged files into logical bank sources.

    Files are grouped by the directory of ``display_path`` and the
    :func:`kwsed.import_companions.normalized_stem` of their file name, so
    companion files of the same bank (for example ``X_Performances.syx``,
    ``X_Patches.syx``, ``X_Waveseq.syx``) land in one group even when they
    were extracted from an archive into a temporary directory.

    Within each group, files are processed in input order.  A read failure
    (``UnsupportedFormat``, ``ValueError``, ``OSError``) is recorded as a
    :class:`GroupIssue` and does not prevent other files from being
    grouped.  When a bank carries a component that complements an already
    accepted bank of the same source bank, the two are merged and the
    file's provenance is appended.  When components overlap but the full
    content is byte-identical, the duplicate is collapsed (the first
    provenance list is kept).  Overlapping, non-identical banks are kept as
    separate candidates.  If alternatives conflict, no complementary
    component is assigned to one of them by input order.  Different bank
    identities remain separate even when their bytes are identical.
    """
    groups: Dict[Tuple[str, str], List[ImportFile]] = {}
    group_order: List[Tuple[str, str]] = []
    for item in files:
        key = _group_key(item)
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(item)

    ordered_keys = sorted(
        group_order, key=lambda key: (key[0], key[1], group_order.index(key))
    )

    result: List[GroupedBank] = []
    issues: List[GroupIssue] = []

    for key in ordered_keys:
        accepted: List[GroupedBank] = []
        pending: List[Tuple[ImportedBank, str]] = []
        for item in groups[key]:
            try:
                banks = reader(str(item.local_path))
            except (UnsupportedFormat, ValueError, OSError) as exc:
                issues.append(GroupIssue(provenance=item.provenance, reason=str(exc)))
                continue
            for bank in banks:
                pending.append((bank, item.provenance))
        for bank, provenance in pending:
            # Overlapping, different components indicate alternatives.  Do
            # not attach a third component to whichever alternative happened
            # to be read first.
            peers = [
                other.source
                for other, _ in pending
                if isrc.same_source_bank(bank.source, other.source)
            ]
            ambiguous = any(
                _conflicting_components(left, right)
                for left in peers
                for right in peers
            )
            _accept_bank(accepted, bank, provenance, key, merge=not ambiguous)
        result.extend(accepted)

    return result, issues


def _conflicting_components(left: deps.Source, right: deps.Source) -> bool:
    return any(
        a and b and a != b
        for a, b in (
            (left.performances, right.performances),
            (left.patches, right.patches),
            (left.waveseq, right.waveseq),
        )
    )


def source_context(
    bank: GroupedBank, grouped: Sequence[GroupedBank]
) -> Dict[str, deps.Source]:
    """Return unambiguous banks from this container or companion group."""
    peers = [item for item in grouped if item.group_key == bank.group_key]
    by_number: Dict[int, List[GroupedBank]] = {}
    for item in peers:
        number = isrc.source_bank_number_for(item.source)
        if number is not None:
            by_number.setdefault(number, []).append(item)
    own_number = isrc.source_bank_number_for(bank.source)
    context = {bank.source.scope_id: bank.source}
    for number, candidates in by_number.items():
        if number != own_number and len(candidates) == 1:
            source = candidates[0].source
            if source.scope_id not in context:
                context[source.scope_id] = source
    return context


def _accept_bank(
    accepted: List[GroupedBank],
    bank: ImportedBank,
    provenance: str,
    group_key: Tuple[str, str],
    *,
    merge: bool,
) -> None:
    incoming_key = _source_content_key(bank.source)
    for index, existing in enumerate(accepted):
        same = isrc.same_source_bank(existing.source, bank.source)
        if same:
            merged = (
                isrc.merge_source_components(existing.source, bank.source)
                if merge
                else None
            )
            if merged is not None:
                accepted[index] = GroupedBank(
                    label=existing.label,
                    scope=existing.scope,
                    format=existing.format,
                    source=merged,
                    provenance=existing.provenance + (provenance,),
                    notes=_merge_notes(existing.notes, bank.notes),
                    group_key=group_key,
                )
                return
            if _source_content_key(existing.source) == incoming_key:
                # Byte-identical duplicate: collapse, keep first provenance.
                return
            # Same bank, overlapping different content: a real alternative.
            continue
    accepted.append(
        GroupedBank(
            label=bank.label,
            scope=bank.scope,
            format=bank.format,
            source=bank.source,
            provenance=(provenance,),
            notes=bank.notes,
            group_key=group_key,
        )
    )
