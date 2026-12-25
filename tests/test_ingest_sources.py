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

"""Tests for kwsed.ingest_sources grouping and merge behaviour."""

from __future__ import annotations

from pathlib import Path
from typing import List

import pytest

from kws import deps
from kws import messages as m
from kws.exceptions import UnsupportedFormat
from kws.types import ImportedBank
from kwsed.ingest_sources import (
    GroupedBank,
    GroupIssue,
    group_staged_files,
    source_context,
)
from tests.test_bankbuild import make_patch, make_performance, make_waveseq
from vinsynlib.staging import ImportFile


def _perf_dump(name: str = "Copper Dawn") -> bytes:
    recs = [make_performance(name, ((0, 0),)) for _ in range(50)]
    return m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 0, b"".join(recs))


def _patch_dump(name: str = "Slate Echo") -> bytes:
    recs = [make_patch(name) for _ in range(35)]
    return m.frame_bulk(m.Function.ALL_PATCH_DUMP, 0, b"".join(recs))


def _ws_dump() -> bytes:
    ws, _ = make_waveseq({0: [40, 41], 1: [42]})
    return m.frame_bulk(m.Function.ALL_WAVESEQ_DUMP, 0, ws)


def _import_file(
    tmp_path: Path, name: str, data: bytes, *, display: str | None = None
) -> ImportFile:
    local = tmp_path / name
    local.write_bytes(data)
    return ImportFile(
        provenance=str(local),
        display_path=display if display is not None else str(local),
        local_path=local,
    )


def _bank(
    *,
    scope: str = "RAM1",
    perfs: bool = False,
    patches: bool = False,
    waveseq: bool = False,
    label: str = "bank",
    note: str = "",
    perf_name: str = "Copper Dawn",
    patch_name: str = "Slate Echo",
) -> ImportedBank:
    perf_records = (
        [make_performance(perf_name, ((0, 0),)) for _ in range(50)] if perfs else []
    )
    patch_records = [make_patch(patch_name) for _ in range(35)] if patches else []
    ws, _ = make_waveseq({0: [40, 41]})
    return ImportedBank(
        label=label,
        scope=scope,
        format="sysex",
        source=deps.Source(
            scope_id=scope,
            performances=perf_records,
            patches=patch_records,
            waveseq=ws if waveseq else None,
            bank_number=0,
        ),
        notes=note,
    )


def test_one_file_full_bank_gives_one_grouped_bank(tmp_path: Path) -> None:
    # One file containing performances + patches + waveseq.
    data = _perf_dump() + _patch_dump() + _ws_dump()
    item = _import_file(tmp_path, "full.syx", data)

    grouped, issues = group_staged_files([item])

    assert issues == []
    assert len(grouped) == 1
    g = grouped[0]
    assert isinstance(g, GroupedBank)
    assert g.provenance == (item.provenance,)
    assert len(g.source.performances) == 50
    assert len(g.source.patches) == 35
    assert g.source.waveseq is not None


def test_companion_files_merge_into_one_bank(tmp_path: Path) -> None:
    # Three companion files for the same bank, named like a split package.
    perf = _import_file(
        tmp_path,
        "River_Performances.syx",
        _perf_dump(),
        display="River_Performances.syx",
    )
    patch = _import_file(
        tmp_path, "River_Patches.syx", _patch_dump(), display="River_Patches.syx"
    )
    ws = _import_file(
        tmp_path, "River_Waveseq.syx", _ws_dump(), display="River_Waveseq.syx"
    )

    grouped, issues = group_staged_files([perf, patch, ws])

    assert issues == []
    assert len(grouped) == 1
    g = grouped[0]
    assert len(g.source.performances) == 50
    assert len(g.source.patches) == 35
    assert g.source.waveseq is not None
    assert g.provenance == (perf.provenance, patch.provenance, ws.provenance)


def test_competitor_same_component_kept_separate(tmp_path: Path) -> None:
    # Two patch files with different contents are real alternatives.
    p1 = _import_file(tmp_path, "River_Patches_A.syx", _patch_dump("Slate Echo"))
    p2 = _import_file(tmp_path, "River_Patches_B.syx", _patch_dump("Iron Bloom"))

    # Give them the same display dir+stem so they land in the same group.
    p1 = ImportFile(p1.provenance, "River_Patches.syx", p1.local_path)
    p2b_local = tmp_path / "River_Patches_alt.syx"
    p2b_local.write_bytes(_patch_dump("Iron Bloom"))
    p2 = ImportFile(str(p2b_local), "River_Patches.syx", p2b_local)

    grouped, issues = group_staged_files([p1, p2])

    assert issues == []
    assert len(grouped) == 2
    names = {m.decode_name(g.source.patches[0]) for g in grouped}
    assert names == {"Slate Echo", "Iron Bloom"}
    assert grouped[0].provenance == (p1.provenance,)
    assert grouped[1].provenance == (p2.provenance,)


def test_byte_identical_duplicate_collapsed(tmp_path: Path) -> None:
    data = _patch_dump("Slate Echo")
    a = _import_file(tmp_path, "dup_a.syx", data, display="River_Patches.syx")
    # Same bank content, different filename/suffix form: normalizes to same stem.
    b = _import_file(tmp_path, "dup_b.syx", data, display="River_Patch.syx")

    grouped, issues = group_staged_files([a, b])

    assert issues == []
    assert len(grouped) == 1
    # First provenance list kept.
    assert grouped[0].provenance == (a.provenance,)


def test_corrupt_file_reports_issue_and_continues(tmp_path: Path) -> None:
    good = _import_file(tmp_path, "good.syx", _perf_dump(), display="good.syx")
    bad_local = tmp_path / "bad.syx"
    bad_local.write_bytes(b"not a sysex at all")
    bad = ImportFile(str(bad_local), "bad.syx", bad_local)
    also_good = _import_file(tmp_path, "also.syx", _patch_dump(), display="also.syx")

    grouped, issues = group_staged_files([bad, good, also_good])

    # Groups are ordered by (display dir, normalized stem, first-seen).
    # Stems: "also", "bad", "good" -> also_good, (bad issue only), good.
    assert len(grouped) == 2
    assert grouped[0].provenance == (also_good.provenance,)
    assert grouped[0].source.patches
    assert grouped[1].provenance == (good.provenance,)
    assert grouped[1].source.performances
    assert len(issues) == 1
    assert issues[0].provenance == bad.provenance
    assert issues[0].reason


def test_fake_reader_groups_by_normalized_stem_and_display_dir() -> None:
    # Two display dirs, same stem name in each: should form two groups.
    files = [
        ImportFile(
            "prov:a-perf",
            "setA/Pack_Performances.syx",
            Path("/tmp/stage/a1.syx"),  # noqa: S108
        ),
        ImportFile(
            "prov:b-perf",
            "setB/Pack_Performances.syx",
            Path("/tmp/stage/b1.syx"),  # noqa: S108
        ),
        ImportFile("prov:a-patch", "setA/Pack_Patches.syx", Path("/tmp/stage/a2.syx")),  # noqa: S108
        ImportFile("prov:b-patch", "setB/Pack_Patches.syx", Path("/tmp/stage/b2.syx")),  # noqa: S108
    ]

    def fake_reader(path: str) -> List[ImportedBank]:
        if path.endswith("a1.syx"):
            return [_bank(perfs=True, label="a-perf")]
        if path.endswith("a2.syx"):
            return [_bank(patches=True, label="a-patch")]
        if path.endswith("b1.syx"):
            return [_bank(perfs=True, label="b-perf", perf_name="Moss Field")]
        if path.endswith("b2.syx"):
            return [_bank(patches=True, label="b-patch", patch_name="Rust Wire")]
        raise AssertionError(path)

    grouped, issues = group_staged_files(files, reader=fake_reader)

    assert issues == []
    assert len(grouped) == 2
    # Deterministic: setA group first (display dir sort), then setB.
    assert grouped[0].provenance == ("prov:a-perf", "prov:a-patch")
    assert grouped[1].provenance == ("prov:b-perf", "prov:b-patch")
    assert m.decode_name(grouped[0].source.performances[0]) == "Copper Dawn"
    assert m.decode_name(grouped[1].source.performances[0]) == "Moss Field"
    assert m.decode_name(grouped[0].source.patches[0]) == "Slate Echo"
    assert m.decode_name(grouped[1].source.patches[0]) == "Rust Wire"


def test_directory_companions_merge_by_display_dir(tmp_path: Path) -> None:
    # Files share the same display directory and normalized stem.
    perf = _import_file(
        tmp_path,
        "p.syx",
        _perf_dump(),
        display="packs/Meadow/Meadow_Performances.syx",
    )
    patch = _import_file(
        tmp_path,
        "q.syx",
        _patch_dump(),
        display="packs/Meadow/Meadow_Patches.syx",
    )
    ws = _import_file(
        tmp_path,
        "w.syx",
        _ws_dump(),
        display="packs/Meadow/Meadow_Waveseq.syx",
    )

    grouped, issues = group_staged_files([perf, patch, ws])

    assert issues == []
    assert len(grouped) == 1
    assert grouped[0].source.performances
    assert grouped[0].source.patches
    assert grouped[0].source.waveseq is not None
    assert grouped[0].provenance == (perf.provenance, patch.provenance, ws.provenance)


def test_fake_reader_deterministic_order_by_display_dir_then_stem() -> None:
    files = [
        ImportFile("prov:z", "zeta/Thing_Performances.syx", Path("/tmp/z.syx")),  # noqa: S108
        ImportFile("prov:a", "alpha/Thing_Performances.syx", Path("/tmp/a.syx")),  # noqa: S108
        ImportFile("prov:m", "alpha/Other_Performances.syx", Path("/tmp/m.syx")),  # noqa: S108
    ]

    def fake_reader(path: str) -> List[ImportedBank]:
        return [_bank(perfs=True, label=path)]

    grouped, issues = group_staged_files(files, reader=fake_reader)

    assert issues == []
    assert [g.provenance for g in grouped] == [
        ("prov:m",),  # alpha/Other
        ("prov:a",),  # alpha/Thing
        ("prov:z",),  # zeta/Thing
    ]


def test_unsupported_format_reported_as_issue() -> None:
    files = [ImportFile("prov:bad", "broken.bin", Path("/tmp/broken.bin"))]  # noqa: S108

    def fake_reader(path: str) -> List[ImportedBank]:
        raise UnsupportedFormat("nope")

    grouped, issues = group_staged_files(files, reader=fake_reader)

    assert grouped == []
    assert len(issues) == 1
    assert issues[0] == GroupIssue(provenance="prov:bad", reason="nope")


def test_non_identical_overlap_kept_as_separate_candidates() -> None:
    # Same component type, different content -> two candidates.
    files = [
        ImportFile("prov:1", "Bank_Patches.syx", Path("/tmp/p1.syx")),  # noqa: S108
        ImportFile("prov:2", "Bank_Patches.syx", Path("/tmp/p2.syx")),  # noqa: S108
    ]

    def fake_reader(path: str) -> List[ImportedBank]:
        if path.endswith("p1.syx"):
            return [_bank(patches=True, patch_name="Slate Echo")]
        return [_bank(patches=True, patch_name="Iron Bloom")]

    grouped, issues = group_staged_files(files, reader=fake_reader)

    assert issues == []
    assert len(grouped) == 2
    assert grouped[0].provenance == ("prov:1",)
    assert grouped[1].provenance == ("prov:2",)


def test_identical_content_different_bank_number_is_kept() -> None:
    # Distinct bank identities must remain available for references.
    shared = _bank(perfs=True, patches=True, waveseq=True, perf_name="Copper Dawn")
    other = ImportedBank(
        label=shared.label,
        scope="RAM2",
        format=shared.format,
        source=deps.Source(
            scope_id="RAM2",
            performances=list(shared.source.performances),
            patches=list(shared.source.patches),
            waveseq=shared.source.waveseq,
            bank_number=1,
        ),
        notes=shared.notes,
    )
    files = [
        ImportFile("prov:a", "dir/Bank.syx", Path("/tmp/a.syx")),  # noqa: S108
        ImportFile("prov:b", "dir/Bank.syx", Path("/tmp/b.syx")),  # noqa: S108
    ]

    def fake_reader(path: str) -> List[ImportedBank]:
        return [shared] if path.endswith("a.syx") else [other]

    grouped, issues = group_staged_files(files, reader=fake_reader)

    assert issues == []
    assert len(grouped) == 2
    assert grouped[0].provenance == ("prov:a",)


def test_reader_value_error_reported_as_issue() -> None:
    files = [ImportFile("prov:x", "x.syx", Path("/tmp/x.syx"))]  # noqa: S108

    def fake_reader(path: str) -> List[ImportedBank]:
        raise ValueError("broken payload")

    grouped, issues = group_staged_files(files, reader=fake_reader)

    assert grouped == []
    assert issues == [GroupIssue(provenance="prov:x", reason="broken payload")]


def test_ambiguous_companions_are_not_merged_or_used_as_context(
    tmp_path: Path,
) -> None:
    files = [
        ImportFile("perf", "Pack_Performances.syx", tmp_path / "perf.syx"),
        ImportFile("patch1", "Pack_Patches.syx", tmp_path / "patch1.syx"),
        ImportFile("patch2", "Pack_Patches.syx", tmp_path / "patch2.syx"),
        ImportFile("waves", "Pack_Waveseq.syx", tmp_path / "waves.syx"),
    ]

    def reader(path: str) -> List[ImportedBank]:
        if path.endswith("perf.syx"):
            return [_bank(perfs=True)]
        if path.endswith("waves.syx"):
            return [_bank(waveseq=True, scope="RAM2")]
        name = "Slate Echo" if path.endswith("patch1.syx") else "Iron Bloom"
        bank = _bank(patches=True, scope="RAM2", patch_name=name)
        bank.source.bank_number = 1
        return [bank]

    # Give the wave bank the same bank identity as the patch alternatives.
    def corrected_reader(path: str) -> List[ImportedBank]:
        result = reader(path)
        if path.endswith("waves.syx"):
            result[0].source.bank_number = 1
        return result

    grouped, issues = group_staged_files(files, reader=corrected_reader)
    assert not issues
    assert len(grouped) == 4
    perf = next(item for item in grouped if item.source.performances)
    assert set(source_context(perf, grouped)) == {"RAM1"}
    assert all(not (item.source.patches and item.source.waveseq) for item in grouped)
