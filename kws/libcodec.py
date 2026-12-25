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

"""Canonical, self-contained library rows for Wavestation records.

A patch row is a fixed-width, relocation-invariant record: it carries the
patch bytes plus the private wave-sequence closure the patch needs, so the
row can be stored and later rebuilt into any writable bank without depending
on where the bytes came from.

The row format is deliberately small and dumb:

``[4-byte header][PATCH_SIZE patch][WAVESEQ_BANK_SIZE private waveseq]``

Header bytes: version, flags, 0, 0.  ``bank 0`` inside a canonical row's
patch is a sentinel meaning "the private bank in this row", not RAM 1.

A performance row is likewise fixed-width and relocation-invariant:

``[4-byte header][PERFORMANCE_SIZE performance][8 x 34-byte part refs]``

Each ref records how a used part resolves: a 32-byte patch sound digest for a
writable-bank patch, a symbolic ROM (bank, patch) pair, or an unused/missing
marker.  Writable-part pointers inside the stored performance are zeroed so
the row does not depend on where the patch lived.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from kws import deps
from kws import messages as msg
from kws import records as rec
from vinsynlib import syxdb
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec

__all__ = [
    "PATCH_ROW_VERSION",
    "HEADER_SIZE",
    "PATCH_ROW_SIZE",
    "FLAG_INCOMPLETE",
    "FLAG_NEEDS_PCM",
    "CANONICAL_SEQ_BANK",
    "encode_patch_row",
    "decode_patch_row",
    "canonicalize_patch",
    "decanonicalize_patch",
    "patch_row_is_incomplete",
    "PERFORMANCE_ROW_VERSION",
    "REF_UNUSED",
    "REF_DIGEST",
    "REF_ROM",
    "REF_MISSING",
    "PERF_REF_SIZE",
    "PERFORMANCE_ROW_SIZE",
    "encode_performance_row",
    "decode_performance_row",
    "canonicalize_performance",
    "decanonicalize_performance",
    "WavestationCodec",
    "CODEC",
    "LibraryRow",
    "build_library_rows",
]

PATCH_ROW_VERSION = 1
HEADER_SIZE = 4
FLAG_INCOMPLETE = 0x01
FLAG_NEEDS_PCM = 0x02
CANONICAL_SEQ_BANK = 0

PATCH_ROW_SIZE = HEADER_SIZE + rec.PATCH_SIZE + rec.WAVESEQ_BANK_SIZE
if PATCH_ROW_SIZE != 9214:
    raise RuntimeError("unexpected patch row size")

_EMPTY_WAVESEQ = bytes(rec.WAVESEQ_BANK_SIZE)

# Writable display bank numbers are RAM 1-3 and Card (0, 1, 2, 11).
# The task text names these four; this set matches kws.banks.
_WRITABLE_BANKS = (0, 1, 2, 11)


def _validate_patch(patch: bytes) -> None:
    if len(patch) != rec.PATCH_SIZE:
        raise ValueError(f"a patch is {rec.PATCH_SIZE} bytes; got {len(patch)}")


def _validate_waveseq(bank: bytes) -> None:
    if len(bank) != rec.WAVESEQ_BANK_SIZE:
        raise ValueError(
            f"a wave sequence bank is {rec.WAVESEQ_BANK_SIZE} bytes; got {len(bank)}"
        )


def encode_patch_row(
    patch: bytes, private_waveseq: bytes | None = None, *, flags: int = 0
) -> bytes:
    """Pack a patch and its private wave-sequence bank into a row."""
    _validate_patch(patch)
    waveseq = _EMPTY_WAVESEQ if private_waveseq is None else private_waveseq
    _validate_waveseq(waveseq)
    if not 0 <= flags <= 0xFF:
        raise ValueError(f"flags must fit in one byte; got {flags}")
    header = bytes((PATCH_ROW_VERSION, flags & 0xFF, 0, 0))
    return header + bytes(patch) + bytes(waveseq)


def decode_patch_row(row: bytes) -> Tuple[bytes, bytes, int]:
    """Unpack a patch row into ``(patch, private_waveseq, flags)``."""
    if len(row) != PATCH_ROW_SIZE:
        raise ValueError(f"a patch row is {PATCH_ROW_SIZE} bytes; got {len(row)}")
    version = row[0]
    if version != PATCH_ROW_VERSION:
        raise ValueError(
            f"unsupported patch row version {version}; expected {PATCH_ROW_VERSION}"
        )
    flags = row[1]
    patch = bytes(row[HEADER_SIZE : HEADER_SIZE + rec.PATCH_SIZE])
    waveseq = bytes(row[HEADER_SIZE + rec.PATCH_SIZE :])
    return patch, waveseq, flags


def patch_row_is_incomplete(row: bytes) -> bool:
    """Whether a row could not carry a complete writable-sequence closure."""
    if len(row) != PATCH_ROW_SIZE:
        raise ValueError(f"a patch row is {PATCH_ROW_SIZE} bytes; got {len(row)}")
    return bool(row[1] & FLAG_INCOMPLETE)


def _is_writable_bank(bank: int) -> bool:
    return bank in _WRITABLE_BANKS


def _resolved_bank_number(
    scope_id: str, sources: Mapping[str, deps.Source]
) -> Optional[int]:
    """Resolve ordinary scopes plus the compact synthetic ``bank:ramN`` form."""
    number = deps.resolve_bank_number(scope_id, dict(sources))
    if number is not None:
        return number
    if scope_id.lower().startswith("bank:"):
        return deps.resolve_bank_number(scope_id[5:].upper(), dict(sources))
    return None


def _writable_sequence_seeds(patch: bytes, source_scope: str) -> List[deps.SequenceKey]:
    seeds: List[deps.SequenceKey] = []
    seen: set[deps.SequenceKey] = set()
    for wave in rec.patch_waves(patch):
        if not wave.is_sequence:
            continue
        if not _is_writable_bank(wave.bank):
            continue
        key = (source_scope, wave.bank, wave.wave)
        if key in seen:
            continue
        seen.add(key)
        seeds.append(key)
    return seeds


def _incomplete_row(patch: bytes, flags: int) -> bytes:
    return encode_patch_row(patch, _EMPTY_WAVESEQ, flags=flags | FLAG_INCOMPLETE)


def _remap_step_pointer(
    moved: Dict[Tuple[str, int, int], int], pool: Tuple[str, int], value: int
) -> Optional[int]:
    if value == 0:
        return 0
    mapped = moved.get(pool + (value,))
    if mapped is None:
        return None
    return mapped


def canonicalize_patch(  # noqa: C901
    patch: bytes,
    *,
    source_scope: str,
    sources: Mapping[str, deps.Source],
    flags: int = 0,
) -> bytes:
    """Build a canonical patch row.

    Writable-bank sequence references (banks 0,1,2,11) are resolved from
    ``sources``, their closures are copied into a private wave-sequence bank,
    and the oscillators are rewritten to point at ``CANONICAL_SEQ_BANK``.
    ROM-bank sequence references and PCM ROM waves stay symbolic.

    Missing/unresolved writable sequences, or a closure that does not fit the
    32-sequence / 501-step pool, yields a row with ``FLAG_INCOMPLETE`` set and
    an empty private bank; the patch bytes are kept unchanged.
    """
    _validate_patch(patch)
    patch_bytes = bytes(patch)
    seeds = _writable_sequence_seeds(patch_bytes, source_scope)
    if not seeds:
        return encode_patch_row(patch_bytes, _EMPTY_WAVESEQ, flags=flags)

    source_map: Dict[str, deps.Source] = dict(sources)
    # Keep the original scope in the dependency key, but add a canonical
    # lookup alias so sequence_holder can identify synthetic ``bank:ramN``
    # sources just as it identifies normal RAM1/RAM2 scopes.
    for candidate_id, candidate in tuple(source_map.items()):
        if candidate_id.lower().startswith("bank:"):
            normalized = candidate_id[5:].upper()
            if _resolved_bank_number(candidate_id, source_map) is not None:
                source_map.setdefault(normalized, candidate)
    for _src_id, wave_bank, _number in seeds:
        if not any(
            _resolved_bank_number(candidate_id, source_map) == wave_bank
            and candidate.waveseq is not None
            for candidate_id, candidate in source_map.items()
        ):
            return _incomplete_row(patch_bytes, flags)
    order, chains, unresolved = deps.quoted_closure(source_map, seeds)
    if unresolved:
        return _incomplete_row(patch_bytes, flags)
    if len(order) > rec.SEQUENCES_PER_BANK:
        return _incomplete_row(patch_bytes, flags)

    # Dry-run allocation to count unique steps and validate pointer remaps.
    moved: Dict[Tuple[str, int, int], int] = {}
    next_step = 1
    for key in order:
        chain = chains[key]
        pool = (key[0], key[1])
        for old in chain.steps:
            step_key = pool + (old,)
            if step_key in moved:
                continue
            if next_step >= rec.STEPS_PER_BANK:
                return _incomplete_row(patch_bytes, flags)
            moved[step_key] = next_step
            next_step += 1

    # Validate header pointers (start_link may point outside the walked chain).
    for key in order:
        src_id, wave_bank, seq = key
        holder = deps.sequence_holder(source_map, src_id, wave_bank)
        if holder is None or holder.waveseq is None:
            return _incomplete_row(patch_bytes, flags)
        try:
            header = rec.sequence_header(holder.waveseq, seq)
        except (ValueError, IndexError):
            return _incomplete_row(patch_bytes, flags)
        pool = (src_id, wave_bank)
        if _remap_step_pointer(moved, pool, int(header["link"])) is None:
            return _incomplete_row(patch_bytes, flags)
        if _remap_step_pointer(moved, pool, int(header["start_link"])) is None:
            return _incomplete_row(patch_bytes, flags)

    seq_map: Dict[deps.SequenceKey, int] = {key: i for i, key in enumerate(order)}
    new_waveseq = bytearray(rec.WAVESEQ_BANK_SIZE)

    # Copy steps and headers in canonical slot order.
    for slot, key in enumerate(order):
        src_id, wave_bank, seq = key
        holder = deps.sequence_holder(source_map, src_id, wave_bank)
        if holder is None or holder.waveseq is None:
            return _incomplete_row(patch_bytes, flags)
        src_bank = holder.waveseq
        pool = (src_id, wave_bank)
        chain = chains[key]

        # Copy step records (full 16 bytes) once per unique step.
        for old in chain.steps:
            step_key = pool + (old,)
            new_index = moved[step_key]
            at_new = rec.STEP_BASE + new_index * rec.STEP_SIZE
            # Only copy if this is the first time (slot for this step's first
            # encounter). The content is identical across encounters; copying
            # again is harmless but avoidable. We detect by checking if the
            # destination is still all-zero? Not reliable (zero is a valid
            # step). Instead just copy when we are at the position where it was
            # assigned. But easier: copy always; it's idempotent.
            at_old = rec.STEP_BASE + old * rec.STEP_SIZE
            new_waveseq[at_new : at_new + rec.STEP_SIZE] = src_bank[
                at_old : at_old + rec.STEP_SIZE
            ]

        # Remap links and quoted-sequence wave refs.
        for old in chain.steps:
            try:
                info = rec.step(src_bank, old)
            except (ValueError, IndexError):
                return _incomplete_row(patch_bytes, flags)
            new_index = moved[pool + (old,)]
            fwd = _remap_step_pointer(moved, pool, int(info["forward"]))
            back = _remap_step_pointer(moved, pool, int(info["back"]))
            loop = _remap_step_pointer(moved, pool, int(info["loop"]))
            if fwd is None or back is None or loop is None:
                return _incomplete_row(patch_bytes, flags)
            rec.set_step_links(
                new_waveseq, new_index, forward=fwd, back=back, loop=loop
            )

            wave_number = int(info["wave"])
            if wave_number < rec.ROM_WAVE_BASE:
                quoted = (src_id, wave_bank, wave_number)
                if quoted not in seq_map:
                    return _incomplete_row(patch_bytes, flags)
                rec.set_step_wave(new_waveseq, new_index, seq_map[quoted])

        # Copy header and remap link/start_link.
        try:
            src_header = rec.sequence_header(src_bank, seq)
        except (ValueError, IndexError):
            return _incomplete_row(patch_bytes, flags)
        head_at = rec.SEQ_BASE + slot * rec.SEQ_SIZE
        old_head = rec.SEQ_BASE + seq * rec.SEQ_SIZE
        new_waveseq[head_at : head_at + rec.SEQ_SIZE] = src_bank[
            old_head : old_head + rec.SEQ_SIZE
        ]
        link = _remap_step_pointer(moved, pool, int(src_header["link"]))
        start_link = _remap_step_pointer(moved, pool, int(src_header["start_link"]))
        if link is None or start_link is None:
            return _incomplete_row(patch_bytes, flags)
        new_waveseq[head_at] = (link >> 8) & 0xFF
        new_waveseq[head_at + 1] = link & 0xFF
        new_waveseq[head_at + 2] = (start_link >> 8) & 0xFF
        new_waveseq[head_at + 3] = start_link & 0xFF

        # Copy name.
        name_at = rec.SEQNAME_BASE + slot * rec.SEQNAME_SIZE
        old_name = rec.SEQNAME_BASE + seq * rec.SEQNAME_SIZE
        new_waveseq[name_at : name_at + rec.SEQNAME_SIZE] = src_bank[
            old_name : old_name + rec.SEQNAME_SIZE
        ]

    # Rewrite patch oscillators that were relocated.
    new_patch = bytearray(patch_bytes)
    for wave in rec.patch_waves(patch_bytes):
        if not wave.is_sequence:
            continue
        if not _is_writable_bank(wave.bank):
            continue
        key = (source_scope, wave.bank, wave.wave)
        if key not in seq_map:
            # Should not happen (would have been unresolved), but be safe.
            return _incomplete_row(patch_bytes, flags)
        rec.set_patch_wave(
            new_patch, wave.index, bank=CANONICAL_SEQ_BANK, wave=seq_map[key]
        )

    return encode_patch_row(bytes(new_patch), bytes(new_waveseq), flags=flags)


def decanonicalize_patch(
    row: bytes, *, bank_number: int
) -> Tuple[bytes, Optional[bytes]]:
    """Expand a canonical patch row for installation into ``bank_number``.

    Returns ``(patch, private_waveseq)`` where ``private_waveseq`` is the
    wave-sequence bank to install, or ``None`` when the row carries no
    private sequences (incomplete or no writable-sequence refs).  For a
    ``None`` wave-sequence result the patch bytes are returned as stored.
    """
    patch, private_waveseq, flags = decode_patch_row(row)
    if flags & FLAG_INCOMPLETE:
        return patch, None
    if private_waveseq == _EMPTY_WAVESEQ:
        return patch, None

    new_patch = bytearray(patch)
    for wave in rec.patch_waves(patch):
        if not wave.is_sequence:
            continue
        if wave.bank != CANONICAL_SEQ_BANK:
            continue
        rec.set_patch_wave(new_patch, wave.index, bank=bank_number, wave=wave.wave)
    return bytes(new_patch), bytes(private_waveseq)


# ---------------------------------------------------------------------------
# Performance canonical row
# ---------------------------------------------------------------------------

PERFORMANCE_ROW_VERSION = 1
REF_UNUSED = 0
REF_DIGEST = 1
REF_ROM = 2
REF_MISSING = 3
PERF_REF_SIZE = 34  # 1 type byte + 33 payload bytes
PERFORMANCE_ROW_SIZE = (
    HEADER_SIZE + rec.PERFORMANCE_SIZE + rec.PARTS_PER_PERFORMANCE * PERF_REF_SIZE
)
if PERFORMANCE_ROW_SIZE != 457:
    raise RuntimeError("unexpected performance row size")

# Display bank positions: RAM 1-3 and Card are writable; ROM 4-11 are 3..10.
_WRITABLE_BANK_POSITIONS = frozenset(_WRITABLE_BANKS)
_ROM_BANK_POSITIONS = frozenset(range(3, 11))


def _validate_performance(performance: bytes) -> None:
    if len(performance) != rec.PERFORMANCE_SIZE:
        raise ValueError(
            f"a performance is {rec.PERFORMANCE_SIZE} bytes; got {len(performance)}"
        )


def _encode_perf_ref(
    ref_type: int,
    *,
    bank: int = 0,
    patch: int = 0,
    digest: bytes = b"",
    missing_identity: bytes = b"",
) -> bytes:
    """Encode one 34-byte performance part reference."""
    if ref_type not in (REF_UNUSED, REF_DIGEST, REF_ROM, REF_MISSING):
        raise ValueError(f"unknown performance ref type {ref_type!r}")
    payload = bytearray(PERF_REF_SIZE - 1)
    if ref_type == REF_DIGEST:
        digest = bytes(digest)
        if len(digest) != 32:
            raise ValueError(
                f"a REF_DIGEST payload carries 32 digest bytes; got {len(digest)}"
            )
        payload[0:32] = digest
        # payload[32] stays 0
    elif ref_type == REF_ROM:
        if not 0 <= bank <= 0xFF:
            raise ValueError(f"bank must fit in one byte; got {bank}")
        if not 0 <= patch <= 0xFF:
            raise ValueError(f"patch must fit in one byte; got {patch}")
        payload[0] = bank
        payload[1] = patch
        # rest stay 0
    elif ref_type == REF_MISSING:
        if not 0 <= bank <= 0xFF or not 0 <= patch <= 0xFF:
            raise ValueError("missing reference bank and patch must fit in one byte")
        payload[0] = bank
        payload[1] = patch
        identity = bytes(missing_identity)
        if len(identity) > len(payload) - 2:
            raise ValueError("missing reference identity is too long")
        payload[2 : 2 + len(identity)] = identity
    # REF_UNUSED has an all-zero payload.
    return bytes((ref_type,)) + bytes(payload)


def encode_performance_row(
    performance: bytes, refs: Sequence[bytes], *, flags: int = 0
) -> bytes:
    """Pack a performance and its 8 part refs into a canonical row."""
    _validate_performance(performance)
    if len(refs) != rec.PARTS_PER_PERFORMANCE:
        raise ValueError(
            f"a performance row needs {rec.PARTS_PER_PERFORMANCE} refs; got {len(refs)}"
        )
    if not 0 <= flags <= 0xFF:
        raise ValueError(f"flags must fit in one byte; got {flags}")
    out = bytearray(PERFORMANCE_ROW_SIZE)
    out[0] = PERFORMANCE_ROW_VERSION
    out[1] = flags & 0xFF
    # out[2], out[3] remain 0
    out[HEADER_SIZE : HEADER_SIZE + rec.PERFORMANCE_SIZE] = bytes(performance)
    at = HEADER_SIZE + rec.PERFORMANCE_SIZE
    for index, raw_ref in enumerate(refs):
        ref = bytes(raw_ref)
        if len(ref) != PERF_REF_SIZE:
            raise ValueError(
                f"performance ref {index} is {PERF_REF_SIZE} bytes; got {len(ref)}"
            )
        out[at : at + PERF_REF_SIZE] = ref
        at += PERF_REF_SIZE
    return bytes(out)


def decode_performance_row(row: bytes) -> Tuple[bytes, Tuple[bytes, ...], int]:
    """Unpack a performance row into ``(performance, refs, flags)``."""
    if len(row) != PERFORMANCE_ROW_SIZE:
        raise ValueError(
            f"a performance row is {PERFORMANCE_ROW_SIZE} bytes; got {len(row)}"
        )
    version = row[0]
    if version != PERFORMANCE_ROW_VERSION:
        raise ValueError(
            "unsupported performance row version "
            f"{version}; expected {PERFORMANCE_ROW_VERSION}"
        )
    flags = row[1]
    perf_start = HEADER_SIZE
    perf_end = perf_start + rec.PERFORMANCE_SIZE
    performance = bytes(row[perf_start:perf_end])
    refs: List[bytes] = []
    at = perf_end
    for _ in range(rec.PARTS_PER_PERFORMANCE):
        refs.append(bytes(row[at : at + PERF_REF_SIZE]))
        at += PERF_REF_SIZE
    return performance, tuple(refs), flags


def canonicalize_performance(
    performance: bytes,
    *,
    resolve_patch: Callable[[int, int], Optional[bytes]],
    flags: int = 0,
    missing_identity: Callable[[int, int], bytes] | None = None,
) -> bytes:
    """Build a canonical performance row.

    ``resolve_patch(bank, patch)`` returns a 32-byte patch sound digest for a
    writable-bank patch reference, or ``None`` when the patch cannot be
    resolved.  Writable-part pointers in the stored performance are zeroed so
    the row is invariant under relocation; ROM-bank references stay symbolic
    (both in the pointer and as a ``REF_ROM`` ref).  Unused parts become
    ``REF_UNUSED`` and their pointers are left as stored.

    A part whose patch could not be resolved becomes ``REF_MISSING`` and sets
    ``FLAG_INCOMPLETE``.
    """
    _validate_performance(performance)
    orig_parts = rec.performance_parts(performance)
    perf = bytearray(performance)
    refs: List[bytes] = []
    out_flags = flags & 0xFF
    for part in orig_parts:
        if not part.used:
            refs.append(_encode_perf_ref(REF_UNUSED))
            continue
        if part.bank in _ROM_BANK_POSITIONS:
            refs.append(_encode_perf_ref(REF_ROM, bank=part.bank, patch=part.patch))
            continue
        if part.bank in _WRITABLE_BANK_POSITIONS:
            digest = resolve_patch(part.bank, part.patch)
            if digest is None:
                out_flags |= FLAG_INCOMPLETE
                rec.set_performance_part(perf, part.index, bank=0, patch=0)
                identity = (
                    b""
                    if missing_identity is None
                    else bytes(missing_identity(part.bank, part.patch))
                )
                refs.append(
                    _encode_perf_ref(
                        REF_MISSING,
                        bank=part.bank,
                        patch=part.patch,
                        missing_identity=identity,
                    )
                )
                continue
            digest = bytes(digest)
            if len(digest) != 32:
                raise ValueError(
                    "resolve_patch must return a 32-byte digest; "
                    f"got {len(digest)} bytes"
                )
            rec.set_performance_part(perf, part.index, bank=0, patch=0)
            refs.append(_encode_perf_ref(REF_DIGEST, digest=digest))
            continue
        raise ValueError(f"part {part.index} references unknown bank {part.bank}")
    return encode_performance_row(bytes(perf), refs, flags=out_flags)


def decanonicalize_performance(
    row: bytes, *, lookup: Callable[[bytes], Tuple[int, int]]
) -> bytes:
    """Expand a canonical performance row into a plain 181-byte performance.

    ``lookup(digest)`` returns ``(bank_position, patch_number)`` for a
    ``REF_DIGEST`` part.  It must raise ``LookupError`` (with a clear message)
    when the digest cannot be resolved.

    ``REF_ROM`` parts are restored from their symbolic bank/patch. ``REF_UNUSED``
    parts are left untouched. A ``REF_MISSING`` part raises ``LookupError``:
    its zeroed pointer is a valid RAM1 patch, not an unset sentinel.
    """
    performance, refs, _flags = decode_performance_row(row)
    perf = bytearray(performance)
    for index, ref in enumerate(refs):
        rtype = ref[0]
        payload = ref[1:]
        if rtype == REF_UNUSED:
            continue
        if rtype == REF_ROM:
            bank = payload[0]
            patch = payload[1]
            rec.set_performance_part(perf, index, bank=bank, patch=patch)
            continue
        if rtype == REF_DIGEST:
            digest = bytes(payload[0:32])
            try:
                resolved = lookup(digest)
            except LookupError:
                raise
            except Exception as exc:
                raise LookupError(
                    f"performance part {index} digest could not be resolved"
                ) from exc
            if resolved is None:
                raise LookupError(
                    f"performance part {index} digest could not be resolved"
                )
            bank, patch = resolved
            if bank is None or patch is None:
                raise LookupError(
                    f"performance part {index} digest could not be resolved"
                )
            rec.set_performance_part(perf, index, bank=int(bank), patch=int(patch))
            continue
        if rtype == REF_MISSING:
            raise LookupError(f"performance part {index} has a missing patch reference")
        raise ValueError(f"unknown performance ref type {rtype!r} at part {index}")
    return bytes(perf)


class WavestationCodec(RecordCodec):
    """vinsynlib ``RecordCodec`` for canonical Wavestation library rows."""

    #: vinsynlib stamps the scheme into ``library_meta`` under the key and
    #: re-indexes a library stamped otherwise once on open; existing libraries
    #: already carry exactly this key and value.
    digest_scheme = "canonical-1"
    digest_scheme_key = "kwsed_digest_scheme"

    kinds = {
        "patch": KindSpec(
            name="patch",
            record_bytes=PATCH_ROW_SIZE,
            help="Wavestation patch row (patch + private wave-sequence closure).",
        ),
        "performance": KindSpec(
            name="performance",
            record_bytes=PERFORMANCE_ROW_SIZE,
            help="Wavestation performance row (performance + 8 patch refs).",
        ),
    }

    def __init__(self, *, fx_tier: bool = True) -> None:
        #: Whether a performance's FX block is left out of the sound digest
        #: (reported through ``fx_bytes``, the fx-only duplicate tier);
        #: ``False`` gives the exact codec the hidden-sound index uses.
        self.fx_tier = fx_tier

    def name(self, record: bytes, kind: str) -> str:
        spec = self.kinds.get(kind)
        if spec is None:
            raise ValueError(f"unknown kind {kind!r}")
        record = bytes(record)
        if len(record) != spec.record_bytes:
            raise ValueError(
                f"a {kind} row is {spec.record_bytes} bytes; got {len(record)}"
            )
        return msg.decode_name(record[HEADER_SIZE : HEADER_SIZE + 16])

    def sound_mask(self, kind: str) -> Mask:
        if kind == "patch":
            # Header (4 bytes) + name (16 bytes) = 20 bytes = 160 bits.
            return Mask((0, 20 * 8))
        if kind == "performance":
            # Header + name, FX block (when the fx tier is on), then each
            # part's bank/patch pointer bytes. FX is masked so a changed FX
            # block keeps sound_digest equal and differs only via fx_bytes()
            # (the fx-only duplicate tier).
            ranges: List[Tuple[int, int]] = [(0, 20 * 8)]
            if self.fx_tier:
                ranges.append(((HEADER_SIZE + 16) * 8, 21 * 8))
            for index in range(rec.PARTS_PER_PERFORMANCE):
                part_base = HEADER_SIZE + rec.PART_BASE + index * rec.PART_SIZE
                # Byte 0: bank low bits; byte 1: patch number.
                ranges.append((part_base * 8, 16))
                # Byte 4 bits 6-7: bank high bits inside partMode.
                ranges.append(((part_base + 4) * 8 + 6, 2))
            return Mask(*ranges)
        raise ValueError(f"unknown kind {kind!r}")

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        spec = self.kinds.get(kind)
        if spec is None:
            raise ValueError(f"unknown kind {kind!r}")
        record = bytes(record)
        if len(record) != spec.record_bytes:
            raise ValueError(
                f"a {kind} row is {spec.record_bytes} bytes; got {len(record)}"
            )
        if kind == "performance":
            start = HEADER_SIZE + 16
            return bytes(record[start : start + 21])
        return None


CODEC = WavestationCodec()


@dataclass(frozen=True)
class LibraryRow:
    """One canonical library row ready for the sysex-library store."""

    kind: str
    name: str
    record: bytes
    incomplete: bool = False


def _patch_row_digest(row: bytes) -> bytes:
    """Raw 32-byte sound digest of a canonical patch row."""
    return bytes.fromhex(syxdb.sound_digest(row, "patch", CODEC))


def build_library_rows(  # noqa: C901
    source: "deps.Source",
    *,
    sources: Mapping[str, "deps.Source"] | None = None,
) -> List[LibraryRow]:
    """Build canonical library rows for one decoded bank source.

    Returns patch rows first, then performance rows, each in ascending slot
    order.  Every patch/performance in the source yields one row (empty
    records are not skipped).  The function is pure: it does no I/O and no
    SQLite access.
    """
    scope = source.scope_id
    mapping: Dict[str, deps.Source] = dict(sources) if sources is not None else {}
    mapping[scope] = source

    rows: List[LibraryRow] = []

    # Patches first, in slot order.  Performance parts may refer to a patch
    # from another writable bank, so retain coherent metadata for all sources.
    metas_by_bank: Dict[int, List[Tuple[bytes, bool]]] = {}
    source_by_bank: Dict[int, deps.Source] = {}
    for candidate in mapping.values():
        candidate_bank = deps.resolve_bank_number(candidate.scope_id, mapping)
        if candidate_bank is not None:
            source_by_bank.setdefault(candidate_bank, candidate)
    source_bank = deps.resolve_bank_number(scope, mapping)
    if source_bank is not None:
        source_by_bank[source_bank] = source

    def metadata_for(candidate: deps.Source) -> List[Tuple[bytes, bool]]:
        candidate_bank = deps.resolve_bank_number(candidate.scope_id, mapping)
        if candidate_bank is not None and candidate_bank in metas_by_bank:
            return metas_by_bank[candidate_bank]
        result: List[Tuple[bytes, bool]] = []
        for candidate_patch in candidate.patches:
            candidate_row = canonicalize_patch(
                candidate_patch,
                source_scope=candidate.scope_id,
                sources=mapping,
            )
            _cp, _cws, candidate_flags = decode_patch_row(candidate_row)
            result.append(
                (
                    _patch_row_digest(candidate_row),
                    bool(candidate_flags & FLAG_INCOMPLETE),
                )
            )
        if candidate_bank is not None:
            metas_by_bank[candidate_bank] = result
        return result

    for patch in source.patches:
        row = canonicalize_patch(patch, source_scope=scope, sources=mapping)
        _p, _ws, flags = decode_patch_row(row)
        incomplete = bool(flags & FLAG_INCOMPLETE)
        rows.append(
            LibraryRow(
                kind="patch",
                name=CODEC.name(row, "patch"),
                record=row,
                incomplete=incomplete,
            )
        )

    # Performances next, in slot order.
    for perf in source.performances:

        def metadata_for_bank(bank: int, patch: int) -> Optional[Tuple[bytes, bool]]:
            candidate = source_by_bank.get(bank)
            if candidate is None:
                return None
            candidate_meta = metadata_for(candidate)
            if not 0 <= patch < len(candidate_meta):
                return None
            return candidate_meta[patch]

        def resolve_patch(
            bank: int,
            patch: int,
        ) -> Optional[bytes]:
            resolved = metadata_for_bank(bank, patch)
            return None if resolved is None else resolved[0]

        ref_incomplete = False
        for part in rec.performance_parts(perf):
            if not part.used or part.bank in _ROM_BANK_POSITIONS:
                continue
            resolved = metadata_for_bank(part.bank, part.patch)
            if resolved is None or resolved[1]:
                ref_incomplete = True
                break

        def missing_identity(bank: int, patch: int) -> bytes:
            candidate = source_by_bank.get(bank)
            scope_id = "" if candidate is None else candidate.scope_id
            return hashlib.sha256(scope_id.encode("utf-8")).digest()[:29]

        row = canonicalize_performance(
            perf,
            resolve_patch=resolve_patch,
            flags=FLAG_INCOMPLETE if ref_incomplete else 0,
            missing_identity=missing_identity,
        )
        _perf, _refs, flags = decode_performance_row(row)
        incomplete = bool(flags & FLAG_INCOMPLETE)
        rows.append(
            LibraryRow(
                kind="performance",
                name=CODEC.name(row, "performance"),
                record=row,
                incomplete=incomplete,
            )
        )

    return rows
