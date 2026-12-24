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

"""Canonical patch row codec. Every fixture here is invented."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest

from kws import deps
from kws import libcodec as lc
from kws import records as r


def make_patch(
    name: str = "Invented",
    waves: tuple[tuple[int, int], ...] = (
        (0, 40),
        (0, 41),
        (0, 42),
        (0, 43),
    ),
) -> bytes:
    rec = bytearray(r.PATCH_SIZE)
    rec[0 : len(name)] = name.encode("ascii")
    for i, (bank, wave) in enumerate(waves):
        r.set_patch_wave(rec, i, bank=bank, wave=wave)
    return bytes(rec)


def make_waveseq(
    chains: Mapping[int, Sequence[int | tuple[int, int, int, int]]],
    names: dict[int, str] | None = None,
) -> bytes:
    """Build a wave-sequence bank.

    ``chains`` maps sequence number -> list of step specs.  A step spec is
    either an int wave number or a tuple ``(wave, forward, back, loop)``.
    ``names`` optionally maps sequence number -> name string.
    """
    bank = bytearray(r.WAVESEQ_BANK_SIZE)
    names = names or {}
    step = 1
    for seq, specs in chains.items():
        head = r.SEQ_BASE + seq * r.SEQ_SIZE
        bank[head] = (step >> 8) & 0xFF
        bank[head + 1] = step & 0xFF
        bank[head + 2] = (step >> 8) & 0xFF  # start_link defaults to link
        bank[head + 3] = step & 0xFF
        for k, spec in enumerate(specs):
            if isinstance(spec, int):
                wave, fwd, back, loop = (
                    spec,
                    (step + 1 if k + 1 < len(specs) else 0),
                    0,
                    0,
                )
            else:
                wave, fwd, back, loop = spec
            at = r.STEP_BASE + step * r.STEP_SIZE
            bank[at + 7] = wave & 0xFF
            r.set_step_links(bank, step, forward=fwd, back=back, loop=loop)
            step += 1
        name = str(names.get(seq, f"Sq{seq}")).encode("ascii")[: r.SEQNAME_SIZE]
        at_name = r.SEQNAME_BASE + seq * r.SEQNAME_SIZE
        bank[at_name : at_name + len(name)] = name
    return bytes(bank)


def source(
    scope_id: str, waveseq: bytes | None, *, bank_number: int | None = None
) -> deps.Source:
    return deps.Source(
        scope_id=scope_id,
        patches=[],
        performances=[],
        waveseq=waveseq,
        bank_number=bank_number,
    )


class TestRowEncodeDecode:
    def test_round_trip(self):
        patch = make_patch("Alpha")
        waveseq = make_waveseq({0: [40, 41]})
        row = lc.encode_patch_row(patch, waveseq, flags=lc.FLAG_NEEDS_PCM)
        assert len(row) == lc.PATCH_ROW_SIZE == 9214
        got_patch, got_ws, got_flags = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == waveseq
        assert got_flags == lc.FLAG_NEEDS_PCM

    def test_encode_defaults_to_empty_waveseq(self):
        patch = make_patch("Beta")
        row = lc.encode_patch_row(patch)
        got_patch, got_ws, got_flags = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)
        assert got_flags == 0

    def test_decode_rejects_bad_length_and_version(self):
        with pytest.raises(ValueError):
            lc.decode_patch_row(b"short")
        row = bytearray(lc.encode_patch_row(make_patch()))
        row[0] = 99
        with pytest.raises(ValueError):
            lc.decode_patch_row(bytes(row))

    def test_encode_rejects_bad_lengths(self):
        with pytest.raises(ValueError):
            lc.encode_patch_row(b"nope")
        with pytest.raises(ValueError):
            lc.encode_patch_row(make_patch(), b"nope")


class TestCanonicalizePatch:
    def test_relocated_patch_canonicalizes_identically(self):
        # Same patch+sequence content, but stored in different writable banks and
        # different sequence slots. The canonical row must be identical.
        seq_specs = [40, 41, 42]  # PCM wave numbers in steps
        ws_a = make_waveseq({5: seq_specs}, names={5: "Lead"})
        ws_b = make_waveseq({17: seq_specs}, names={17: "Lead"})

        patch_a = make_patch("Mover", waves=((0, 5), (0, 40), (0, 41), (0, 42)))
        patch_b = make_patch("Mover", waves=((2, 17), (0, 40), (0, 41), (0, 42)))

        src_a = {"RAM1": source("RAM1", ws_a, bank_number=0)}
        src_b = {"RAM3": source("RAM3", ws_b, bank_number=2)}

        row_a = lc.canonicalize_patch(patch_a, source_scope="RAM1", sources=src_a)
        row_b = lc.canonicalize_patch(patch_b, source_scope="RAM3", sources=src_b)

        assert row_a == row_b
        assert not lc.patch_row_is_incomplete(row_a)
        # The canonical patch should point at the private bank sentinel.
        got_patch, got_ws, flags = lc.decode_patch_row(row_a)
        assert flags == 0
        waves = r.patch_waves(got_patch)
        assert waves[0].bank == lc.CANONICAL_SEQ_BANK
        assert waves[0].wave == 0  # first (and only) canonical slot
        # PCM refs unchanged.
        assert (waves[1].bank, waves[1].wave) == (0, 40)
        assert (waves[2].bank, waves[2].wave) == (0, 41)
        assert (waves[3].bank, waves[3].wave) == (0, 42)
        assert got_ws != bytes(r.WAVESEQ_BANK_SIZE)

    def test_pcm_only_patch_has_empty_private_bank_and_no_flags(self):
        patch = make_patch("Plain", waves=((0, 40), (1, 41), (2, 42), (11, 43)))
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        got_patch, got_ws, flags = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)
        assert flags == 0

    def test_rom_sequence_ref_stays_symbolic(self):
        # Osc 0 references a sequence in ROM bank 4 (display 4 is ROM) - must
        # remain symbolic and not be inlined.
        patch = make_patch("RomRef", waves=((4, 3), (0, 40), (0, 41), (0, 42)))
        # Provide no sources at all; ROM refs must not cause incompleteness.
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        got_patch, got_ws, flags = lc.decode_patch_row(row)
        assert flags == 0
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)
        waves = r.patch_waves(got_patch)
        assert (waves[0].bank, waves[0].wave) == (4, 3)


class TestDecanonicalizePatch:
    def test_rewrites_to_target_bank_and_reproduces_closure(self):
        # One writable seq ref with a small chain, plus a ROM seq ref and PCM.
        ws = make_waveseq({2: [50, 51, 52]}, names={2: "Motif"})
        patch = make_patch("Mix", waves=((1, 2), (4, 7), (0, 45), (0, 46)))
        srcs = {"RAM2": source("RAM2", ws, bank_number=1)}
        row = lc.canonicalize_patch(patch, source_scope="RAM2", sources=srcs)

        got_patch, got_ws = lc.decanonicalize_patch(row, bank_number=11)
        assert got_ws is not None
        waves = r.patch_waves(got_patch)
        # Writable seq ref rewritten to target bank, canonical slot 0.
        assert (waves[0].bank, waves[0].wave) == (11, 0)
        # ROM seq ref stays symbolic.
        assert (waves[1].bank, waves[1].wave) == (4, 7)
        # PCM unchanged.
        assert (waves[2].bank, waves[2].wave) == (0, 45)
        assert (waves[3].bank, waves[3].wave) == (0, 46)

        # The private bank reproduces the closure walk.
        header = r.sequence_header(got_ws, 0)
        chain = deps.walk_sequence(got_ws, 0, scope_id="X")
        assert len(chain.steps) == 3
        step_waves = [r.step(got_ws, s)["wave"] for s in chain.steps]
        assert step_waves == [50, 51, 52]
        # start_link was remapped to the same start as link.
        assert header["start_link"] == header["link"]
        # Name copied to slot 0.
        name_bytes = bytes(got_ws[r.SEQNAME_BASE : r.SEQNAME_BASE + r.SEQNAME_SIZE])
        assert name_bytes.startswith(b"Motif")

    def test_incomplete_or_no_sequence_returns_none_waveseq(self):
        patch = make_patch("Plain", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources={})
        got_patch, got_ws = lc.decanonicalize_patch(row, bank_number=2)
        assert got_patch == patch
        assert got_ws is None

        # Incomplete row.
        bad_patch = make_patch("Bad", waves=((0, 5), (0, 40), (0, 41), (0, 42)))
        bad_row = lc.canonicalize_patch(bad_patch, source_scope="RAM1", sources={})
        assert lc.patch_row_is_incomplete(bad_row)
        got_patch2, got_ws2 = lc.decanonicalize_patch(bad_row, bank_number=2)
        assert got_patch2 == bad_patch
        assert got_ws2 is None


class TestCanonicalizeIncomplete:
    def test_missing_waveseq_yields_incomplete_and_zero_private_bank(self):
        patch = make_patch("NeedWs", waves=((0, 5), (0, 40), (0, 41), (0, 42)))
        srcs = {"RAM1": source("RAM1", None, bank_number=0)}  # no waveseq
        row = lc.canonicalize_patch(
            patch, source_scope="RAM1", sources=srcs, flags=lc.FLAG_NEEDS_PCM
        )
        got_patch, got_ws, flags = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)
        assert flags & lc.FLAG_INCOMPLETE
        assert flags & lc.FLAG_NEEDS_PCM  # caller flag preserved
        assert lc.patch_row_is_incomplete(row)

    def test_missing_source_yields_incomplete(self):
        patch = make_patch("NeedSrc", waves=((2, 1), (0, 40), (0, 41), (0, 42)))
        row = lc.canonicalize_patch(patch, source_scope="RAM3", sources={})
        assert lc.patch_row_is_incomplete(row)
        got_patch, got_ws, _ = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)

    def test_too_many_sequences_yields_incomplete(self):
        # 33 distinct sequence keys across two writable banks: 32 from bank 0
        # (seq 0 quotes seqs 1..31) plus 1 from bank 2 (osc 1 refs seq 0).
        specs = list(range(1, 32))  # quote seqs 1..31 (all < 32)
        chains = {0: specs}
        for i in range(1, 32):
            chains[i] = [40]
        ws0 = make_waveseq(chains)
        ws2 = make_waveseq({0: [40]})
        patch = make_patch("Big", waves=((0, 0), (2, 0), (0, 41), (0, 42)))
        srcs = {
            "RAM1": source("RAM1", ws0, bank_number=0),
            "RAM3": source("RAM3", ws2, bank_number=2),
        }
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources=srcs)
        assert lc.patch_row_is_incomplete(row)
        got_patch, got_ws, flags = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)
        assert flags == lc.FLAG_INCOMPLETE

    def test_too_many_steps_yields_incomplete(self):
        # Two sequences from different banks: 500 steps + 1 step = 501 total,
        # which cannot fit in the 500 usable slots of one private bank.
        ws0 = make_waveseq({0: [40] * 500})
        ws2 = make_waveseq({0: [41]})
        patch = make_patch("Long", waves=((0, 0), (2, 0), (0, 41), (0, 42)))
        srcs = {
            "RAM1": source("RAM1", ws0, bank_number=0),
            "RAM3": source("RAM3", ws2, bank_number=2),
        }
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources=srcs)
        assert lc.patch_row_is_incomplete(row)
        got_patch, got_ws, _ = lc.decode_patch_row(row)
        assert got_patch == patch
        assert got_ws == bytes(r.WAVESEQ_BANK_SIZE)


class TestCanonicalizeRoundTripInvariant:
    def test_decanonicalized_then_canonicalized_reproduces_row(self):
        ws = make_waveseq(
            {3: [60, 61, 62], 7: [63]},
            names={3: "Loop", 7: "Tap"},
        )
        # Two oscillators referencing two sequences in the same writable bank.
        patch = make_patch("Round", waves=((0, 3), (0, 7), (0, 44), (0, 45)))
        srcs = {"RAM1": source("RAM1", ws, bank_number=0)}
        row1 = lc.canonicalize_patch(
            patch, source_scope="RAM1", sources=srcs, flags=lc.FLAG_NEEDS_PCM
        )

        dec_patch, dec_ws = lc.decanonicalize_patch(row1, bank_number=2)
        assert dec_ws is not None
        # The decanonicalized patch points at bank 2 now.
        waves = r.patch_waves(dec_patch)
        assert waves[0].bank == 2
        assert waves[1].bank == 2

        # Re-canonicalize using the decanonicalized patch and its private bank
        # as the source for the target scope.
        target_srcs = {"RAM3": source("RAM3", dec_ws, bank_number=2)}
        row2 = lc.canonicalize_patch(
            dec_patch, source_scope="RAM3", sources=target_srcs, flags=lc.FLAG_NEEDS_PCM
        )

        assert row2 == row1

    def test_quoted_sequence_closure_is_relocated(self):
        # Seq 5 quotes seq 2 (wave < ROM_WAVE_BASE in a step). Both must travel.
        ws = make_waveseq(
            {
                5: [2, 50],  # step wave 2 quotes sequence 2; 50 is PCM
                2: [51, 52],
            },
            names={5: "Main", 2: "Sub"},
        )
        patch = make_patch("Quote", waves=((1, 5), (0, 40), (0, 41), (0, 42)))
        srcs = {"RAM2": source("RAM2", ws, bank_number=1)}
        row = lc.canonicalize_patch(patch, source_scope="RAM2", sources=srcs)
        assert not lc.patch_row_is_incomplete(row)

        got_patch, got_ws, flags = lc.decode_patch_row(row)
        assert flags == 0
        waves = r.patch_waves(got_patch)
        assert (waves[0].bank, waves[0].wave) == (lc.CANONICAL_SEQ_BANK, 0)

        # Slot 0 is seq 5 (seed), slot 1 is seq 2 (quoted) in closure order.
        chain0 = deps.walk_sequence(got_ws, 0, scope_id="X")
        waves0 = [r.step(got_ws, s)["wave"] for s in chain0.steps]
        # First step should now quote canonical slot 1 (seq 2), not original 2.
        assert waves0[0] == 1
        assert waves0[1] == 50

        chain1 = deps.walk_sequence(got_ws, 1, scope_id="X")
        waves1 = [r.step(got_ws, s)["wave"] for s in chain1.steps]
        assert waves1 == [51, 52]

        # Round-trip through decanonicalize/canonicalize.
        dec_patch, dec_ws = lc.decanonicalize_patch(row, bank_number=0)
        assert dec_ws is not None
        row2 = lc.canonicalize_patch(
            dec_patch,
            source_scope="RAM1",
            sources={"RAM1": source("RAM1", dec_ws, bank_number=0)},
        )
        assert row2 == row


class TestCanonicalizeMixedBanks:
    def test_two_writable_banks_both_relocated(self):
        ws0 = make_waveseq({1: [33, 34]}, names={1: "A"})
        ws2 = make_waveseq({2: [35, 36]}, names={2: "B"})
        patch = make_patch("Mix2", waves=((0, 1), (2, 2), (0, 40), (0, 41)))
        srcs = {
            "RAM1": source("RAM1", ws0, bank_number=0),
            "RAM3": source("RAM3", ws2, bank_number=2),
        }
        # source_scope is RAM1; osc 1 references bank 2 so sequence_holder
        # must resolve RAM3 by bank number.
        row = lc.canonicalize_patch(patch, source_scope="RAM1", sources=srcs)
        assert not lc.patch_row_is_incomplete(row)
        got_patch, got_ws, flags = lc.decode_patch_row(row)
        assert flags == 0
        waves = r.patch_waves(got_patch)
        assert waves[0].bank == lc.CANONICAL_SEQ_BANK
        assert waves[1].bank == lc.CANONICAL_SEQ_BANK
        # Both slots present.
        names = r.sequence_names(got_ws)
        assert "A" in names
        assert "B" in names
