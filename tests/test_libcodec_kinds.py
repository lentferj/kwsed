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

"""Canonical performance rows and Wavestation codec. Every fixture invented."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from kws import libcodec as lc
from kws import records as r
from vinsynlib import syxdb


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


def digest32(label: str) -> bytes:
    return hashlib.sha256(label.encode("ascii")).digest()


class TestPerformanceRowEncodeDecode:
    def test_round_trip(self):
        perf = make_performance("Alpha", parts=((0, 1), (3, 4)))
        refs = []
        for i in range(r.PARTS_PER_PERFORMANCE):
            if i == 0:
                refs.append(bytes([lc.REF_DIGEST]) + digest32("p0") + b"\x00")
            elif i == 1:
                refs.append(bytes([lc.REF_ROM, 3, 4]) + b"\x00" * 31)
            else:
                refs.append(bytes([lc.REF_UNUSED]) + b"\x00" * 33)
        row = lc.encode_performance_row(perf, refs, flags=lc.FLAG_NEEDS_PCM)
        assert len(row) == lc.PERFORMANCE_ROW_SIZE == 457
        got_perf, got_refs, got_flags = lc.decode_performance_row(row)
        assert got_perf == perf
        assert got_refs == tuple(refs)
        assert got_flags == lc.FLAG_NEEDS_PCM

    def test_encode_rejects_bad_sizes(self):
        refs = [bytes([lc.REF_UNUSED]) + b"\x00" * 33] * 8
        with pytest.raises(ValueError):
            lc.encode_performance_row(b"short", refs)
        with pytest.raises(ValueError):
            lc.encode_performance_row(make_performance(), refs[:7])
        with pytest.raises(ValueError):
            lc.encode_performance_row(make_performance(), [b"x"] * 8)
        with pytest.raises(ValueError):
            lc.encode_performance_row(make_performance(), refs, flags=256)

    def test_decode_rejects_bad_size_and_version(self):
        with pytest.raises(ValueError):
            lc.decode_performance_row(b"short")
        refs = [bytes([lc.REF_UNUSED]) + b"\x00" * 33] * 8
        row = bytearray(lc.encode_performance_row(make_performance(), refs))
        row[0] = 99
        with pytest.raises(ValueError):
            lc.decode_performance_row(bytes(row))


class TestCanonicalizePerformance:
    def test_writable_rom_unused_and_missing(self):
        perf = make_performance(
            "Mix",
            parts=((0, 5), (4, 7), (1, 2)),
        )
        # part 0: writable RAM1 -> digest
        # part 1: ROM 5 (pos 4) -> symbolic ROM ref
        # part 2: writable RAM2 -> missing
        # rest unused
        dig = digest32("ram1-p5")

        def resolve(bank, patch):
            if (bank, patch) == (0, 5):
                return dig
            return None

        row = lc.canonicalize_performance(perf, resolve_patch=resolve)
        got_perf, refs, flags = lc.decode_performance_row(row)

        assert flags & lc.FLAG_INCOMPLETE
        # part 0
        assert refs[0][0] == lc.REF_DIGEST
        assert refs[0][1:33] == dig
        assert refs[0][33] == 0
        # part 1 ROM
        assert refs[1][0] == lc.REF_ROM
        assert refs[1][1] == 4
        assert refs[1][2] == 7
        assert refs[1][3:] == b"\x00" * 31
        # part 2 missing
        assert refs[2][0] == lc.REF_MISSING
        # The unresolved source slot remains identifiable, while the
        # canonical performance pointer itself is still zeroed below.
        assert refs[2][1:3] == bytes((1, 2))
        assert refs[2][3:] == b"\x00" * 31
        # rest unused
        for i in range(3, 8):
            assert refs[i][0] == lc.REF_UNUSED
            assert refs[i][1:] == b"\x00" * 33

        parts = r.performance_parts(got_perf)
        # writable refs zeroed
        assert (parts[0].bank, parts[0].patch) == (0, 0)
        assert (parts[2].bank, parts[2].patch) == (0, 0)
        # ROM ref pointer preserved
        assert (parts[1].bank, parts[1].patch) == (4, 7)
        # unused untouched
        assert not parts[3].used

    def test_rejects_bad_digest_length(self):
        perf = make_performance("Bad", parts=((0, 1),))
        with pytest.raises(ValueError):
            lc.canonicalize_performance(perf, resolve_patch=lambda b, p: b"too-short")

    def test_flags_preserved(self):
        perf = make_performance("Flags")
        row = lc.canonicalize_performance(
            perf, resolve_patch=lambda b, p: None, flags=lc.FLAG_NEEDS_PCM
        )
        _, _, flags = lc.decode_performance_row(row)
        assert flags & lc.FLAG_NEEDS_PCM
        assert not (flags & lc.FLAG_INCOMPLETE)  # no used parts


class TestDecanonicalizePerformance:
    def test_restores_parts_via_lookup(self):
        dig0 = digest32("one")
        dig2 = digest32("two")
        perf = make_performance("Src", parts=((0, 9), (5, 3), (2, 1)))
        row = lc.canonicalize_performance(
            perf,
            resolve_patch=lambda b, p: {(0, 9): dig0, (2, 1): dig2}[(b, p)],
        )

        def lookup(digest):
            mapping = {dig0: (1, 10), dig2: (11, 20)}
            if digest not in mapping:
                raise LookupError("not found")
            return mapping[digest]

        out = lc.decanonicalize_performance(row, lookup=lookup)
        parts = r.performance_parts(out)
        assert (parts[0].bank, parts[0].patch) == (1, 10)
        assert (parts[1].bank, parts[1].patch) == (5, 3)  # ROM preserved
        assert (parts[2].bank, parts[2].patch) == (11, 20)
        assert not parts[3].used
        # everything else preserved
        assert out[:16] == perf[:16]

    def test_unresolved_digest_raises_lookup_error(self):
        perf = make_performance("Miss", parts=((0, 1),))
        row = lc.canonicalize_performance(
            perf, resolve_patch=lambda b, p: digest32("x")
        )
        with pytest.raises(LookupError):
            lc.decanonicalize_performance(
                row, lookup=lambda d: (_ for _ in ()).throw(LookupError("nope"))
            )

    def test_missing_ref_refuses_valid_zero_pointer(self):
        perf = make_performance("Hole", parts=((0, 1),))
        row = lc.canonicalize_performance(perf, resolve_patch=lambda b, p: None)
        with pytest.raises(LookupError, match=r"part 0.*missing"):
            lc.decanonicalize_performance(
                row, lookup=lambda d: (_ for _ in ()).throw(AssertionError("no call"))
            )

    def test_round_trip_parts_equal(self):
        perf = make_performance("Round", parts=((0, 1), (10, 34), (11, 0), (3, 12)))
        dig_a = digest32("a")
        dig_c = digest32("c")

        def resolve(bank, patch):
            return {(0, 1): dig_a, (11, 0): dig_c}[(bank, patch)]

        row = lc.canonicalize_performance(perf, resolve_patch=resolve)

        def lookup(digest):
            return {dig_a: (0, 1), dig_c: (11, 0)}[digest]

        out = lc.decanonicalize_performance(row, lookup=lookup)
        out_parts = [(p.bank, p.patch, p.used) for p in r.performance_parts(out)]
        orig_parts = [(p.bank, p.patch, p.used) for p in r.performance_parts(perf)]
        assert out_parts == orig_parts


class TestRelocationInvariance:
    def test_same_digest_different_writable_slots_canonicalize_identically(self):
        # Same performance content but part points at different writable banks/slots.
        perf_a = make_performance("Move", parts=((0, 5), (4, 2)))
        perf_b = make_performance("Move", parts=((2, 17), (4, 2)))
        dig = digest32("same-sound")

        row_a = lc.canonicalize_performance(perf_a, resolve_patch=lambda b, p: dig)
        row_b = lc.canonicalize_performance(perf_b, resolve_patch=lambda b, p: dig)
        assert row_a == row_b


class TestWavestationCodec:
    def test_patch_name_and_masked_sound(self):
        codec = lc.WavestationCodec()
        patch = make_patch("Alpha", waves=((0, 40), (0, 41), (0, 42), (0, 43)))
        row = lc.encode_patch_row(patch)
        assert codec.name(row, "patch") == "Alpha"
        masked = syxdb.masked_sound(row, "patch", codec)
        assert isinstance(masked, bytes)
        assert len(masked) == lc.PATCH_ROW_SIZE
        # name bytes are masked (zeroed in the masked view)
        assert masked[lc.HEADER_SIZE : lc.HEADER_SIZE + 16] == b"\x00" * 16
        # a sound byte outside the mask is preserved
        # pick a byte in the patch body past the name
        body_index = lc.HEADER_SIZE + 20
        assert masked[body_index] == row[body_index]

    def test_performance_name_and_masked_sound(self):
        codec = lc.WavestationCodec()
        perf = make_performance("Bravo", parts=((0, 1),))
        refs = [bytes([lc.REF_UNUSED]) + b"\x00" * 33] * 8
        row = lc.encode_performance_row(perf, refs)
        assert codec.name(row, "performance") == "Bravo"
        masked = syxdb.masked_sound(row, "performance", codec)
        assert len(masked) == lc.PERFORMANCE_ROW_SIZE
        assert masked[lc.HEADER_SIZE : lc.HEADER_SIZE + 16] == b"\x00" * 16
        # pointer bytes of part 0 are masked
        p = lc.HEADER_SIZE + r.PART_BASE
        assert masked[p] == 0
        assert masked[p + 1] == 0
        # top two bits of partMode byte masked, lower bits preserved
        part_mode = row[p + 4]
        assert masked[p + 4] == part_mode & 0x3F

    def test_rename_keeps_sound_digest_patch(self):
        codec = lc.WavestationCodec()
        row_a = lc.encode_patch_row(make_patch("NameA"))
        row_b = lc.encode_patch_row(make_patch("NameB"))
        assert row_a != row_b
        assert syxdb.sound_digest(row_a, "patch", codec) == syxdb.sound_digest(
            row_b, "patch", codec
        )
        assert syxdb.full_digest(row_a) != syxdb.full_digest(row_b)

    def test_rename_keeps_sound_digest_performance(self):
        codec = lc.WavestationCodec()
        refs = [bytes([lc.REF_ROM, 4, 1]) + b"\x00" * 31] + [
            bytes([lc.REF_UNUSED]) + b"\x00" * 33
        ] * 7
        row_a = lc.encode_performance_row(
            make_performance("NameA", parts=((4, 1),)), refs
        )
        row_b = lc.encode_performance_row(
            make_performance("NameB", parts=((4, 1),)), refs
        )
        assert syxdb.sound_digest(row_a, "performance", codec) == syxdb.sound_digest(
            row_b, "performance", codec
        )
        assert syxdb.full_digest(row_a) != syxdb.full_digest(row_b)

    def test_fx_change_keeps_sound_digest_but_changes_fx_bytes(self):
        codec = lc.WavestationCodec()
        refs = [bytes([lc.REF_UNUSED]) + b"\x00" * 33] * 8
        perf_a = bytearray(make_performance("Fxed"))
        perf_b = bytearray(make_performance("Fxed"))
        # FX block is bytes 16..37 inside the performance (21 bytes)
        perf_a[16] = 0x10
        perf_b[16] = 0x7F
        row_a = lc.encode_performance_row(bytes(perf_a), refs)
        row_b = lc.encode_performance_row(bytes(perf_b), refs)
        assert syxdb.sound_digest(row_a, "performance", codec) == syxdb.sound_digest(
            row_b, "performance", codec
        )
        assert codec.fx_bytes(row_a, "performance") != codec.fx_bytes(
            row_b, "performance"
        )
        assert codec.fx_bytes(row_a, "performance") == bytes(perf_a[16:37])

    def test_different_referenced_digest_changes_sound_digest(self):
        codec = lc.WavestationCodec()
        perf = make_performance("Same", parts=((0, 1),))
        refs_a = [bytes([lc.REF_DIGEST]) + digest32("one") + b"\x00"] + [
            bytes([lc.REF_UNUSED]) + b"\x00" * 33
        ] * 7
        refs_b = [bytes([lc.REF_DIGEST]) + digest32("two") + b"\x00"] + [
            bytes([lc.REF_UNUSED]) + b"\x00" * 33
        ] * 7
        row_a = lc.encode_performance_row(perf, refs_a)
        row_b = lc.encode_performance_row(perf, refs_b)
        assert syxdb.sound_digest(row_a, "performance", codec) != syxdb.sound_digest(
            row_b, "performance", codec
        )

    def test_changed_part_pointer_with_same_refs_does_not_change_digest(self):
        codec = lc.WavestationCodec()
        refs = [bytes([lc.REF_DIGEST]) + digest32("same") + b"\x00"] + [
            bytes([lc.REF_UNUSED]) + b"\x00" * 33
        ] * 7
        perf_a = bytearray(make_performance("PtrA", parts=((0, 1),)))
        perf_b = bytearray(make_performance("PtrA", parts=((2, 17),)))
        # Canonical rows would zero pointers, but this test exercises the mask:
        # mutate pointer bytes directly while keeping same refs.
        row_a = bytearray(lc.encode_performance_row(bytes(perf_a), refs))
        row_b = bytearray(lc.encode_performance_row(bytes(perf_b), refs))
        # force different pointer bytes in the embedded performance
        p = lc.HEADER_SIZE + r.PART_BASE
        row_a[p] = 0x00
        row_a[p + 1] = 0x01
        row_b[p] = 0x02
        row_b[p + 1] = 0x22
        assert syxdb.sound_digest(
            bytes(row_a), "performance", codec
        ) == syxdb.sound_digest(bytes(row_b), "performance", codec)

    def test_tier_fx_only_for_performance(self):
        codec = lc.WavestationCodec()
        refs = [bytes([lc.REF_UNUSED]) + b"\x00" * 33] * 8
        perf_a = bytearray(make_performance("Tier"))
        perf_b = bytearray(make_performance("Tier"))
        perf_b[16] = (perf_b[16] ^ 0x3F) & 0xFF  # change FX
        row_a = lc.encode_performance_row(bytes(perf_a), refs)
        row_b = lc.encode_performance_row(bytes(perf_b), refs)
        assert syxdb.tier(row_a, row_b, codec, kind="performance") == "fx-only"

    def test_patch_fx_bytes_none(self):
        codec = lc.WavestationCodec()
        row = lc.encode_patch_row(make_patch("NoFx"))
        assert codec.fx_bytes(row, "patch") is None
