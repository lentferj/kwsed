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

"""Tests for the shared .sqs reader adoption (kws/soundquest.py via vinsynlib)."""

from __future__ import annotations

import struct

import pytest

from kws import assembler, banks, soundquest
from kws import messages as m
from kws import records as r
from tests.test_bankbuild import make_patch, make_performance


def _bulk_perf_frame(name: str, bank: int = 0) -> bytes:
    """A parseable ALL_PERFORMANCE_DUMP frame whose first slot carries *name*."""
    perf = make_performance(name, ((0, 0),))
    perfs = perf + bytes(r.PERFORMANCE_SIZE) * (50 - 1)
    return m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, bank, perfs)


def _bulk_patch_frame(name: str, bank: int = 0) -> bytes:
    """A parseable ALL_PATCH_DUMP frame whose first slot carries *name*."""
    patch = make_patch(name)
    patches = patch + bytes(r.PATCH_SIZE) * (35 - 1)
    return m.frame_bulk(m.Function.ALL_PATCH_DUMP, bank, patches)


def _banked_sqs(*bodies: bytes, even_pad: bool = True) -> bytes:
    """A minimal banked LIST/FORM/BANK container with one BODY per FORM."""
    forms = []
    for body in bodies:
        body_chunk = b"BODY" + struct.pack(">I", len(body)) + body
        if even_pad and len(body) & 1:
            body_chunk += b"\x00"
        form = b"FORM" + struct.pack(">I", 4 + len(body_chunk)) + b"BANK" + body_chunk
        forms.append(form)
    payload = b"SQS " + b"".join(forms)
    return b"LIST" + struct.pack(">I", len(payload)) + payload


def _listed_sqs(*frame_groups: bytes, prefix: bytes = b"") -> bytes:
    """A listed-dialect container: LIST of plain FORM chunks (no BANK type).

    vinsynlib treats structural FORM signatures whose type is not BANK as the
    listed dialect and scans for F0..F7 frames rather than trusting chunk sizes.
    """
    forms = []
    for content in frame_groups:
        # Plain FORM with a non-BANK type word; content holds the SysEx frames.
        form = b"FORM" + struct.pack(">I", 4 + len(content)) + b"SQS " + content
        forms.append(form)
    payload = b"    " + prefix + b"".join(forms)  # blank LIST type word => listed
    return b"LIST" + struct.pack(">I", len(payload)) + payload


def test_listed_dialect_container_is_read(tmp_path):
    perf = _bulk_perf_frame("Glass Meridian")
    patch = _bulk_patch_frame("Amber Drift")
    path = tmp_path / "listed.sqs"
    path.write_bytes(_listed_sqs(perf, patch))

    packets = soundquest.read_sqs(str(path))

    assert [p.function for p in packets] == [
        m.Function.ALL_PERFORMANCE_DUMP,
        m.Function.ALL_PATCH_DUMP,
    ]
    assert m.decode_name(packets[0].data()[: r.PERFORMANCE_SIZE]) == "Glass Meridian"
    assert m.decode_name(packets[1].data()[: r.PATCH_SIZE]) == "Amber Drift"


def test_listed_prefix_frame_is_preserved_without_bank_duplicate(tmp_path):
    prefix = _bulk_perf_frame("Indigo Lantern")
    banked = prefix + _bulk_patch_frame("Cobalt Orchard")
    path = tmp_path / "listed-prefix.sqs"
    path.write_bytes(_listed_sqs(banked, prefix=prefix))

    packets = soundquest.read_sqs(str(path))

    assert len(packets) == 3
    assert [p.function for p in packets] == [
        m.Function.ALL_PERFORMANCE_DUMP,
        m.Function.ALL_PERFORMANCE_DUMP,
        m.Function.ALL_PATCH_DUMP,
    ]
    assert m.decode_name(packets[0].data()[: r.PERFORMANCE_SIZE]) == "Indigo Lantern"
    assert packets[0] == packets[1]
    assert m.decode_name(packets[2].data()[: r.PATCH_SIZE]) == "Cobalt Orchard"


@pytest.mark.parametrize("container", [_banked_sqs, _listed_sqs])
def test_identical_frames_remain_in_order_without_bank_view_duplicates(
    tmp_path, container
):
    repeated = _bulk_patch_frame("Cobalt Orchard")
    other = _bulk_perf_frame("Indigo Lantern")
    path = tmp_path / "repeated.sqs"
    path.write_bytes(container(repeated + repeated, other + repeated))

    packets = soundquest.read_sqs(str(path))

    assert packets == [
        m.parse(repeated),
        m.parse(repeated),
        m.parse(other),
        m.parse(repeated),
    ]


def test_identical_card_patch_dumps_assemble_into_both_banks(tmp_path):
    card = banks.bank("CARD").sysex
    patch = _bulk_patch_frame("Cobalt Orchard", card)
    first = _bulk_perf_frame("Indigo Lantern", card)
    second = _bulk_perf_frame("Silver Ridge", card)
    path = tmp_path / "cards.sqs"
    path.write_bytes(_banked_sqs(first + patch, second + patch))

    packets = soundquest.read_sqs(str(path))
    result = assembler.assemble(packets, str(path), "sqs")

    assert len(packets) == 4
    assert len(result) == 2
    assert [m.decode_name(bank.source.performances[0]) for bank in result] == [
        "Indigo Lantern",
        "Silver Ridge",
    ]
    assert [m.decode_name(bank.source.patches[0]) for bank in result] == [
        "Cobalt Orchard",
        "Cobalt Orchard",
    ]


def test_banked_two_forms_preserve_file_order(tmp_path):
    first = _bulk_perf_frame("Silver Ridge")
    second = _bulk_patch_frame("Copper Plain")
    path = tmp_path / "two.sqs"
    path.write_bytes(_banked_sqs(first, second))

    packets = soundquest.read_sqs(str(path))

    assert len(packets) == 2
    assert packets[0].function == m.Function.ALL_PERFORMANCE_DUMP
    assert packets[1].function == m.Function.ALL_PATCH_DUMP
    assert m.decode_name(packets[0].data()[: r.PERFORMANCE_SIZE]) == "Silver Ridge"
    assert m.decode_name(packets[1].data()[: r.PATCH_SIZE]) == "Copper Plain"


def test_body_without_leading_f0_reassembles(tmp_path):
    frame = _bulk_perf_frame("Glass Meridian")
    path = tmp_path / "nof0.sqs"
    # Drop the leading F0; the reader must repair it (banked-body repair).
    path.write_bytes(_banked_sqs(frame[1:]))

    packets = soundquest.read_sqs(str(path))

    assert len(packets) == 1
    assert packets[0].function == m.Function.ALL_PERFORMANCE_DUMP
    assert m.decode_name(packets[0].data()[: r.PERFORMANCE_SIZE]) == "Glass Meridian"


def test_native_body_only_raises_unsupported_body(tmp_path):
    path = tmp_path / "native.sqs"
    path.write_bytes(_banked_sqs(bytes(64)))

    with pytest.raises(soundquest.UnsupportedBody, match="MidiQuest-native"):
        soundquest.read_sqs(str(path))


def test_non_korg_frames_are_filtered_out(tmp_path):
    korg = _bulk_perf_frame("Glass Meridian")
    # A non-Korg SysEx frame (universal non-realtime identity request shape)
    # that must be ignored, leaving only the Korg message.
    non_korg = bytes([0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7])
    path = tmp_path / "mixed.sqs"
    path.write_bytes(_banked_sqs(non_korg + korg))

    packets = soundquest.read_sqs(str(path))

    assert len(packets) == 1
    assert packets[0].function == m.Function.ALL_PERFORMANCE_DUMP
    assert m.decode_name(packets[0].data()[: r.PERFORMANCE_SIZE]) == "Glass Meridian"
