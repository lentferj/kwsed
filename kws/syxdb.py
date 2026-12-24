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
#
# This module's structure follows the shared vinsynlib.syxdb binding pattern
# used by the sibling tg500ed project (tg500/syxdb.py), adapted to the
# Wavestation's kinds and codec.

"""A persistent library of Wavestation records: the shared store, bound.

The store itself is :mod:`vinsynlib.syxdb`'s -- the schema, the migration
fence, the duplicate policy engine and the digest arithmetic live there.
What kwsed keeps is the instrument's half, :class:`kws.libcodec.WavestationCodec`,
and the facts the shared class cannot know: the application name and its
default path, the two stored kinds, and the names the call sites and tests
use. This module is the binding between the two.

Names are never rewritten. A record's name is derived once by the codec, so a
name the unit centred keeps its leading spaces. Two imported records may
honestly share a name, so :meth:`SyxLibrary.display_names` adds a ``#n``
suffix at render time only, and the real name is what reaches the unit.

The sound fingerprint is the codec's: it masks the record's name bytes before
hashing. :func:`sound_digest` hashes that masked record; :func:`full_digest`
hashes the raw one, so a rename changes the latter only. A patch and a
performance never compare as duplicates: the grouping key is ``(kind,
sound_digest)``.

The file lives beside ``favorites.db`` in the per-platform data directory.
The stored digest scheme is stamped in ``library_meta`` so a library written
under an older scheme is re-indexed once on open.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from kws.libcodec import FLAG_INCOMPLETE, WavestationCodec
from vinsynlib import syxdb as _syxdb
from vinsynlib.syxdb import DB_NAME, SCHEMA_VERSION, SyxMatch, SyxRecord

# The shared module's own time module, exposed so tests can monkeypatch it the
# same way as the sibling binding does.
time: Any = _syxdb.__dict__["time"]

__all__ = [
    "APP_NAME",
    "DB_NAME",
    "PATCH",
    "PERFORMANCE",
    "SCHEMA_VERSION",
    "Bound",
    "CODEC",
    "DuplicateGroup",
    "HiddenSounds",
    "SyxLibrary",
    "SyxMatch",
    "SyxRecord",
    "default_path",
    "full_digest",
    "masked_sound",
    "sound_digest",
]

#: The application whose data directory holds the library.
APP_NAME = "kwsed"

#: The two stored sound kinds, the names the codec declares.
PATCH = "patch"
PERFORMANCE = "performance"

#: The canonical codec for Wavestation records.
CODEC = WavestationCodec()

#: Names the digest scheme the stored ``sound_digest`` column was computed
#: under. The shared schema cannot tell that a codec mask changed, so the
#: wrapper records the scheme in ``library_meta`` and re-indexes once when a
#: library written under an older scheme is opened.
_DIGEST_SCHEME_KEY = "kwsed_digest_scheme"
_DIGEST_SCHEME = "canonical-1"

#: The application's binding: its name, its paths, its codec.
Bound = _syxdb.bind(APP_NAME, CODEC)


def default_path() -> str:
    """Where the library lives unless ``--db`` says otherwise."""
    return Bound.default_path()


# --- digest helpers ----------------------------------------------------------
#
# The module-level helpers keep a two-argument spelling (record, kind) by
# binding the codec here. The shared library takes the codec as a third
# argument; call sites and tests call them the old way.


def _record_bytes(record: bytes | Sequence[int], kind: str) -> bytes:
    """One record of ``kind``, exactly the kind's size, or a refusal.

    The shared library validates on its own paths, but these helpers are also
    called directly and must refuse a wrong-sized record or an unknown kind
    with a clear refusal.
    """
    try:
        expected = CODEC.kinds[kind].record_bytes
    except KeyError as exc:
        raise ValueError(
            f"unknown record kind {kind!r}; known kinds: "
            f"{', '.join(sorted(CODEC.kinds))}"
        ) from exc
    data = bytes(record)
    if len(data) != expected:
        raise ValueError(f"a {kind} record is {expected} bytes, not {len(data)}")
    return data


def masked_sound(record: bytes | Sequence[int], kind: str) -> bytes:
    """The record with its name bytes cleared for ``kind``."""
    data = _record_bytes(record, kind)
    return _syxdb.masked_sound(data, kind, CODEC)


def sound_digest(record: bytes | Sequence[int], kind: str) -> str:
    """SHA-256 hex over :func:`masked_sound` for one record of ``kind``."""
    data = _record_bytes(record, kind)
    return _syxdb.sound_digest(data, kind, CODEC)


def full_digest(record: bytes | Sequence[int]) -> str:
    """The full-content fingerprint: SHA-256 hex over the raw record."""
    return _syxdb.full_digest(bytes(record))


def _incomplete(record: bytes | Sequence[int], kind: str) -> bool:
    """Whether a validated canonical row has unverified dependencies."""
    data = _record_bytes(record, kind)
    return bool(data[1] & FLAG_INCOMPLETE)


# --- duplicate groups --------------------------------------------------------


@dataclass(frozen=True)
class DuplicateGroup(_syxdb.DuplicateGroup):
    """Rows sharing one kind and sound fingerprint, and their survivor.

    The library's group, with :meth:`with_tiers` defaulting to the bound
    codec so the project's no-argument call sites keep working. The tier
    logic itself is the library's.
    """

    def with_tiers(
        self, codec: _syxdb.RecordCodec | None = None
    ) -> tuple[tuple[SyxRecord, str], ...]:
        """Every row with its tier against ``best``, the survivor first."""
        return super().with_tiers(CODEC if codec is None else codec)


# --- hidden sounds -----------------------------------------------------------


class HiddenSounds:
    """The hidden rows, indexed by exact sound, for import-time lookups.

    A hidden row is a decision: the user does not want that sound in the
    normal views. An import must not undo it by inserting the same sound
    again, so the ingest asks this index before it applies the duplicate
    policy. The test is deliberately stricter than the policy's: only the
    name is ignored, and performance FX are part of the hidden identity, so a
    record whose other parameters differ is a different sound and still
    imports. Active rows are never in the index.
    """

    def __init__(self, rows: Sequence[SyxRecord]) -> None:
        self._by_sound: dict[tuple[str, str, bytes | None], list[SyxRecord]] = {}
        for row in rows:
            try:
                if _incomplete(row.record, row.kind):
                    continue
                key = self._key(row.record, row.kind)
            except ValueError:
                continue  # an unreadable stored row can match nothing
            self._by_sound.setdefault(key, []).append(row)

    @staticmethod
    def _key(record: bytes | Sequence[int], kind: str) -> tuple[str, str, bytes | None]:
        """Return the hidden identity, retaining performance FX distinctions."""
        return (
            kind,
            sound_digest(record, kind),
            CODEC.fx_bytes(bytes(record), kind),
        )

    def __len__(self) -> int:
        return sum(len(rows) for rows in self._by_sound.values())

    def find(self, record: bytes | Sequence[int], kind: str) -> list[SyxRecord]:
        """Hidden rows of ``kind`` holding exactly this sound, in id order."""
        if _incomplete(record, kind):
            return []
        key = self._key(record, kind)
        return sorted(self._by_sound.get(key, ()), key=lambda row: row.id)


# --- store -------------------------------------------------------------------


class SyxLibrary:
    """The store, as kwsed's call sites know it.

    Delegating to the library's :class:`~vinsynlib.syxdb.SyxLibrary`, with
    the two facts the shared class cannot know supplied here: the default
    path beside this application's favourites, and the codec that answers
    its record questions. A missing id reads as ``None`` rather than raising
    :class:`KeyError`, and duplicate groups carry the bound codec so their
    tiers can be read without passing one at every call site.

    The wrapper spells its surface explicitly -- every method a call site
    uses is written out here, and there is no ``__getattr__`` fallback.
    """

    def __init__(
        self, path: str | None = None, *, codec: _syxdb.RecordCodec | None = None
    ) -> None:
        self.codec = CODEC if codec is None else codec
        self._store = _syxdb.SyxLibrary(
            default_path() if path is None else path, codec=self.codec
        )
        self._ensure_digest_scheme()

    def _ensure_digest_scheme(self) -> None:
        """Re-index once when the stored digests predate the current scheme.

        The marker lives in ``library_meta`` through the store's connection
        (guarded). Where that is not reachable, or the file cannot be written,
        the library is left as it is.
        """
        connection = getattr(self._store, "_db", None)
        if connection is None or not callable(getattr(connection, "execute", None)):
            return
        try:
            row = connection.execute(
                "SELECT value FROM library_meta WHERE key = ?",
                (_DIGEST_SCHEME_KEY,),
            ).fetchone()
            if row is not None and str(row[0]) == _DIGEST_SCHEME:
                return
            if self._store.count(inactive=True):
                self.reindex()
            with self._store.transaction():
                connection.execute(
                    "INSERT OR REPLACE INTO library_meta (key, value) VALUES (?, ?)",
                    (_DIGEST_SCHEME_KEY, _DIGEST_SCHEME),
                )
        except sqlite3.Error:
            return

    @property
    def path(self) -> str:
        """The file this store opened."""
        return self._store.path

    def close(self) -> None:
        self._store.close()

    def __enter__(self) -> "SyxLibrary":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """Run a multi-row operation under the lock, committed once."""
        with self._store.transaction():
            yield

    # --- writing ----------------------------------------------------------

    def insert_record(
        self,
        record: bytes | Sequence[int],
        *,
        kind: str,
        source_kind: str = "",
        source_path: str = "",
        source_slot: int | None = None,
        source_label: str = "",
        name: str | None = None,
        favourite: bool = False,
        rating: int = 0,
        tags: str = "",
        note: str = "",
    ) -> int:
        """Store one record of ``kind`` and return its new row id."""
        return self._store.insert_record(
            record,
            kind=kind,
            source_kind=source_kind,
            source_path=source_path,
            source_slot=source_slot,
            source_label=source_label,
            name=name,
            favourite=favourite,
            rating=rating,
            tags=tags,
            note=note,
        )

    def set_record(
        self,
        record_id: int,
        record: bytes | Sequence[int],
        *,
        kind: str | None = None,
        name: str | None = None,
    ) -> None:
        """Replace one row's bytes and recompute its derived keys."""
        self._store.set_record(record_id, record, kind=kind, name=name)

    def reindex(self) -> int:
        """Recompute every row's digests after a codec mask change.

        Walks every row through ``set_record``, which recomputes the name and
        digests in one transaction. Returns the number of rows visited.
        """
        rows = self._store.list_records(order="id", inactive=True)
        with self._store.transaction():
            for row in rows:
                self._store.set_record(row.id, row.record, kind=row.kind)
        return len(rows)

    # --- reading ----------------------------------------------------------

    def get(self, record_id: int) -> SyxRecord | None:
        """One row by id, or ``None`` when the library has no such row."""
        try:
            return self._store.get(record_id)
        except KeyError:
            return None

    def find_matches(self, record: bytes | Sequence[int], kind: str) -> list[SyxMatch]:
        """Active rows of ``kind`` that are the same sound as ``record``."""
        if _incomplete(record, kind):
            return []
        return [
            match
            for match in self._store.find_matches(record, kind=kind)
            if not _incomplete(match.row.record, match.row.kind)
        ]

    # --- hiding -----------------------------------------------------------

    def hide(self, record_id: int) -> None:
        """Hide one row from the normal views; nothing else changes."""
        self._store.set_active(record_id, False)

    def restore(self, record_id: int) -> None:
        """Show a hidden row again, with its id and annotations intact."""
        self._store.set_active(record_id, True)

    def list_hidden(self, *, kind: str | None = None) -> list[SyxRecord]:
        """Hidden rows only, in id order."""
        return [
            row
            for row in self._store.list_records(kind=kind, order="id", inactive=True)
            if not row.active
        ]

    def hidden_sounds(self, *, kind: str | None = None) -> HiddenSounds:
        """An index of the hidden rows, to ask "was this sound hidden?"."""
        return HiddenSounds(self.list_hidden(kind=kind))

    def list_records(
        self,
        *,
        kind: str | None = None,
        search: str | None = None,
        favourites: bool | None = None,
        rating_equal: int | None = None,
        rating_at_least: int | None = None,
        order: str = "id",
        inactive: bool = False,
    ) -> list[SyxRecord]:
        """Rows matching every given filter, in the requested order."""
        return self._store.list_records(
            kind=kind,
            search=search,
            favourites=favourites,
            rating_equal=rating_equal,
            rating_at_least=rating_at_least,
            order=order,
            inactive=inactive,
        )

    def search(
        self,
        pattern: str,
        *,
        kind: str | None = None,
        favourites: bool | None = None,
        rating_equal: int | None = None,
        rating_at_least: int | None = None,
        order: str = "id",
        inactive: bool = False,
    ) -> list[SyxRecord]:
        """Rows whose real name matches ``pattern``, in the requested order."""
        return self.list_records(
            kind=kind,
            search=pattern,
            favourites=favourites,
            rating_equal=rating_equal,
            rating_at_least=rating_at_least,
            order=order,
            inactive=inactive,
        )

    def count(self, *, kind: str | None = None, inactive: bool = False) -> int:
        """How many rows exist, active ones by default."""
        return self._store.count(kind=kind, inactive=inactive)

    def duplicate_groups(
        self, *, kind: str | None = None, inactive: bool = False
    ) -> list[DuplicateGroup]:
        """Stored rows whose sound digest is shared, one group each.

        The library's own groups, wrapped so :meth:`DuplicateGroup.with_tiers`
        keeps its no-argument spelling at the project's call sites.
        """
        groups = []
        for group in self._store.duplicate_groups(kind=kind, inactive=inactive):
            rows = sorted(
                (
                    row
                    for row in (group.best, *group.others)
                    if not _incomplete(row.record, row.kind)
                ),
                key=lambda row: row.id,
            )
            if len(rows) < 2:
                continue
            best = min(
                rows,
                key=lambda row: (
                    -row.rating,
                    not row.favourite,
                    row.imported_at,
                    row.id,
                ),
            )
            groups.append(
                DuplicateGroup(
                    digest=group.digest,
                    kind=group.kind,
                    best=best,
                    others=tuple(row for row in rows if row.id != best.id),
                )
            )
        groups.sort(
            key=lambda group: min(row.id for row in (group.best, *group.others))
        )
        return groups

    # --- annotations ------------------------------------------------------

    def set_favourite(self, record_id: int, favourite: bool = True) -> None:
        self._store.set_favourite(record_id, favourite)

    def toggle_favourite(self, record_id: int) -> bool:
        return self._store.toggle_favourite(record_id)

    def set_rating(self, record_id: int, stars: int) -> None:
        self._store.set_rating(record_id, stars)

    def set_tags(self, record_id: int, tags: str) -> None:
        self._store.set_tags(record_id, tags)

    def set_note(self, record_id: int, note: str) -> None:
        self._store.set_note(record_id, note)

    def set_active(self, record_id: int, active: bool) -> None:
        self._store.set_active(record_id, active)

    def discard(self, record_id: int, *, merge_into: int | None = None) -> None:
        """Delete one row, optionally merging its annotations into a survivor."""
        self._store.discard(record_id, merge_into=merge_into)

    # --- rendering --------------------------------------------------------

    def display_names(self, rows: Sequence[SyxRecord]) -> dict[int, str]:
        """Real names, suffixing only exact, case-sensitive name duplicates."""
        groups: dict[str, list[SyxRecord]] = {}
        for row in rows:
            groups.setdefault(row.name, []).append(row)
        names: dict[int, str] = {}
        for group in groups.values():
            ordered = sorted(group, key=lambda row: row.id)
            for rank, row in enumerate(ordered, start=1):
                names[row.id] = f"{row.name} #{rank}" if len(ordered) > 1 else row.name
        return names
