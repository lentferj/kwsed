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

"""Container reader for SoundQuest ``.sqs`` files.

The IFF container is parsed by ``vinsynlib.sysex`` (shared family reader);
this module keeps only kwsed's own Korg SysEx filter and the public API /
error behaviour that the rest of kwsed relies on.

Only frames that start with the Korg Wavestation header (``F0 42 ... 28``)
and that :func:`kws.messages.parse` accepts are returned.  A body that
carried the Korg header but lost its leading ``F0`` is repaired before
splitting, the same structural repair the shared reader applies to banked
bodies.
"""

from __future__ import annotations

from typing import List

from kws import messages as m
from vinsynlib import sysex

__all__ = ["SoundQuestError", "UnsupportedBody", "read_sqs"]

from kws.exceptions import SoundQuestError, UnsupportedBody

# Korg exclusive, channel 0, Wavestation model id -- the only prefix that
# can produce a message messages.parse() understands.
_KORG_HEADER = b"\x42\x30\x28"

_NO_KORG = (
    "no Wavestation SysEx in .sqs file; MidiQuest-native bodies are not decoded yet"
)


def _repair_missing_f0(payload: bytes) -> bytes:
    # The shared reader repairs this for banked BODY streams; apply it
    # defensively here too so a listed-dialect payload or a raw stream that
    # starts at the Korg header is still split into frames.
    if payload.startswith(_KORG_HEADER):
        return b"\xf0" + payload
    return payload


def _packets_from_payload(payload: bytes, collected: List[m.Packet]) -> None:
    if not payload:
        return
    work = _repair_missing_f0(payload)
    for frame in sysex.split_frames(work).frames:
        if frame.error:
            # A structurally broken frame cannot be a valid Korg message.
            continue
        data = frame.data
        if not data.startswith(b"\xf0\x42"):
            continue
        packet = m.parse(data)
        if packet is not None:
            collected.append(packet)


def read_sqs(path: str) -> List[m.Packet]:
    try:
        sqs = sysex.read_sqs(path)
    except sysex.SqsUnsupported as exc:
        raise UnsupportedBody(_NO_KORG) from exc
    except OSError as exc:
        # Preserve the old "cannot read" shape for callers that surfaced it.
        raise ValueError(f"cannot read .sqs file: {exc}") from exc

    collected: List[m.Packet] = []
    # The stream is the authoritative file-order view for both dialects.
    # Banks overlap it, and listed prefixes belong only to the stream.
    # Equal frames in that view are distinct occurrences, not duplicates.
    _packets_from_payload(sqs.stream, collected)

    if not collected:
        raise UnsupportedBody(_NO_KORG)
    return collected
