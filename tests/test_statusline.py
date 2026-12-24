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

"""The status-line classifier: attention vs refusal, one palette."""

from __future__ import annotations

from kwsed.statusline import ATTENTION_WORDS, WARNING_WORDS, status_class


def test_explicit_flags() -> None:
    assert status_class("all good", refused=True) == "refused"
    assert status_class("all good", attention=True) == "attention"
    # refused takes precedence when both are set
    assert status_class("all good", refused=True, attention=True) == "refused"


def test_warning_word_anywhere_case_insensitive() -> None:
    assert status_class("Write refused by the gate") == "refused"
    assert status_class("TIMEOUT while waiting") == "refused"
    assert status_class("something went wrong: Error in reply") == "refused"


def test_attention_word_classified() -> None:
    assert status_class("Connecting to the interface ...") == "attention"
    assert status_class("READING bank from device") == "attention"
    assert status_class("please wait, working") == "attention"


def test_warning_beats_attention_when_both_present() -> None:
    # "reading" is attention, "refused" is warning -> warning wins
    assert status_class("import refused: reading ...") == "refused"
    assert status_class("reading refused") == "refused"
    assert status_class("loading failed halfway") == "refused"


def test_plain_and_empty() -> None:
    assert status_class("ready") == ""
    assert status_class("bank slot 12 selected") == ""
    assert status_class("") == ""


def test_non_string_input_does_not_crash() -> None:
    # coerced with str(); a plain object gives no matching words
    assert status_class(None) == ""  # type: ignore[arg-type]
    assert status_class(42) == ""  # type: ignore[arg-type]

    class _Loud:
        def __str__(self) -> str:
            return "FAILED loudly"

    assert status_class(_Loud()) == "refused"  # type: ignore[arg-type]


def test_tuples_are_non_empty_strings() -> None:
    assert isinstance(ATTENTION_WORDS, tuple)
    assert isinstance(WARNING_WORDS, tuple)
    assert ATTENTION_WORDS
    assert WARNING_WORDS
    assert all(isinstance(word, str) and word for word in ATTENTION_WORDS)
    assert all(isinstance(word, str) and word for word in WARNING_WORDS)


def test_representative_attention_words() -> None:
    samples = {
        "connecting": "connecting to port",
        "reading": "reading data now",
        "loading": "loading the file",
        "probing": "probing the unit",
        "staging": "staging a bank write",
        "waiting": "waiting for reply",
    }
    for word, sentence in samples.items():
        assert word in ATTENTION_WORDS
        assert status_class(sentence) == "attention"


def test_representative_warning_words() -> None:
    samples = {
        "refused": "action refused",
        "failed": "operation failed",
        "offline": "device offline",
        "no unit": "no unit answered",
        "write gate": "write gate locked",
        "timeout": "timeout on reply",
        "corrupt": "corrupt header",
        "truncated": "truncated dump",
    }
    for word, sentence in samples.items():
        assert word in WARNING_WORDS
        assert status_class(sentence) == "refused"
