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

"""Wavestation binding helpers for the shared vinsynlib library browser.

This module adapts the project-neutral :mod:`vinsynlib.ui.library` screen to
kwsed's sysex library: it summarises canonical rows for the detail line,
builds :class:`~vinsynlib.ui.library.CaptureItem` lists from a loaded
:class:`kws.deps.Source`, converts stored rows into a
:class:`~vinsynlib.ui.library.SourceBank`, and offers a small factory for the
screen.

No MIDI, no device access, no ``kwsed.app`` imports. The caller owns the
library store this module opens (``build_library_screen`` opens the default
store when none is passed; the caller closes it).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, List, Mapping, Sequence, Tuple

from kws import deps, libcodec
from kws import records as rec
from kws.syxdb import SyxLibrary, SyxRecord, default_path
from kwsed import libraryadapters
from vinsynlib.ui.help import HelpSections
from vinsynlib.ui.library import CaptureItem, LibraryScreen, SourceBank, SourceRow

__all__ = [
    "row_note",
    "capture_items_from_source",
    "RowCaptureSource",
    "source_bank_from_rows",
    "build_library_screen",
    "record_detail_lines",
    "LIBRARY_HELP_SECTIONS",
    "DEDUPE_HELP_SECTIONS",
]

# A patch row's private wave-sequence bank holds 32 sequence headers of
# SEQ_SIZE bytes starting at SEQ_BASE (the same layout as a real bank).
_SEQ_HEADER_COUNT = rec.SEQUENCES_PER_BANK
_SEQ_HEADER_BASE = rec.SEQ_BASE
_SEQ_HEADER_SIZE = rec.SEQ_SIZE


def _count_sequence_headers(waveseq: bytes) -> int:
    """Count sequence headers that contain any nonzero byte.

    A conservative, deterministic measure of how many sequence slots the
    private bank actually holds: a header is counted when any of its
    ``SEQ_SIZE`` bytes is nonzero.
    """
    count = 0
    for index in range(_SEQ_HEADER_COUNT):
        at = _SEQ_HEADER_BASE + index * _SEQ_HEADER_SIZE
        header = waveseq[at : at + _SEQ_HEADER_SIZE]
        if any(byte != 0 for byte in header):
            count += 1
    return count


def row_note(record: bytes, kind: object = "") -> str:
    """Return a plain-text one-line summary for a canonical library row.

    ``kind`` may be ``"patch"``, ``"performance"``, or ``""`` (infer from the
    record length). The shared browser may call this as ``row_note(record)`` or
    ``row_note(record, match)``; a non-string second argument is ignored so the
    kind is inferred from the record.

    Never raises: unknown kinds, wrong widths, or decode errors yield ``""``.
    """
    if not isinstance(kind, str):
        kind = ""
    try:
        data = bytes(record)
    except Exception:
        return ""

    is_patch = kind == "patch" or (kind == "" and len(data) == libcodec.PATCH_ROW_SIZE)
    is_perf = kind == "performance" or (
        kind == "" and len(data) == libcodec.PERFORMANCE_ROW_SIZE
    )

    if kind not in ("", "patch", "performance"):
        # Explicit but unknown kind.
        return ""

    if is_patch:
        return _patch_row_note(data)
    if is_perf:
        return _performance_row_note(data)
    return ""


def _patch_row_note(data: bytes) -> str:
    try:
        _patch, private_waveseq, flags = libcodec.decode_patch_row(data)
    except Exception:
        return ""

    if flags & libcodec.FLAG_INCOMPLETE:
        text = "incomplete closure"
    else:
        count = _count_sequence_headers(private_waveseq)
        if count == 0:
            text = "no wave sequences"
        elif count == 1:
            text = "1 sequence"
        else:
            text = f"{count} sequences"

    if flags & libcodec.FLAG_NEEDS_PCM:
        text += ", needs WSC PCM card"
    return text


def _performance_row_note(data: bytes) -> str:
    try:
        _perf, refs, flags = libcodec.decode_performance_row(data)
    except Exception:
        return ""

    digest_count = 0
    rom_count = 0
    missing = False
    for ref in refs:
        rtype = ref[0]
        if rtype == libcodec.REF_DIGEST:
            digest_count += 1
        elif rtype == libcodec.REF_ROM:
            rom_count += 1
        elif rtype == libcodec.REF_MISSING:
            missing = True
        elif rtype == libcodec.REF_UNUSED:
            pass
        else:
            # Unknown ref type: be conservative, don't raise.
            missing = True

    parts: list[str] = []
    label = "patch" if digest_count == 1 else "patches"
    parts.append(f"{digest_count} {label}")
    if rom_count:
        rom_label = "ROM"
        # Keep the example shape "1 ROM" / "2 ROM" is a bit odd, but example
        # says "1 ROM"; use "ROM" as the noun (counted) which reads fine.
        parts.append(f"{rom_count} {rom_label}")

    text = ", ".join(parts)
    if (flags & libcodec.FLAG_INCOMPLETE) or missing:
        text += ", incomplete"
    return text


def record_detail_lines(row: SyxRecord) -> list[str]:
    """Return plain detail lines for one stored library row.

    Never renders markup and never sends MIDI. Wrong-width or undecodable
    record bytes yield the fallback summary rather than raising.
    """
    try:
        summary = row_note(row.record, row.kind) or "unreadable canonical record"
    except Exception:
        summary = "unreadable canonical record"
    source = row.source_label or row.source_path or ""
    return [
        f"row: {row.id}",
        f"name: {row.name}",
        f"kind: {row.kind}",
        f"summary: {summary}",
        f"favourite: {'yes' if row.favourite else 'no'}",
        f"rating: {row.rating}",
        f"tags: {row.tags}",
        f"note: {row.note}",
        f"source: {source}",
    ]


LIBRARY_HELP_SECTIONS: HelpSections = (
    (
        "Sysex library (offline)",
        (
            (
                "",
                "This is an offline library view. Preview, send, capture and "
                "import are not wired here; unit writes retain the existing "
                "fenced bank path.",
            ),
            ("T", "Cycle the kind filter (patch / performance / all)."),
            ("d", "Show detail for the selected record."),
            ("?", "Show this help."),
            ("H", "Hide the selected row, or restore it in hidden view."),
            ("v", "Cycle view: all / favourites / non-favourites / hidden."),
            (
                "B",
                "Back up the library to the backups directory (file-backed "
                "libraries only).",
            ),
            ("D", "Open the dedupe screen."),
            ("f / * / t / n", "Edit favourite, rating, tags and note annotations."),
            ("/ V s", "Search, filter by rating, and change sort order."),
            ("Esc / q", "Close the library screen."),
        ),
    ),
)

DEDUPE_HELP_SECTIONS: HelpSections = (
    (
        "Dedupe (offline)",
        (
            (
                "",
                "This is an offline dedupe view. Preview, send, capture and "
                "import are not wired here; unit writes retain the existing "
                "fenced bank path.",
            ),
            (
                "k / m / d",
                "Hard-delete a duplicate (keep/remove/confirm as offered). "
                "Confirmation is required before a hard-delete.",
            ),
            ("H", "Hide a row instead of deleting it (reversible)."),
            ("s", "Show similar (near-duplicate) pairs."),
            (
                "Esc",
                "In similarity view, return to exact mode; then close the "
                "dedupe screen.",
            ),
            ("?", "Show this help."),
            ("close", "Close the dedupe screen (Esc / q)."),
            ("", "The last usable referenced patch cannot be hard-deleted."),
        ),
    ),
)


def capture_items_from_source(
    source: deps.Source,
    *,
    label: str,
    annotations: Mapping[str, Tuple[bool, int, str, str]] | None = None,
) -> List[CaptureItem]:
    """Build :class:`CaptureItem` values from one loaded bank source.

    Canonical rows are built with :func:`kws.libcodec.build_library_rows` for
    ``source`` (passed as its own sources mapping so cross-references resolve
    within the bank). Rows are enumerated in the order
    ``build_library_rows`` returns them (patches first, then performances,
    each in ascending slot order) and assigned a deterministic per-kind slot
    ordinal: patches ``0..n-1``, performances ``0..m-1``.

    ``annotations`` maps ``"{kind}:{slot}"`` to
    ``(favourite, rating, tags, note)``; missing keys default to
    ``(False, 0, "", "")``. The ``source_label`` is set to ``label`` on every
    item.
    """
    rows = libcodec.build_library_rows(source, sources={source.scope_id: source})
    note_map: Mapping[str, Tuple[bool, int, str, str]] = (
        {} if annotations is None else annotations
    )
    next_slot: dict[str, int] = {}
    items: List[CaptureItem] = []
    for row in rows:
        slot = next_slot.get(row.kind, 0)
        next_slot[row.kind] = slot + 1
        key = f"{row.kind}:{slot}"
        favourite, rating, tags, note = note_map.get(key, (False, 0, "", ""))
        items.append(
            CaptureItem(
                slot=slot,
                name=row.name,
                record=row.record,
                kind=row.kind,
                favourite=bool(favourite),
                rating=int(rating),
                tags=str(tags),
                note=str(note),
                source_label=label,
            )
        )
    return items


class RowCaptureSource:
    """A small :class:`~vinsynlib.ui.library.CaptureSource` adapter.

    Wraps callables so capture items (and optional per-slot failures) can come
    from any in-memory or lazily built source without coupling this module to
    MIDI or a device.
    """

    def __init__(
        self,
        label: str,
        items: Callable[[], List[CaptureItem]],
        failures: Callable[[], Sequence[Tuple[int, str]]] | None = None,
    ) -> None:
        self._label = str(label)
        self._items = items
        self._failures = failures

    def label(self) -> str:
        """The human-readable name of this capture source."""
        return self._label

    def items(self) -> List[CaptureItem]:
        """Return the capture items (a fresh list copy)."""
        return list(self._items())

    def failures(self) -> List[Tuple[int, str]]:
        """Return per-slot failure (slot, sentence) pairs, or ``[]``."""
        if self._failures is None:
            return []
        return [(int(slot), str(sentence)) for slot, sentence in self._failures()]


def source_bank_from_rows(rows: Sequence[SyxRecord], *, label: str) -> SourceBank:
    """Convert stored library rows into a :class:`SourceBank` hand-off.

    Each active row becomes a :class:`SourceRow` with its record bytes and
    annotations copied verbatim. Rows whose ``active`` flag is false are
    skipped silently. The returned bank is marked ``library_selection=True`` so
    a downstream mapping screen may offer library filters.
    """
    out: list[SourceRow] = []
    for row in rows:
        if not row.active:
            continue
        out.append(
            SourceRow(
                name=row.name,
                record=row.record,
                kind=row.kind,
                slot=None,
                favourite=bool(row.favourite),
                rating=int(row.rating),
                tags=str(row.tags),
                note=str(row.note),
                source_kind=str(row.source_kind),
                source_label=str(row.source_label),
                source_path=str(row.source_path),
            )
        )
    return SourceBank(label=str(label), rows=tuple(out), library_selection=True)


def build_library_screen(
    library: SyxLibrary | None = None, **kwargs: Any
) -> LibraryScreen:
    """Construct the shared :class:`LibraryScreen` wired for kwsed.

    When ``library`` is ``None`` a :class:`~kws.syxdb.SyxLibrary` is opened at
    :func:`~kws.syxdb.default_path`. The caller owns the library and is
    responsible for closing it; this function never closes a library passed in.
    If the factory opened the default store and construction fails, the store
    is closed before the exception is raised.

    Defaults configure the shared offline library screen (detail/help/hidden/
    backup and exact/similar dedupe). Explicit keyword arguments, including
    ``None`` or ``False``, override these defaults.
    """
    opened: SyxLibrary | None = None
    if library is None:
        opened = SyxLibrary(default_path())
        library = opened
    try:
        kwargs.setdefault("favorites", library)
        kwargs.setdefault("row_note", row_note)
        kwargs.setdefault("kind_cycle", ("patch", "performance"))
        kwargs.setdefault("detail_provider", record_detail_lines)
        kwargs.setdefault("help_sections", LIBRARY_HELP_SECTIONS)
        kwargs.setdefault("dedupe_screen", True)
        kwargs.setdefault("similar_provider", libraryadapters.similar_provider)
        kwargs.setdefault("dedupe_compare_lines", libraryadapters.compare_pair_lines)
        kwargs.setdefault("dedupe_help_sections", DEDUPE_HELP_SECTIONS)
        if "erase_guard" not in kwargs or "discard_guard" not in kwargs:
            guard = libraryadapters.make_discard_guard(library)
            kwargs.setdefault("erase_guard", guard)
            kwargs.setdefault("discard_guard", guard)
        if "backup_dir" not in kwargs:
            lib_path = getattr(library, "path", None)
            try:
                path_text = os.fspath(lib_path) if lib_path is not None else ""
            except TypeError:
                path_text = ""
            if isinstance(path_text, str) and path_text and path_text != ":memory:":
                backup_root = Path(path_text)
                kwargs.setdefault(
                    "backup_dir",
                    lambda backup_root=backup_root: backup_root.parent / "backups",
                )
        return LibraryScreen(library, **kwargs)
    except Exception:
        if opened is not None:
            opened.close()
        raise
