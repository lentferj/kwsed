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

"""Library row builder. Every fixture here is invented."""

from __future__ import annotations

from kws import deps
from kws import libcodec as lc
from kws import records as r
from tests.test_bankbuild import make_patch, make_performance, make_waveseq
from vinsynlib import syxdb


def _ws(chains, names=None):
    bank, _starts = make_waveseq(chains)
    # make_waveseq from test_bankbuild doesn't take names; build manually when needed
    return bank


def _ws_with_names(chains, names=None):
    # test_bankbuild.make_waveseq returns (bank, starts) and names steps Seq{n}.
    # It ignores names arg; good enough for these tests.
    bank, _starts = make_waveseq(chains)
    return bank


class TestBuildLibraryRowsBasic:
    def test_patches_then_performances_with_lengths_and_names(self):
        ws = _ws({0: [40, 41]})
        patch_seq = make_patch("Alpha", waves=((0, 0), (0, 40), (0, 41), (0, 42)))
        patch_plain = make_patch("Beta", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        perf = make_performance("Show", parts=((0, 0),))
        src = deps.Source(
            scope_id="RAM1",
            patches=[patch_seq, patch_plain],
            performances=[perf],
            waveseq=ws,
            bank_number=0,
        )

        rows = lc.build_library_rows(src)

        assert len(rows) == 3
        assert [row.kind for row in rows] == ["patch", "patch", "performance"]
        assert [row.name for row in rows] == ["Alpha", "Beta", "Show"]
        assert [len(row.record) for row in rows] == [
            lc.PATCH_ROW_SIZE,
            lc.PATCH_ROW_SIZE,
            lc.PERFORMANCE_ROW_SIZE,
        ]
        assert rows[0].incomplete is False
        assert rows[1].incomplete is False
        assert rows[2].incomplete is False


class TestBuildLibraryRowsDigestRef:
    def test_performance_ref_digest_matches_patch_and_resolves(self):
        ws = _ws({0: [40, 41]})
        patch0 = make_patch("Lead", waves=((0, 0), (0, 40), (0, 41), (0, 42)))
        patch1 = make_patch("Pad", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        perf = make_performance("Scene", parts=((0, 0),))
        src = deps.Source(
            scope_id="RAM1",
            patches=[patch0, patch1],
            performances=[perf],
            waveseq=ws,
            bank_number=0,
        )

        rows = lc.build_library_rows(src)
        patch_row = rows[0]
        perf_row = rows[2]

        _perf_rec, refs, flags = lc.decode_performance_row(perf_row.record)
        assert refs[0][0] == lc.REF_DIGEST
        digest = bytes(refs[0][1:33])
        assert digest == bytes.fromhex(
            syxdb.sound_digest(patch_row.record, "patch", lc.CODEC)
        )
        assert not (flags & lc.FLAG_INCOMPLETE)

        out = lc.decanonicalize_performance(perf_row.record, lookup=lambda d: (0, 0))
        parts = r.performance_parts(out)
        assert (parts[0].bank, parts[0].patch) == (0, 0)  # own bank = RAM1 = 0
        assert not parts[1].used


class TestBuildLibraryRowsRomAndMissing:
    def test_rom_ref_symbolic_and_not_incomplete(self):
        patch = make_patch("Solo", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        perf = make_performance("Mix", parts=((4, 7),))  # bank 4 is ROM
        src = deps.Source(
            scope_id="RAM1",
            patches=[patch],
            performances=[perf],
            waveseq=None,
            bank_number=0,
        )

        rows = lc.build_library_rows(src)
        perf_row = rows[1]
        _perf, refs, flags = lc.decode_performance_row(perf_row.record)
        assert refs[0][0] == lc.REF_ROM
        assert refs[0][1] == 4
        assert refs[0][2] == 7
        assert not (flags & lc.FLAG_INCOMPLETE)
        assert perf_row.incomplete is False

    def test_missing_writable_patch_ref_is_incomplete(self):
        perf = make_performance("Broken", parts=((0, 9),))  # no patch 9
        src = deps.Source(
            scope_id="RAM1",
            patches=[],
            performances=[perf],
            waveseq=None,
            bank_number=0,
        )

        rows = lc.build_library_rows(src)
        assert len(rows) == 1
        perf_row = rows[0]
        _perf, refs, flags = lc.decode_performance_row(perf_row.record)
        assert refs[0][0] == lc.REF_MISSING
        assert flags & lc.FLAG_INCOMPLETE
        assert perf_row.incomplete is True

    def test_patch_missing_waveseq_is_incomplete_and_propagates_to_performance(self):
        # Patch references writable sequence but source has no waveseq.
        patch = make_patch("NeedsWs", waves=((0, 0), (0, 40), (0, 41), (0, 42)))
        perf = make_performance("UsesIt", parts=((0, 0),))
        src = deps.Source(
            scope_id="RAM1",
            patches=[patch],
            performances=[perf],
            waveseq=None,
            bank_number=0,
        )

        rows = lc.build_library_rows(src)
        patch_row = rows[0]
        perf_row = rows[1]

        assert patch_row.incomplete is True
        _p, _ws, pflags = lc.decode_patch_row(patch_row.record)
        assert pflags & lc.FLAG_INCOMPLETE

        # Performance references that incomplete in-source patch: must be incomplete.
        _perf, refs, flags = lc.decode_performance_row(perf_row.record)
        # The patch exists and has a digest, so canonicalize_performance resolves
        # it as REF_DIGEST; the builder must still flag the performance incomplete
        # because the referenced patch was incomplete.
        assert refs[0][0] == lc.REF_DIGEST
        assert flags & lc.FLAG_INCOMPLETE
        assert perf_row.incomplete is True

    def test_missing_external_waveseq_does_not_fall_back_to_local_bank(self):
        patch = make_patch("ForeignSeq", waves=((1, 0), (0, 40), (0, 41), (0, 42)))
        local_ws = _ws({0: [40, 41]})
        local = deps.Source(
            scope_id="RAM1",
            patches=[patch],
            performances=[],
            waveseq=local_ws,
            bank_number=0,
        )
        foreign = deps.Source(
            scope_id="RAM2",
            patches=[],
            performances=[],
            waveseq=None,
            bank_number=1,
        )

        rows = lc.build_library_rows(local, sources={"RAM2": foreign})

        assert rows[0].incomplete is True
        assert lc.patch_row_is_incomplete(rows[0].record)


class TestBuildLibraryRowsRelocationInvariance:
    def test_same_content_different_banks_yields_identical_rows(self):
        ws = _ws({0: [40, 41, 42]})
        # Same content, different writable source bank (RAM1=0, RAM3=2).
        # The patch's wave bank references its own bank in each case.
        patch_a = make_patch("Mover", waves=((0, 0), (0, 40), (0, 41), (0, 42)))
        patch_b = make_patch("Mover", waves=((2, 0), (0, 40), (0, 41), (0, 42)))
        perf_a = make_performance("MoverP", parts=((0, 0), (4, 2)))
        perf_b = make_performance("MoverP", parts=((2, 0), (4, 2)))

        src_a = deps.Source(
            scope_id="RAM1",
            patches=[patch_a],
            performances=[perf_a],
            waveseq=ws,
            bank_number=0,
        )
        src_b = deps.Source(
            scope_id="RAM3",
            patches=[patch_b],
            performances=[perf_b],
            waveseq=ws,
            bank_number=2,
        )

        rows_a = lc.build_library_rows(src_a)
        rows_b = lc.build_library_rows(src_b)

        assert len(rows_a) == len(rows_b) == 2
        # Names unchanged / same.
        assert rows_a[0].name == rows_b[0].name == "Mover"
        assert rows_a[1].name == rows_b[1].name == "MoverP"
        # Byte-identical canonical rows.
        assert rows_a[0].record == rows_b[0].record
        assert rows_a[1].record == rows_b[1].record
        # Sound digests equal (explicitly as requested).
        assert syxdb.sound_digest(
            rows_a[0].record, "patch", lc.CODEC
        ) == syxdb.sound_digest(rows_b[0].record, "patch", lc.CODEC)
        # Performance refs same (digest ref points to same patch digest).
        _pa, refs_a, _fa = lc.decode_performance_row(rows_a[1].record)
        _pb, refs_b, _fb = lc.decode_performance_row(rows_b[1].record)
        assert refs_a == refs_b

    def test_performance_resolves_patch_from_another_writable_bank(self):
        foreign_patch = make_patch("OtherBank")
        foreign = deps.Source(
            scope_id="RAM2",
            patches=[foreign_patch],
            performances=[],
            waveseq=None,
            bank_number=1,
        )
        perf = make_performance("CrossBank", parts=((1, 0),))
        local = deps.Source(
            scope_id="RAM1",
            patches=[],
            performances=[perf],
            waveseq=None,
            bank_number=0,
        )

        rows = lc.build_library_rows(local, sources={"RAM2": foreign})

        _performance, refs, flags = lc.decode_performance_row(rows[0].record)
        assert refs[0][0] == lc.REF_DIGEST
        assert not (flags & lc.FLAG_INCOMPLETE)


class TestBuildLibraryRowsEmpty:
    def test_empty_source_returns_empty_list(self):
        src = deps.Source(
            scope_id="RAM1", patches=[], performances=[], waveseq=None, bank_number=0
        )
        assert lc.build_library_rows(src) == []
