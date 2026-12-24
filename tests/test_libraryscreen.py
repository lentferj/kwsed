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

"""Binding helpers for the shared library browser. All fixtures are invented."""

from __future__ import annotations

from pathlib import Path

import pytest

from kws import deps
from kws import libcodec as lc
from kws import records as r
from kws.syxdb import SyxLibrary
from kwsed.libraryscreen import (
    RowCaptureSource,
    build_library_screen,
    capture_items_from_source,
    row_note,
    source_bank_from_rows,
)
from vinsynlib.ui.library import CaptureItem, CaptureSource, LibraryScreen, SourceBank


def make_patch(
    name: str = "Invented",
    waves: tuple[tuple[int, int], ...] = ((0, 40), (0, 41), (0, 42), (0, 43)),
) -> bytes:
    rec = bytearray(r.PATCH_SIZE)
    rec[0 : len(name)] = name.encode("ascii")
    for i, (bank, wave) in enumerate(waves):
        r.set_patch_wave(rec, i, bank=bank, wave=wave)
    return bytes(rec)


def make_waveseq(
    chains: dict[int, list[int]], names: dict[int, str] | None = None
) -> bytes:
    """Build a wave-sequence bank. ``chains`` maps seq -> list of wave ints."""
    bank = bytearray(r.WAVESEQ_BANK_SIZE)
    names = names or {}
    step = 1
    for seq, waves in chains.items():
        head = r.SEQ_BASE + seq * r.SEQ_SIZE
        bank[head] = (step >> 8) & 0xFF
        bank[head + 1] = step & 0xFF
        bank[head + 2] = (step >> 8) & 0xFF
        bank[head + 3] = step & 0xFF
        for k, wave in enumerate(waves):
            at = r.STEP_BASE + step * r.STEP_SIZE
            bank[at + 7] = int(wave) & 0xFF
            fwd = step + 1 if k + 1 < len(waves) else 0
            r.set_step_links(bank, step, forward=fwd, back=0, loop=0)
            step += 1
        name = str(names.get(seq, f"Sq{seq}")).encode("ascii")[: r.SEQNAME_SIZE]
        at_name = r.SEQNAME_BASE + seq * r.SEQNAME_SIZE
        bank[at_name : at_name + len(name)] = name
    return bytes(bank)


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


def source_with_patch(
    *,
    scope_id: str = "RAM1",
    bank_number: int = 0,
    patch_name: str = "Alpha",
    patch_waves: tuple[tuple[int, int], ...] = (
        (0, 40),
        (0, 41),
        (0, 42),
        (0, 43),
    ),
    waveseq: bytes | None = None,
) -> deps.Source:
    patch = make_patch(patch_name, waves=patch_waves)
    return deps.Source(
        scope_id=scope_id,
        bank_number=bank_number,
        patches=[patch],
        performances=[],
        waveseq=waveseq,
    )


class TestRowNotePatch:
    def test_canonical_patch_without_sequences(self) -> None:
        patch = make_patch("Plain", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        assert row_note(row) == "no wave sequences"
        assert row_note(row, "patch") == "no wave sequences"

    def test_canonical_patch_with_relocation_sequence(self) -> None:
        ws = make_waveseq({2: [50, 51, 52]}, names={2: "Motif"})
        patch = make_patch("Mover", waves=((0, 2), (0, 40), (0, 41), (0, 42)))
        srcs = {
            "RAM1": deps.Source(
                scope_id="RAM1", bank_number=0, patches=[], performances=[], waveseq=ws
            )
        }
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources=srcs)
        note = row_note(row)
        assert "sequence" in note
        assert note == "1 sequence"

    def test_incomplete_patch_row(self) -> None:
        patch = make_patch("Broken", waves=((0, 5), (0, 40), (0, 41), (0, 42)))
        # No waveseq source -> incomplete closure.
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        assert lc.patch_row_is_incomplete(row)
        assert row_note(row) == "incomplete closure"

    def test_needs_pcm_flag_mentions_wsc(self) -> None:
        patch = make_patch("Needs", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        row = lc.canonicalize_patch(
            patch, source_scope="RAM1", sources={}, flags=lc.FLAG_NEEDS_PCM
        )
        note = row_note(row)
        assert "WSC" in note
        assert "needs WSC PCM card" in note

    def test_magic_bytes_flag_mentions_wsc(self) -> None:
        # Handcraft the flag byte directly (header "magic"/flag bytes).
        patch = make_patch("Hand", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        row = bytearray(lc.encode_patch_row(patch, bytes(r.WAVESEQ_BANK_SIZE), flags=0))
        row[1] = lc.FLAG_NEEDS_PCM  # flag byte
        note = row_note(bytes(row))
        assert "WSC" in note

    def test_never_raises_on_wrong_width(self) -> None:
        assert row_note(b"short") == ""
        assert row_note(b"short", "patch") == ""
        assert row_note(b"", "") == ""

    def test_unknown_kind_returns_empty(self) -> None:
        patch = make_patch("Plain")
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        assert row_note(row, "banjo") == ""

    def test_accepts_match_object_as_second_arg(self) -> None:
        # The shared screen may call row_note(record, match).
        patch = make_patch("Plain", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        assert row_note(row, object()) == "no wave sequences"


class TestRowNotePerformance:
    def test_two_digest_refs_and_one_rom(self) -> None:
        perf = make_performance("Combo", parts=((0, 0), (1, 2), (4, 5)))
        digest_a = b"a" * 32
        digest_b = b"b" * 32

        def resolve_patch(bank: int, patch: int) -> bytes | None:
            if (bank, patch) == (0, 0):
                return digest_a
            if (bank, patch) == (1, 2):
                return digest_b
            return None

        row = lc.canonicalize_performance(perf, resolve_patch=resolve_patch)
        note = row_note(row)
        assert "2 patches" in note
        assert "1 ROM" in note
        assert note == "2 patches, 1 ROM"

    def test_incomplete_performance_mentions_incomplete(self) -> None:
        # Writable part that cannot be resolved -> REF_MISSING + FLAG_INCOMPLETE.
        perf = make_performance("Broken", parts=((0, 0), (2, 1)))
        row = lc.canonicalize_performance(perf, resolve_patch=lambda bank, patch: None)
        _p, _refs, flags = lc.decode_performance_row(row)
        assert flags & lc.FLAG_INCOMPLETE
        note = row_note(row)
        assert "incomplete" in note

    def test_performance_no_parts(self) -> None:
        perf = make_performance("Empty", parts=())
        row = lc.canonicalize_performance(perf, resolve_patch=lambda b, p: None)
        note = row_note(row)
        assert note == "0 patches"

    def test_unknown_kind_returns_empty_for_performance_sized(self) -> None:
        perf = make_performance("Empty", parts=())
        row = lc.canonicalize_performance(perf, resolve_patch=lambda b, p: None)
        assert row_note(row, "mystery") == ""


class TestCaptureItemsFromSource:
    def test_one_patch_source(self) -> None:
        src = source_with_patch(patch_name="Alpha")
        items = capture_items_from_source(src, label="RAM1 bank")
        assert len(items) == 1
        item = items[0]
        assert isinstance(item, CaptureItem)
        assert item.name == "Alpha"
        assert item.kind == "patch"
        assert item.slot == 0
        assert item.source_label == "RAM1 bank"
        assert item.favourite is False
        assert item.rating == 0
        assert item.tags == ""
        assert item.note == ""
        # Record is the canonical row bytes.
        rows = lc.build_library_rows(src, sources={src.scope_id: src})
        assert item.record == rows[0].record

    def test_annotations_applied(self) -> None:
        src = source_with_patch(patch_name="Bravo")
        annotations = {"patch:0": (True, 4, "lead,bright", "my note")}
        items = capture_items_from_source(
            src, label="Card bank", annotations=annotations
        )
        assert len(items) == 1
        item = items[0]
        assert item.favourite is True
        assert item.rating == 4
        assert item.tags == "lead,bright"
        assert item.note == "my note"
        assert item.source_label == "Card bank"

    def test_per_kind_slot_ordinals(self) -> None:
        # Two patches then one performance => patch slots 0,1 and perf slot 0.
        p1 = make_patch("One")
        p2 = make_patch("Two")
        perf = make_performance("Scene", parts=())
        src = deps.Source(
            scope_id="RAM1",
            bank_number=0,
            patches=[p1, p2],
            performances=[perf],
            waveseq=None,
        )
        items = capture_items_from_source(src, label="L")
        assert [(it.kind, it.slot, it.name) for it in items] == [
            ("patch", 0, "One"),
            ("patch", 1, "Two"),
            ("performance", 0, "Scene"),
        ]


class TestRowCaptureSource:
    def test_protocol_and_label(self) -> None:
        src = RowCaptureSource(label="My Unit", items=lambda: [])
        assert isinstance(src, CaptureSource)
        assert src.label() == "My Unit"

    def test_items_returns_list_copy(self) -> None:
        original = [
            CaptureItem(slot=0, name="A", record=b"r1", kind="patch"),
            CaptureItem(slot=1, name="B", record=b"r2", kind="patch"),
        ]
        src = RowCaptureSource(label="X", items=lambda: original)
        got = src.items()
        assert got == original
        assert got is not original
        # Mutating the returned list must not mutate the original.
        got.pop()
        assert len(original) == 2

    def test_failures_default_and_provided(self) -> None:
        empty = RowCaptureSource(label="X", items=lambda: [])
        assert empty.failures() == []

        pairs = [(3, "slot 3: timeout"), (7, "slot 7: bad checksum")]
        with_failures = RowCaptureSource(
            label="Y", items=lambda: [], failures=lambda: pairs
        )
        got = with_failures.failures()
        assert got == [(3, "slot 3: timeout"), (7, "slot 7: bad checksum")]
        # Returns a list copy (fresh).
        got2 = with_failures.failures()
        assert got2 == got
        assert got2 is not got


class TestSourceBankFromRows:
    def test_converts_rows_and_skips_inactive(self, tmp_path: Path) -> None:
        lib = SyxLibrary(str(tmp_path / "lib.db"))
        try:
            row_a = lc.canonicalize_patch(
                make_patch("Alpha"), source_scope="RAM1", sources={}
            )
            row_b = lc.canonicalize_patch(
                make_patch("Beta"), source_scope="RAM1", sources={}
            )

            _id_a = lib.insert_record(
                row_a,
                kind="patch",
                favourite=True,
                rating=3,
                tags="warm, pad",
                note="first",
                source_kind="file",
                source_label="orig.syx",
                source_path="/tmp/orig.syx",  # noqa: S108
            )
            id_b = lib.insert_record(row_b, kind="patch", source_label="hidden one")
            lib.hide(id_b)

            # Include both active and inactive rows.
            rows = lib.list_records(kind="patch", order="id", inactive=True)
            assert len(rows) == 2
            assert any(not r.active for r in rows)

            bank = source_bank_from_rows(rows, label="Picked")
            assert isinstance(bank, SourceBank)
            assert bank.label == "Picked"
            assert bank.library_selection is True
            assert len(bank.rows) == 1

            sr = bank.rows[0]
            assert sr.name == "Alpha"
            assert sr.record == row_a
            assert sr.kind == "patch"
            assert sr.slot is None
            assert sr.favourite is True
            assert sr.rating == 3
            assert sr.tags == "warm, pad"
            assert sr.note == "first"
            assert sr.source_kind == "file"
            assert sr.source_label == "orig.syx"
            assert sr.source_path == "/tmp/orig.syx"  # noqa: S108
        finally:
            lib.close()


class TestBuildLibraryScreen:
    async def test_smoke_opens_and_dismisses(self, tmp_path: Path) -> None:
        from textual.app import App
        from textual.widgets import DataTable

        lib = SyxLibrary(str(tmp_path / "lib.db"))
        try:
            row = lc.canonicalize_patch(
                make_patch("Amber"), source_scope="RAM1", sources={}
            )
            lib.insert_record(row, kind="patch")

            screen = build_library_screen(lib)
            app: App[None] = App()
            async with app.run_test() as pilot:
                app.push_screen(screen)
                await pilot.pause()
                await pilot.pause()

                table = screen.query_one("#library-table", DataTable)
                assert table.row_count == 1
                row_values = list(table.get_row_at(0))
                # name column is second (id, name, ...)
                assert "Amber" in str(row_values[1])

                await pilot.press("escape")
                await pilot.pause()
                await pilot.pause()

                # Library was not closed by the screen.
                assert lib.get(1) is not None
                assert lib.list_records()[0].name == "Amber"
        finally:
            lib.close()

    async def test_q_dismisses(self, tmp_path: Path) -> None:
        from textual.app import App
        from textual.widgets import DataTable

        lib = SyxLibrary(str(tmp_path / "lib.db"))
        try:
            row = lc.canonicalize_patch(
                make_patch("Cedar"), source_scope="RAM1", sources={}
            )
            lib.insert_record(row, kind="patch")
            screen = build_library_screen(lib)
            app: App[None] = App()
            async with app.run_test() as pilot:
                app.push_screen(screen)
                await pilot.pause()
                await pilot.pause()
                table = screen.query_one("#library-table", DataTable)
                assert table.row_count == 1
                await pilot.press("q")
                await pilot.pause()
                await pilot.pause()
                # Store still usable.
                assert lib.count() == 1
        finally:
            lib.close()
