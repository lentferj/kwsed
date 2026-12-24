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

"""The bound Wavestation library store: insert, search, duplicates, hiding.

Every store is an explicit temporary file. The real application data
directory, the unit and MIDI are never touched, and every name is invented.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from kws import libcodec as lc
from kws import records as r
from kws import syxdb
from vinsynlib import syxdb as shared


def make_patch(
    name: str = "Invented",
    waves: tuple[tuple[int, int], ...] = ((0, 40), (0, 41), (0, 42), (0, 43)),
) -> bytes:
    rec = bytearray(r.PATCH_SIZE)
    rec[0 : len(name)] = name.encode("ascii")
    for i, (bank, wave) in enumerate(waves):
        r.set_patch_wave(rec, i, bank=bank, wave=wave)
    return bytes(rec)


def make_performance(
    name: str = "Invented", parts: tuple[tuple[int, int], ...] = ()
) -> bytes:
    rec = bytearray(r.PERFORMANCE_SIZE)
    rec[0 : len(name)] = name.encode("ascii")
    for i in range(r.PARTS_PER_PERFORMANCE):
        r.set_performance_part(rec, i, bank=0, patch=r.UNUSED_PATCH)
    for i, (bank, patch) in enumerate(parts):
        r.set_performance_part(rec, i, bank=bank, patch=patch)
    return bytes(rec)


def patch_row(
    name: str = "Invented", *, waves: tuple[tuple[int, int], ...] = ()
) -> bytes:
    """A canonical patch row with no wave-sequence closure."""
    return lc.canonicalize_patch(
        make_patch(name, waves=waves or ((0, 40), (0, 41), (0, 42), (0, 43))),
        source_scope="RAM1",
        sources={},
    )


def performance_row(
    name: str = "Invented",
    parts: tuple[tuple[int, int], ...] = (),
    *,
    resolve: Callable[[int, int], bytes | None] | None = None,
) -> bytes:
    """A canonical performance row."""
    if resolve is None:

        def resolve(bank: int, patch: int) -> None:
            return None

    return lc.canonicalize_performance(
        make_performance(name, parts=parts), resolve_patch=resolve
    )


def row_of(library: syxdb.SyxLibrary, record_id: int) -> syxdb.SyxRecord:
    row = library.get(record_id)
    assert row is not None
    return row


@pytest.fixture
def library(tmp_path: Path) -> Iterator[syxdb.SyxLibrary]:
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    try:
        yield store
    finally:
        store.close()


# --- binding facts -----------------------------------------------------------


def test_application_name() -> None:
    assert syxdb.APP_NAME == "kwsed"


def test_default_path_uses_kwsed_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Do not touch the real user data dir: point the platform dir at tmp_path.
    monkeypatch.setattr(
        shared.__dict__["favorites"], "data_dir", lambda app: str(tmp_path / app)
    )
    path = syxdb.default_path()
    assert path == str(tmp_path / "kwsed" / shared.DB_NAME)
    assert path.endswith(shared.DB_NAME)


def test_kind_vocabulary() -> None:
    assert syxdb.PATCH == "patch"
    assert syxdb.PERFORMANCE == "performance"
    assert set(syxdb.CODEC.kinds) == {"patch", "performance"}


def test_store_uses_wavestation_codec(library: syxdb.SyxLibrary) -> None:
    assert isinstance(library.codec, lc.WavestationCodec)
    assert library.path.endswith("library.db")


def test_reexports() -> None:
    assert syxdb.DB_NAME == shared.DB_NAME
    assert syxdb.SCHEMA_VERSION == shared.SCHEMA_VERSION
    assert syxdb.SyxRecord is shared.SyxRecord
    assert syxdb.SyxMatch is shared.SyxMatch


# --- insert / get / list / count / find_matches ------------------------------


def test_patch_row_round_trips(library: syxdb.SyxLibrary) -> None:
    data = patch_row("Alpha")
    record_id = library.insert_record(data, kind="patch")
    row = row_of(library, record_id)
    assert row.id == record_id
    assert row.kind == "patch"
    assert row.record == data
    assert row.name == "Alpha"
    assert row.name_key == "alpha"
    assert row.active is True
    assert row.favourite is False
    assert row.rating == 0


def test_performance_row_round_trips(library: syxdb.SyxLibrary) -> None:
    data = performance_row("Bravo", parts=((0, 1), (4, 2)))
    record_id = library.insert_record(data, kind="performance")
    row = row_of(library, record_id)
    assert row.kind == "performance"
    assert row.record == data
    assert row.name == "Bravo"


def test_get_missing_returns_none(library: syxdb.SyxLibrary) -> None:
    assert library.get(9999) is None


def test_list_count_and_find_matches(library: syxdb.SyxLibrary) -> None:
    p1 = patch_row("One")
    p2 = patch_row("Two", waves=((0, 50), (0, 51), (0, 52), (0, 53)))
    perf = performance_row("Perf")
    id1 = library.insert_record(p1, kind="patch")
    library.insert_record(p2, kind="patch")
    library.insert_record(perf, kind="performance")

    assert library.count() == 3
    assert library.count(kind="patch") == 2
    assert library.count(kind="performance") == 1

    rows = library.list_records(kind="patch", order="id")
    assert [r.id for r in rows] == [id1, id1 + 1]
    assert library.list_records(kind="performance")[0].name == "Perf"

    # find_matches: identical sound matches, different sound does not.
    matches = library.find_matches(p1, "patch")
    assert [m.row.id for m in matches] == [id1]
    assert matches[0].tier in ("full", "fx-only", "remap")
    assert library.find_matches(p2, "patch")[0].row.name == "Two"
    # A different performance sound is not matched.
    other_perf = performance_row("Other", parts=((1, 7),))
    assert library.find_matches(other_perf, "performance") == []


def test_search_and_display_names(library: syxdb.SyxLibrary) -> None:
    id1 = library.insert_record(patch_row("Same"), kind="patch")
    id2 = library.insert_record(
        patch_row("Same", waves=((0, 1), (0, 2), (0, 3), (0, 4))), kind="patch"
    )
    id3 = library.insert_record(patch_row("Other"), kind="patch")

    found = library.search("same", kind="patch")
    assert [r.id for r in found] == [id1, id2]

    names = library.display_names(library.list_records(kind="patch", order="id"))
    assert names[id1] == "Same #1"
    assert names[id2] == "Same #2"
    assert names[id3] == "Other"


# --- digest helpers ----------------------------------------------------------


def test_digest_helpers_reject_wrong_kind_and_length() -> None:
    data = patch_row("Alpha")
    with pytest.raises(ValueError, match="unknown record kind"):
        syxdb.sound_digest(data, "nope")
    with pytest.raises(ValueError, match="unknown record kind"):
        syxdb.masked_sound(data, "nope")

    with pytest.raises(ValueError, match="patch record is"):
        syxdb.sound_digest(b"short", "patch")
    with pytest.raises(ValueError, match="performance record is"):
        syxdb.masked_sound(b"short", "performance")


def test_sound_digest_ignores_name() -> None:
    a = patch_row("Alpha")
    b = patch_row("Zebra")
    # Same patch content, different name.
    assert a != b
    assert syxdb.sound_digest(a, "patch") == syxdb.sound_digest(b, "patch")
    assert syxdb.full_digest(a) != syxdb.full_digest(b)

    # Masked sound keeps the non-name bytes identical but clears the name.
    ma = syxdb.masked_sound(a, "patch")
    mb = syxdb.masked_sound(b, "patch")
    assert ma == mb
    assert ma[:16] == bytes(16)  # name field zeroed


# --- duplicate groups / tiers ------------------------------------------------


def test_duplicate_groups_and_full_tier(library: syxdb.SyxLibrary) -> None:
    a = performance_row("One", parts=((4, 1),))
    b = performance_row("Two", parts=((4, 1),))  # same sound, different name
    id1 = library.insert_record(a, kind="performance")
    id2 = library.insert_record(b, kind="performance")

    groups = library.duplicate_groups(kind="performance")
    assert len(groups) == 1
    g = groups[0]
    assert isinstance(g, syxdb.DuplicateGroup)
    assert g.kind == "performance"
    assert {g.best.id, *(r.id for r in g.others)} == {id1, id2}

    tiers = g.with_tiers()
    assert tiers[0][1] == "full"
    assert tiers[0][0].id == g.best.id
    # same sound, different name -> full tier (name is masked, not FX)
    assert tiers[1][1] == "full"


def test_fx_only_tier_for_performance(library: syxdb.SyxLibrary) -> None:
    # Two canonical performance rows identical except their FX block.
    base = bytearray(make_performance("FxA", parts=((4, 1),)))
    other = bytearray(base)
    # Mutate an FX byte inside the performance FX block (perf offset 16, len 21).
    fx_start = 16
    other[fx_start + 10] = (other[fx_start + 10] ^ 0x3F) & 0x7F
    # Ensure we didn't touch the name.
    other[0:16] = base[0:16]
    row_a = lc.canonicalize_performance(bytes(base), resolve_patch=lambda b, p: None)
    row_b = lc.canonicalize_performance(bytes(other), resolve_patch=lambda b, p: None)

    id1 = library.insert_record(row_a, kind="performance")
    id2 = library.insert_record(row_b, kind="performance")

    groups = library.duplicate_groups(kind="performance")
    assert len(groups) == 1
    tiers = groups[0].with_tiers()
    tiers_by_id = {row.id: tier for row, tier in tiers}
    assert tiers_by_id[id1] == "full"
    assert tiers_by_id[id2] == "fx-only"


# --- annotations / discard ---------------------------------------------------


def test_annotations(library: syxdb.SyxLibrary) -> None:
    record_id = library.insert_record(patch_row("Ann"), kind="patch")
    library.set_favourite(record_id, True)
    library.set_rating(record_id, 4)
    library.set_tags(record_id, "lead,bright")
    library.set_note(record_id, "invented note")
    row = row_of(library, record_id)
    assert row.favourite is True
    assert row.rating == 4
    assert row.tags == "lead,bright"
    assert row.note == "invented note"

    assert library.toggle_favourite(record_id) is False
    assert row_of(library, record_id).favourite is False


def test_discard_merge_into(library: syxdb.SyxLibrary) -> None:
    # survivor has lower rating and no note/tags; donor has richer annotations.
    survivor = library.insert_record(patch_row("Keep"), kind="patch")
    donor = library.insert_record(patch_row("Drop"), kind="patch")
    library.set_rating(survivor, 2)
    library.set_rating(donor, 5)
    library.set_favourite(donor, True)
    library.set_tags(donor, "ambient")
    library.set_note(donor, "keep this")

    library.discard(donor, merge_into=survivor)

    assert library.get(donor) is None
    row = row_of(library, survivor)
    assert row.rating == 5
    assert row.favourite is True
    assert row.tags == "ambient"
    assert row.note == "keep this"


# --- hide / restore / list_hidden / hidden_sounds ----------------------------


def test_hide_restore_and_hidden_sounds(library: syxdb.SyxLibrary) -> None:
    a = patch_row("HideMe")
    b = patch_row("Other", waves=((0, 9), (0, 8), (0, 7), (0, 6)))
    id_a = library.insert_record(a, kind="patch")
    id_b = library.insert_record(b, kind="patch")

    library.hide(id_a)
    assert row_of(library, id_a).active is False
    # Default listing hides inactive rows.
    assert [r.id for r in library.list_records(kind="patch")] == [id_b]
    assert library.count(kind="patch") == 1
    assert library.count(kind="patch", inactive=True) == 2

    hidden = library.list_hidden(kind="patch")
    assert [r.id for r in hidden] == [id_a]

    index = library.hidden_sounds(kind="patch")
    assert len(index) == 1
    # Same sound (different name) is found by the index.
    renamed = patch_row("Renamed")
    assert [r.id for r in index.find(renamed, "patch")] == [id_a]
    # Different sound is not.
    assert index.find(b, "patch") == []

    library.restore(id_a)
    assert row_of(library, id_a).active is True


def test_hidden_performance_identity_includes_fx(library: syxdb.SyxLibrary) -> None:
    base = bytearray(make_performance("Hidden FX", parts=((4, 1),)))
    variant = bytearray(base)
    variant[16 + 10] ^= 0x3F
    row_a = lc.canonicalize_performance(bytes(base), resolve_patch=lambda b, p: None)
    row_b = lc.canonicalize_performance(bytes(variant), resolve_patch=lambda b, p: None)
    hidden_id = library.insert_record(row_a, kind="performance")
    library.insert_record(row_b, kind="performance")
    library.hide(hidden_id)

    hidden = library.hidden_sounds(kind="performance")
    assert [row.id for row in hidden.find(row_a, "performance")] == [hidden_id]
    assert hidden.find(row_b, "performance") == []
    assert library.list_hidden(kind="patch") == []


@pytest.mark.parametrize("kind", ["patch", "performance"])
def test_incomplete_rows_never_match_or_form_groups(
    library: syxdb.SyxLibrary, kind: str
) -> None:
    complete = patch_row() if kind == "patch" else performance_row()
    incomplete_buffer = bytearray(complete)
    incomplete_buffer[1] |= lc.FLAG_INCOMPLETE
    incomplete = bytes(incomplete_buffer)
    # Flags are masked from the digest, so this exercises mixed groups too.
    assert syxdb.sound_digest(complete, kind) == syxdb.sound_digest(incomplete, kind)
    bad1 = library.insert_record(incomplete, kind=kind, rating=5)
    bad2 = library.insert_record(incomplete, kind=kind)
    good1 = library.insert_record(complete, kind=kind)
    assert library.find_matches(incomplete, kind) == []
    assert [m.row.id for m in library.find_matches(complete, kind)] == [good1]
    assert library.duplicate_groups(kind=kind) == []
    good2 = library.insert_record(complete, kind=kind, rating=3)
    (group,) = library.duplicate_groups(kind=kind)
    assert group.best.id == good2
    assert [row.id for row in group.others] == [good1]
    library.hide(bad1)
    library.hide(good1)
    hidden = library.hidden_sounds(kind=kind)
    assert len(hidden) == 1
    assert hidden.find(incomplete, kind) == []
    assert [row.id for row in hidden.find(complete, kind)] == [good1]
    assert library.get(bad2) is not None
    assert {group.best.id, *(row.id for row in group.others)} == {good1, good2}
    (group,) = library.duplicate_groups(kind=kind, inactive=True)
    assert {group.best.id, *(row.id for row in group.others)} == {good1, good2}


# --- digest scheme marker / reindex -----------------------------------------


def test_ensure_digest_scheme_stamps_and_is_idempotent(tmp_path: Path) -> None:
    path = str(tmp_path / "lib.db")
    lib = syxdb.SyxLibrary(path)
    try:
        lib.insert_record(patch_row("One"), kind="patch")
    finally:
        lib.close()

    # Marker should be stamped.
    con = sqlite3.connect(path)
    try:
        row = con.execute(
            "SELECT value FROM library_meta WHERE key = ?",
            ("kwsed_digest_scheme",),
        ).fetchone()
        assert row is not None
        assert row[0] == "canonical-1"
    finally:
        con.close()

    # Reopening is idempotent and does not crash.
    lib2 = syxdb.SyxLibrary(path)
    try:
        assert lib2.count() == 1
    finally:
        lib2.close()

    con = sqlite3.connect(path)
    try:
        rows = con.execute(
            "SELECT value FROM library_meta WHERE key = ?",
            ("kwsed_digest_scheme",),
        ).fetchall()
        assert [r[0] for r in rows] == ["canonical-1"]
    finally:
        con.close()


def test_ensure_digest_scheme_reindexes_when_marker_missing(tmp_path: Path) -> None:
    path = str(tmp_path / "lib.db")
    lib = syxdb.SyxLibrary(path)
    try:
        record_id = lib.insert_record(patch_row("One"), kind="patch")
        # Corrupt the stored sound_digest to simulate an older scheme.
        con = lib._store._db  # test-only: reach the underlying connection
        con.execute(
            "UPDATE records SET sound_digest = 'stale' WHERE id = ?", (record_id,)
        )
        con.execute("DELETE FROM library_meta WHERE key = ?", ("kwsed_digest_scheme",))
        con.commit()
    finally:
        lib.close()

    # Reopen: marker missing + rows present => reindex and stamp.
    lib2 = syxdb.SyxLibrary(path)
    try:
        row = row_of(lib2, record_id)
        assert row.sound_digest == syxdb.sound_digest(row.record, row.kind)
        assert row.sound_digest != "stale"
    finally:
        lib2.close()

    con2: sqlite3.Connection = sqlite3.connect(path)
    try:
        marker = con2.execute(
            "SELECT value FROM library_meta WHERE key = ?",
            ("kwsed_digest_scheme",),
        ).fetchone()
        assert marker is not None and marker[0] == "canonical-1"
    finally:
        con2.close()


def test_open_memory_store_does_not_crash() -> None:
    # :memory: store has no on-disk meta to persist across instances, but open
    # must not crash and the scheme guard must be harmless.
    lib = syxdb.SyxLibrary(":memory:")
    try:
        rid = lib.insert_record(patch_row("Mem"), kind="patch")
        assert row_of(lib, rid).name == "Mem"
    finally:
        lib.close()


def test_default_path_does_not_touch_real_user_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Confirm we can redirect data dir and default_path follows it.
    monkeypatch.setattr(
        shared.__dict__["favorites"],
        "data_dir",
        lambda app: str(tmp_path / "xdg" / app),
    )
    p = syxdb.default_path()
    assert str(tmp_path) in p
    assert p.endswith("kwsed/" + shared.DB_NAME)


def test_display_names_no_suffix_for_unique(library: syxdb.SyxLibrary) -> None:
    id1 = library.insert_record(patch_row("Solo"), kind="patch")
    names = library.display_names([row_of(library, id1)])
    assert names[id1] == "Solo"
