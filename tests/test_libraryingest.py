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

"""Tests for kwsed.libraryingest. Every name here is invented."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from kws import libcodec as lc
from kws import messages as m
from kws import records as r
from kws.syxdb import SyxLibrary
from kwsed.libraryingest import IngestSummary, import_path
from tests.test_bankbuild import make_patch, make_performance, make_waveseq
from vinsynlib.syxdb import DuplicatePolicy


def _store(tmp_path: Path, name: str = "lib.db") -> SyxLibrary:
    return SyxLibrary(str(tmp_path / name))


def _full_bank_syx(
    *,
    perf_name: str = "Copper Dawn",
    patch_name: str = "Slate Echo",
    wire_bank: int = 0,
) -> bytes:
    ws, _ = make_waveseq({0: [40, 41]})
    perfs = []
    for i in range(50):
        p = bytearray(make_performance(perf_name, ((0, 0),)))
        # Vary a non-masked byte (part 0 level) so each performance has a
        # distinct sound digest; names are masked and would not help.
        p[r.PART_BASE + 2] = i
        perfs.append(bytes(p))
    patches = [
        make_patch(
            patch_name,
            waves=((0, 40 + i), (0, 41), (0, 42), (0, 43)),
        )
        for i in range(35)
    ]
    return (
        m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, wire_bank, b"".join(perfs))
        + m.frame_bulk(m.Function.ALL_PATCH_DUMP, wire_bank, b"".join(patches))
        + m.frame_bulk(m.Function.ALL_WAVESEQ_DUMP, wire_bank, ws)
    )


def _patch_only_syx(*, patch_name: str = "Slate Echo", wire_bank: int = 0) -> bytes:
    patches = [
        make_patch(
            patch_name,
            waves=((0, 40 + i), (0, 41), (0, 42), (0, 43)),
        )
        for i in range(35)
    ]
    return m.frame_bulk(m.Function.ALL_PATCH_DUMP, wire_bank, b"".join(patches))


def _perf_only_syx(*, perf_name: str = "Copper Dawn", wire_bank: int = 0) -> bytes:
    perfs = []
    for i in range(50):
        p = bytearray(make_performance(perf_name, ((0, 0),)))
        p[r.PART_BASE + 2] = i
        perfs.append(bytes(p))
    return m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, wire_bank, b"".join(perfs))


def _ws_only_syx(*, wire_bank: int = 0) -> bytes:
    ws, _ = make_waveseq({0: [40, 41]})
    return m.frame_bulk(m.Function.ALL_WAVESEQ_DUMP, wire_bank, ws)


class TestImportSingleFile:
    def test_cross_bank_performance_resolves_patch_in_same_file(
        self, tmp_path: Path
    ) -> None:
        perf = make_performance("Copper Dawn", ((1, 0),))
        patch = make_patch("Slate Echo")
        path = tmp_path / "cross.syx"
        path.write_bytes(
            m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 0, perf * 50)
            + m.frame_bulk(m.Function.ALL_PATCH_DUMP, 1, patch * 35)
        )
        lib = _store(tmp_path)
        try:
            summary = import_path(str(path), lib, policy=DuplicatePolicy.BYPASS)
            assert summary.files_failed == 0
            perf_row = lib.list_records(kind="performance")[0]
            patch_row = lib.list_records(kind="patch")[0]
            _, refs, flags = lc.decode_performance_row(perf_row.record)
            from vinsynlib.syxdb import sound_digest

            assert not flags & lc.FLAG_INCOMPLETE
            assert refs[0][0] == lc.REF_DIGEST
            assert refs[0][1:33].hex() == sound_digest(
                patch_row.record, "patch", lc.CODEC
            )
        finally:
            lib.close()

    def test_complete_bank_imports_rows_and_metadata(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            summary = import_path(str(path), lib)

            assert isinstance(summary, IngestSummary)
            assert summary.scanned == 1
            assert summary.imported == 85  # 35 patches + 50 performances
            assert summary.skipped == 0
            assert summary.files_failed == 0
            assert summary.issues == ()
            assert summary.cancelled is False
            assert summary.hidden_skipped == 0

            patches = lib.list_records(kind="patch")
            perfs = lib.list_records(kind="performance")
            assert len(patches) == 35
            assert len(perfs) == 50

            # All rows came from this file.
            for row in patches + perfs:
                assert row.source_kind == "file"
                assert row.source_path == str(path.resolve())
                assert row.source_label
                assert row.name in {"Copper Dawn", "Slate Echo"}

            # Performance refs resolve to a patch in the same imported set.
            perf_row = lc.decode_performance_row(perfs[0].record)
            _perf_rec, refs, flags = perf_row
            assert not (flags & lc.FLAG_INCOMPLETE)
            assert refs[0][0] == lc.REF_DIGEST
            digest = bytes(refs[0][1:33])
            patch_digests = {
                bytes.fromhex(
                    __import__(
                        "vinsynlib.syxdb", fromlist=["sound_digest"]
                    ).sound_digest(p.record, "patch", lc.CODEC)
                )
                for p in patches
            }
            assert digest in patch_digests
        finally:
            lib.close()

    def test_reimport_discard_sound_skips(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            first = import_path(str(path), lib, policy=DuplicatePolicy.DISCARD_SOUND)
            assert first.imported == 85
            second = import_path(str(path), lib, policy=DuplicatePolicy.DISCARD_SOUND)
            assert second.imported == 0
            assert second.skipped == 85
            assert lib.count(kind="patch") == 35
            assert lib.count(kind="performance") == 50
        finally:
            lib.close()

    def test_reimport_bypass_duplicates(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            import_path(str(path), lib, policy=DuplicatePolicy.DISCARD_SOUND)
            again = import_path(str(path), lib, policy=DuplicatePolicy.BYPASS)
            assert again.imported == 85
            assert again.skipped == 0
            assert lib.count(kind="patch") == 70
            assert lib.count(kind="performance") == 100
        finally:
            lib.close()

    def test_bypass_reimports_hidden_rows(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            import_path(str(path), lib)
            hidden = lib.list_records(kind="performance")[0]
            lib.hide(hidden.id)

            again = import_path(str(path), lib, policy=DuplicatePolicy.BYPASS)

            assert again.imported == 85
            assert again.skipped == 0
            assert again.hidden_skipped == 0
            assert lib.count(kind="performance") == 99
        finally:
            lib.close()


class TestDirectoryAndGrouping:
    def test_cross_bank_companions_resolve_but_unrelated_files_do_not(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "banks"
        root.mkdir()
        perf = make_performance("Copper Dawn", ((1, 0),))
        data = m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 0, perf * 50)
        (root / "Pack_Performances.syx").write_bytes(data)
        (root / "Other_Performances.syx").write_bytes(data)
        (root / "Pack_Patches.syx").write_bytes(_patch_only_syx(wire_bank=1))
        lib = _store(tmp_path)
        try:
            summary = import_path(str(root), lib, policy=DuplicatePolicy.BYPASS)
            assert summary.files_failed == 0
            rows = lib.list_records(kind="performance")
            by_file = {}
            for row in rows:
                by_file[Path(row.source_path).name] = lc.decode_performance_row(
                    row.record
                )
            assert by_file["Pack_Performances.syx"][1][0][0] == lc.REF_DIGEST
            assert by_file["Other_Performances.syx"][1][0][0] == lc.REF_MISSING
        finally:
            lib.close()

    def test_companion_files_group_into_one_complete_bank(self, tmp_path: Path) -> None:
        root = tmp_path / "bank"
        root.mkdir()
        (root / "X_Performances.syx").write_bytes(_perf_only_syx())
        (root / "X_Patches.syx").write_bytes(_patch_only_syx())
        (root / "X_Waveseq.syx").write_bytes(_ws_only_syx())
        lib = _store(tmp_path)
        try:
            summary = import_path(str(root), lib)
            # Companion grouping should produce one logical bank.
            assert summary.scanned == 3
            assert summary.imported == 85
            assert summary.files_failed == 0
            patches = lib.list_records(kind="patch")
            perfs = lib.list_records(kind="performance")
            assert len(patches) == 35
            assert len(perfs) == 50
            # No patch is marked incomplete because waveseq was merged in.
            for row in patches:
                assert not lc.patch_row_is_incomplete(row.record)
        finally:
            lib.close()

    def test_recursive_finds_nested_nonrecursive_skips(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        nested = root / "nested"
        nested.mkdir(parents=True)
        (nested / "deep.syx").write_bytes(_patch_only_syx(patch_name="Deep Note"))
        lib = _store(tmp_path)
        try:
            summary = import_path(str(root), lib, recursive=False)
            assert summary.scanned == 0
            assert summary.imported == 0

            summary2 = import_path(str(root), lib, recursive=True)
            assert summary2.scanned == 1
            assert summary2.imported == 35
        finally:
            lib.close()


class TestArchive:
    def test_zip_archive_imports_and_stores_archive_provenance(
        self, tmp_path: Path
    ) -> None:
        archive = tmp_path / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("inner/factory.syx", _full_bank_syx())
        lib = _store(tmp_path)
        try:
            summary = import_path(str(archive), lib)
            assert summary.scanned == 1
            assert summary.imported == 85
            assert summary.files_failed == 0
            rows = lib.list_records(kind="patch")
            assert rows
            # Archive members carry durable archive-v1: provenance.
            assert rows[0].source_path.startswith("archive-v1:")
            # It should decode to the outer archive path.
            from vinsynlib.staging import decode_archive_provenance

            decoded = decode_archive_provenance(rows[0].source_path)
            assert decoded is not None
            outer, members = decoded
            assert Path(outer) == archive.resolve()
            assert members == ("inner/factory.syx",)
        finally:
            lib.close()


class TestHiddenAndErrors:
    def test_hidden_sound_is_not_reimported(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            first = import_path(str(path), lib)
            assert first.imported == 85
            # Hide one patch and one performance.
            patch = lib.list_records(kind="patch")[0]
            perf = lib.list_records(kind="performance")[0]
            lib.hide(patch.id)
            lib.hide(perf.id)
            assert lib.count(kind="patch") == 34
            assert lib.count(kind="performance") == 49

            again = import_path(str(path), lib)
            # The two hidden sounds must be skipped, not re-inserted.
            assert again.hidden_skipped >= 2
            assert again.imported == 0
            assert lib.count(kind="patch") == 34
            assert lib.count(kind="performance") == 49
        finally:
            lib.close()

    def test_corrupt_file_reported_but_good_file_imported(self, tmp_path: Path) -> None:
        root = tmp_path / "mixed"
        root.mkdir()
        (root / "good.syx").write_bytes(_patch_only_syx(patch_name="Good Tone"))
        # A .syx that is not a valid Korg dump will be reported by the reader
        # as an issue during grouping (UnsupportedFormat) or as a scan issue
        # depending on content; either way it must not block the good file.
        (root / "bad.syx").write_bytes(b"NOT A SYSEX DUMP AT ALL")

        lib = _store(tmp_path)
        try:
            summary = import_path(str(root), lib)
            assert summary.scanned == 2
            assert summary.imported == 35
            assert summary.files_failed >= 1
            assert summary.issues
            names = {row.name for row in lib.list_records(kind="patch")}
            assert "Good Tone" in names
        finally:
            lib.close()


class TestCancelAndProgress:
    def test_cancel_stops_midway(self, tmp_path: Path) -> None:
        # Two separate grouped banks (different dirs/stems so they don't merge).
        root = tmp_path / "banks"
        (root / "a").mkdir(parents=True)
        (root / "b").mkdir(parents=True)
        (root / "a" / "one.syx").write_bytes(_patch_only_syx(patch_name="Alpha One"))
        (root / "b" / "two.syx").write_bytes(_patch_only_syx(patch_name="Beta Two"))

        lib = _store(tmp_path)
        try:

            def cancel() -> bool:
                # Cancel after first row has been inserted.
                return lib.count() >= 1

            summary = import_path(str(root), lib, cancel=cancel)
            assert summary.cancelled is True
            assert summary.imported >= 1
            assert summary.imported < 70
        finally:
            lib.close()

    def test_progress_called_monotonically(self, tmp_path: Path) -> None:
        root = tmp_path / "banks"
        (root / "a").mkdir(parents=True)
        (root / "b").mkdir(parents=True)
        (root / "a" / "one.syx").write_bytes(_patch_only_syx(patch_name="Alpha One"))
        (root / "b" / "two.syx").write_bytes(_patch_only_syx(patch_name="Beta Two"))

        lib = _store(tmp_path)
        try:
            seen: list[tuple[int, int]] = []

            def progress(done: int, total: int, label: str) -> None:
                seen.append((done, total))

            summary = import_path(str(root), lib, progress=progress)
            assert summary.cancelled is False
            assert seen  # called at least once
            # Monotonic in done and consistent total.
            totals = {t for _, t in seen}
            assert len(totals) == 1
            total = seen[0][1]
            assert total == 2
            dones = [d for d, _ in seen]
            assert dones == sorted(dones)
            assert dones[0] >= 1
            assert dones[-1] == total
        finally:
            lib.close()


class TestAskPolicy:
    def test_per_hit_asks_and_respects_answer(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            first = import_path(str(path), lib)
            assert first.imported == 85

            asked: list[tuple[str, str, int]] = []

            def on_ask(row, matches):
                asked.append((row.kind, row.name, len(matches)))
                # Insert only patches, skip performances.
                return row.kind == "patch"

            second = import_path(
                str(path), lib, policy=DuplicatePolicy.PER_HIT, on_ask=on_ask
            )
            # Every row was a duplicate, so every row should have been asked.
            assert len(asked) == 85
            kinds = {k for k, _, _ in asked}
            assert kinds == {"patch", "performance"}
            # Patches inserted (BYPASS-like for accepted), perfs skipped.
            assert second.imported == 35
            assert second.skipped == 50
            assert lib.count(kind="patch") == 70
            assert lib.count(kind="performance") == 50
        finally:
            lib.close()

    def test_per_hit_without_callback_skips_safely(self, tmp_path: Path) -> None:
        path = tmp_path / "factory.syx"
        path.write_bytes(_full_bank_syx())
        lib = _store(tmp_path)
        try:
            import_path(str(path), lib)
            second = import_path(
                str(path), lib, policy=DuplicatePolicy.PER_HIT, on_ask=None
            )
            assert second.imported == 0
            assert second.skipped == 85
        finally:
            lib.close()
