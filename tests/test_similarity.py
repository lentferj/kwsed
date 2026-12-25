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

"""Similarity ranking tests. Every name and fixture here is invented."""

from types import SimpleNamespace

import pytest

from kws import libcodec
from kws import messages as m
from kws import records as r
from kws.similarity import (
    DEFAULT_MIN_SCORE,
    Difference,
    SimilarityReport,
    SimilarPair,
    compare_patches,
    compare_performances,
    find_similar,
)
from tests.test_bankbuild import make_patch, make_performance, make_waveseq


def canon_patch(
    name="AlphaTone",
    waves=((0, 40), (0, 40), (0, 40), (0, 40)),
    *,
    flags=0,
    source_scope="bank:ram1",
    sources=None,
):
    patch = make_patch(name, waves=waves)
    return libcodec.canonicalize_patch(
        patch,
        source_scope=source_scope,
        sources=sources or {},
        flags=flags,
    )


def canon_perf(name="MixOne", parts=((0, 0),), *, resolve=None, flags=0):
    perf = make_performance(name, parts=parts)
    if resolve is None:

        def resolve(bank, patch):
            return None

    return libcodec.canonicalize_performance(perf, resolve_patch=resolve, flags=flags)


def row(id, kind, record, sound_digest=""):
    return SimpleNamespace(id=id, kind=kind, record=record, sound_digest=sound_digest)


class TestComparePatches:
    def test_identical_rows_distance_zero(self):
        a = canon_patch("SameName")
        b = canon_patch("SameName")
        score, diffs = compare_patches(a, b)
        typed_diffs: tuple[Difference, ...] = tuple(diffs)
        assert score == 100.0
        assert typed_diffs == ()
        assert sum(d.weight for d in diffs) == 0.0

    def test_name_change_ignored(self):
        a = canon_patch("NameAlpha")
        b = canon_patch("NameBeta")
        score, diffs = compare_patches(a, b)
        assert score == 100.0
        assert diffs == ()

    def test_one_settings_byte_differs(self):
        a = bytearray(canon_patch("ToneA"))
        b = bytearray(canon_patch("ToneA"))
        # settings region: patch offset 16 => row offset 20
        off = libcodec.HEADER_SIZE + 16
        a[off] = 10
        b[off] = 20
        score, diffs = compare_patches(bytes(a), bytes(b))
        assert 0.0 < score < 100.0
        assert len(diffs) == 1
        d = diffs[0]
        assert d.page == "settings"
        assert d.name == "settings byte 1"
        assert d.a == "10"
        assert d.b == "20"
        assert d.weight == pytest.approx(1.0 * (0.35 + 0.65 * 10 / 255))

    def test_osc_byte_differs(self):
        a = bytearray(canon_patch("ToneA"))
        b = bytearray(canon_patch("ToneA"))
        # osc1 starts at patch offset 90 => row offset 94
        off = libcodec.HEADER_SIZE + r.OSC_BASE + 5
        a[off] = 0
        b[off] = 255
        _score, diffs = compare_patches(bytes(a), bytes(b))
        assert len(diffs) == 1
        d = diffs[0]
        assert d.page == "osc"
        assert d.name == "osc1 byte 6"
        assert d.weight == pytest.approx(2.0 * 1.0)

    def test_private_waveseq_ignored_in_distance(self):
        # Same patch content, different private seq bank content should not affect
        # compare_patches (it compares patch regions only). Identity bucketing
        # handles seq content; compare ignores waveseq region.
        patch = make_patch("ToneA", waves=((0, 40), (0, 40), (0, 40), (0, 40)))
        a = libcodec.encode_patch_row(patch, b"\x01" * r.WAVESEQ_BANK_SIZE)
        b = libcodec.encode_patch_row(patch, b"\x02" * r.WAVESEQ_BANK_SIZE)
        score, diffs = compare_patches(a, b)
        assert score == 100.0
        assert diffs == ()

    def test_validates_length(self):
        with pytest.raises(ValueError):
            compare_patches(b"short", b"short")


class TestPatchIdentityAndFindSimilar:
    def _patch_row_pcm(self, name, wave=40, settings_byte=0):
        rec = bytearray(make_patch(name, waves=((0, wave), (0, 40), (0, 40), (0, 40))))
        rec[16] = settings_byte  # settings region
        return libcodec.canonicalize_patch(
            bytes(rec), source_scope="bank:ram1", sources={}
        )

    def test_near_identical_patches_reported(self):
        a = row(1, "patch", self._patch_row_pcm("ToneA", settings_byte=10), "da")
        b = row(2, "patch", self._patch_row_pcm("ToneB", settings_byte=11), "db")
        report = find_similar([a, b], min_score=0.0)
        assert report.scanned == 2
        assert report.unverified == 0
        assert len(report.pairs) == 1
        pair = report.pairs[0]
        assert pair.score >= 99.0
        assert pair.a.id == 1
        assert pair.b.id == 2
        assert "settings byte 1" in pair.reason
        assert "→" in pair.reason

    def test_exact_duplicate_sound_digest_excluded(self):
        a = row(1, "patch", self._patch_row_pcm("ToneA", settings_byte=10), "same")
        b = row(2, "patch", self._patch_row_pcm("ToneB", settings_byte=11), "same")
        report = find_similar([a, b], min_score=0.0)
        assert report.pairs == ()

    def test_different_pcm_wave_not_paired(self):
        a = row(1, "patch", self._patch_row_pcm("ToneA", wave=40), "da")
        b = row(2, "patch", self._patch_row_pcm("ToneB", wave=41), "db")
        report = find_similar([a, b], min_score=0.0)
        assert report.pairs == ()

    def test_same_pcm_wave_compared(self):
        a = row(
            1, "patch", self._patch_row_pcm("ToneA", wave=55, settings_byte=1), "da"
        )
        b = row(
            2, "patch", self._patch_row_pcm("ToneB", wave=55, settings_byte=2), "db"
        )
        report = find_similar([a, b], min_score=0.0)
        assert len(report.pairs) == 1

    def test_incomplete_patch_counted_unverified_and_not_paired(self):
        good = row(1, "patch", self._patch_row_pcm("ToneA", settings_byte=1), "da")
        bad = row(2, "patch", self._patch_row_pcm("ToneB", settings_byte=2), "db")
        # Make bad incomplete by setting flag.
        bad_rec = bytearray(bad.record)
        bad_rec[1] = bad_rec[1] | libcodec.FLAG_INCOMPLETE
        bad = row(2, "patch", bytes(bad_rec), "db")
        report = find_similar([good, bad], min_score=0.0)
        assert report.unverified == 1
        assert report.pairs == ()
        assert report.scanned == 1

    def test_different_sequence_content_not_same_bucket(self):
        # Two patches both referencing writable seq 0 in bank 0, but different
        # source waveseq content -> different identity key.
        from kws import deps

        seq_a, _ = make_waveseq({0: [40, 41]})
        seq_b, _ = make_waveseq({0: [50, 51]})
        src_a = {"bank:ram1": deps.Source(scope_id="bank:ram1", waveseq=seq_a)}
        src_b = {"bank:ram1": deps.Source(scope_id="bank:ram1", waveseq=seq_b)}
        patch = make_patch("SeqTone", waves=((0, 0), (0, 40), (0, 40), (0, 40)))
        ra = libcodec.canonicalize_patch(patch, source_scope="bank:ram1", sources=src_a)
        rb = libcodec.canonicalize_patch(patch, source_scope="bank:ram1", sources=src_b)
        report = find_similar(
            [row(1, "patch", ra, "da"), row(2, "patch", rb, "db")],
            min_score=0.0,
        )
        assert report.pairs == ()
        assert report.scanned == 2

    def test_same_sequence_content_same_bucket(self):
        from kws import deps

        seq_a, _ = make_waveseq({0: [40, 41]})
        seq_b, _ = make_waveseq({0: [40, 41]})
        src_a = {"bank:ram1": deps.Source(scope_id="bank:ram1", waveseq=seq_a)}
        src_b = {"bank:ram1": deps.Source(scope_id="bank:ram1", waveseq=seq_b)}
        p1 = bytearray(
            make_patch("SeqToneA", waves=((0, 0), (0, 40), (0, 40), (0, 40)))
        )
        p2 = bytearray(
            make_patch("SeqToneB", waves=((0, 0), (0, 40), (0, 40), (0, 40)))
        )
        p2[16] = p1[16] ^ 0x01
        ra = libcodec.canonicalize_patch(
            bytes(p1), source_scope="bank:ram1", sources=src_a
        )
        rb = libcodec.canonicalize_patch(
            bytes(p2), source_scope="bank:ram1", sources=src_b
        )
        report = find_similar(
            [row(1, "patch", ra, "da"), row(2, "patch", rb, "db")],
            min_score=0.0,
        )
        assert len(report.pairs) == 1


class TestComparePerformances:
    def _perf_row(self, name="MixOne", fx0=0, part3=0, *, digest=b"\x11" * 32):
        perf = bytearray(make_performance(name, parts=((0, 0), (0, 1))))
        # FX block is perf offsets 16..37 => row 20..41
        perf[16] = fx0
        # part 0 starts at PART_BASE = 37; part0 byte 3 is non-pointer
        perf[r.PART_BASE + 3] = part3

        def resolve(bank, patch):
            return digest

        return libcodec.canonicalize_performance(bytes(perf), resolve_patch=resolve)

    def test_identical(self):
        a = self._perf_row()
        b = self._perf_row()
        score, diffs = compare_performances(a, b)
        assert score == 100.0
        assert diffs == ()

    def test_name_ignored(self):
        a = self._perf_row(name="AlphaMix")
        b = self._perf_row(name="BetaMix")
        score, diffs = compare_performances(a, b)
        assert score == 100.0
        assert diffs == ()

    def test_fx_byte_differs(self):
        a = self._perf_row(fx0=0)
        b = self._perf_row(fx0=10)
        score, diffs = compare_performances(a, b)
        assert 0.0 < score < 100.0
        assert any(d.page == "fx" and d.name == "fx byte 1" for d in diffs)
        fx_diffs = [d for d in diffs if d.page == "fx"]
        assert len(fx_diffs) == 1
        assert fx_diffs[0].a == "0"
        assert fx_diffs[0].b == "10"

    def test_part_pointer_bytes_ignored(self):
        a = bytearray(self._perf_row())
        b = bytearray(self._perf_row())
        # Part 0 pointer bytes: byte 0 (bank low), byte 1 (patch), high bits of byte 4.
        base = libcodec.HEADER_SIZE + r.PART_BASE
        b[base + 0] = a[base + 0] ^ 0x03  # would be pointer byte 0
        b[base + 1] = (a[base + 1] + 5) & 0xFF  # pointer byte 1
        b[base + 4] = a[base + 4] ^ 0xC0  # only high bits differ
        score, diffs = compare_performances(bytes(a), bytes(b))
        assert score == 100.0
        assert diffs == ()

    def test_part_non_pointer_byte_differs(self):
        a = bytearray(self._perf_row(part3=1))
        b = bytearray(self._perf_row(part3=9))
        score, diffs = compare_performances(bytes(a), bytes(b))
        assert score < 100.0
        names = [d.name for d in diffs]
        assert "part 1 byte 4" in names

    def test_part_low_bits_of_byte4_compared(self):
        a = bytearray(self._perf_row())
        b = bytearray(self._perf_row())
        base = libcodec.HEADER_SIZE + r.PART_BASE
        a[base + 4] = (a[base + 4] & 0xC0) | 0x01
        b[base + 4] = (b[base + 4] & 0xC0) | 0x02
        score, diffs = compare_performances(bytes(a), bytes(b))
        assert score < 100.0
        assert any(d.name == "part 1 byte 5" for d in diffs)

    def test_different_referenced_digest_different_bucket(self):
        a = row(1, "performance", self._perf_row(digest=b"\xaa" * 32), "da")
        b = row(2, "performance", self._perf_row(digest=b"\xbb" * 32), "db")
        report = find_similar([a, b], min_score=0.0)
        assert report.pairs == ()

    def test_same_digest_refs_compared(self):
        digest = b"\x22" * 32
        a = row(1, "performance", self._perf_row(fx0=1, digest=digest), "da")
        b = row(2, "performance", self._perf_row(fx0=2, digest=digest), "db")
        report = find_similar([a, b], min_score=0.0)
        assert len(report.pairs) == 1
        assert report.pairs[0].differences[0].page == "fx"


class TestFindSimilarControls:
    def _pair_rows(self):
        # Three near-identical PCM patches: Alpha/Beta differ by 1 byte,
        # Gamma differs in many bytes so it is far from both.
        def mk(i, name, val, *, spread=0):
            rec = bytearray(
                make_patch(name, waves=((0, 40), (0, 40), (0, 40), (0, 40)))
            )
            rec[16] = val
            for j in range(spread):
                rec[20 + j] = (j + 1) & 0xFF
            return row(
                i,
                "patch",
                libcodec.canonicalize_patch(
                    bytes(rec), source_scope="bank:ram1", sources={}
                ),
                f"d{i}",
            )

        return [mk(1, "Alpha", 10), mk(2, "Beta", 11), mk(3, "Gamma", 200, spread=40)]

    def test_min_score_filters(self):
        rows = self._pair_rows()
        # Alpha-Beta should be very close; Gamma differs by many bytes.
        report = find_similar(rows, min_score=90.0)
        assert len(report.pairs) == 1
        assert {report.pairs[0].a.id, report.pairs[0].b.id} == {1, 2}
        report2 = find_similar(rows, min_score=100.0)
        # nothing identical
        assert report2.pairs == ()

    def test_limit_truncates(self):
        rows = self._pair_rows()
        report = find_similar(rows, min_score=0.0, limit=1)
        assert len(report.pairs) == 1
        assert report.truncated == 2  # 3 pairs total among 3 rows
        # best pair is the closest one
        assert {report.pairs[0].a.id, report.pairs[0].b.id} == {1, 2}

    def test_cancel_returns_cancelled(self):
        rows = self._pair_rows()
        report = find_similar(rows, min_score=0.0, cancel=lambda: True)
        assert report.cancelled is True

    def test_progress_called_monotonic(self):
        rows = self._pair_rows()
        calls = []
        report = find_similar(
            rows,
            min_score=0.0,
            progress=lambda done, total: calls.append((done, total)),
        )
        assert not report.cancelled
        assert calls
        dones = [c[0] for c in calls]
        totals = [c[1] for c in calls]
        assert dones == sorted(dones)
        assert len(set(totals)) == 1
        assert totals[0] == 3
        assert dones[-1] == 3

    def test_other_kinds_ignored(self):
        a = row(1, "patch", canon_patch("ToneA"), "da")
        b = row(2, "patch", canon_patch("ToneB"), "db")
        other = row(3, "waveseq", b"not-a-patch-row", "dx")
        report = find_similar([a, b, other], min_score=0.0)
        assert report.scanned == 2
        assert report.unverified == 0
        assert len(report.pairs) == 1

    def test_wrong_width_counted_unverified(self):
        good = row(1, "patch", canon_patch("ToneA"), "da")
        bad = row(2, "patch", b"too-short", "db")
        report = find_similar([good, bad], min_score=0.0)
        assert report.scanned == 1
        assert report.unverified == 1
        assert report.pairs == ()

    def test_deterministic_order(self):
        # Build rows so that ids affect tie/order.
        def mk(i, name, val):
            rec = bytearray(
                make_patch(name, waves=((0, 40), (0, 40), (0, 40), (0, 40)))
            )
            rec[16] = val
            return row(
                i,
                "patch",
                libcodec.canonicalize_patch(
                    bytes(rec), source_scope="bank:ram1", sources={}
                ),
                f"d{i}",
            )

        rows = [mk(30, "Zed", 10), mk(10, "Mid", 11), mk(20, "Aaa", 12)]
        r1 = find_similar(rows, min_score=0.0)
        r2 = find_similar(list(reversed(rows)), min_score=0.0)
        assert [(p.score, p.a.id, p.b.id) for p in r1.pairs] == [
            (p.score, p.a.id, p.b.id) for p in r2.pairs
        ]
        # ordered by -score then a.id then b.id
        keys = [(-p.score, p.a.id, p.b.id) for p in r1.pairs]
        assert keys == sorted(keys)

    def test_reason_no_differences(self):
        # Construct a SimilarPair manually for reason fallback.
        p = SimilarPair(
            a=row(1, "patch", b""),
            b=row(2, "patch", b""),
            score=100.0,
            distance=0.0,
            differences=(),
        )
        assert p.reason == "no parameter differs"

    def test_reason_truncates(self):
        diffs = tuple(
            Difference(
                page="settings",
                name=f"settings byte {i}",
                a="0",
                b="1",
                weight=float(i),
            )
            for i in range(1, 5)
        )
        p = SimilarPair(
            a=row(1, "patch", b""),
            b=row(2, "patch", b""),
            score=50.0,
            distance=50.0,
            differences=diffs,
        )
        assert p.reason.startswith(
            "settings byte 4: 0 → 1; settings byte 3: 0 → 1; +2 more"
        )

    def test_difference_text(self):
        d = Difference(page="fx", name="fx byte 1", a="1", b="2", weight=1.0)
        assert d.text() == "fx byte 1: 1 → 2"


def test_limit_above_engine_default_is_honoured():
    rows = []
    for i in range(40):
        p = bytearray(make_patch("Made"))
        p[16] = i
        rec = libcodec.canonicalize_patch(bytes(p), source_scope="RAM1", sources={})
        rows.append(row(i + 1, "patch", rec, f"d{i}"))
    report = find_similar(rows, min_score=0.0, limit=2000)
    assert len(report.pairs) == 40 * 39 // 2
    assert report.truncated == 0
