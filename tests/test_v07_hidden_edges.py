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

"""Edges of the shared hidden index behind the kwsed wrapper."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from kws import libcodec as lc
from kws import syxdb
from tests.test_syxdb import make_performance, patch_row

ROOT = Path(__file__).resolve().parents[1]


def test_the_exact_codec_keeps_fx_and_the_library_codec_masks_it() -> None:
    base = bytearray(make_performance("Codec FX"))
    variant = bytearray(base)
    variant[16 + 3] ^= 0x11
    row_a = lc.canonicalize_performance(bytes(base), resolve_patch=lambda b, p: None)
    row_b = lc.canonicalize_performance(bytes(variant), resolve_patch=lambda b, p: None)
    exact = lc.WavestationCodec(fx_tier=False)
    assert lc.CODEC.fx_tier is True
    assert syxdb.sound_digest(row_a, "performance") == syxdb.sound_digest(
        row_b, "performance"
    )
    assert exact.sound_mask("performance") != lc.CODEC.sound_mask("performance")
    assert exact.sound_mask("patch") == lc.CODEC.sound_mask("patch")
    assert exact.digest_scheme == "canonical-1"


def test_incomplete_rows_never_index_or_match(tmp_path: Path) -> None:
    complete = patch_row("Whole")
    incomplete = bytearray(complete)
    incomplete[1] |= lc.FLAG_INCOMPLETE
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        bad = library.insert_record(bytes(incomplete), kind="patch")
        library.hide(bad)
        index = library.hidden_sounds(kind="patch")
    assert len(index) == 0
    assert index.find(bytes(incomplete), "patch") == []
    assert index.find(complete, "patch") == []


def test_a_wrong_sized_query_is_still_refused(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        index = library.hidden_sounds()
    with pytest.raises(ValueError):
        index.find(b"\x00" * 10, "patch")


def test_hiding_a_missing_row_is_a_key_error(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        with pytest.raises(KeyError):
            library.hide(999)
        with pytest.raises(KeyError):
            library.restore(999)


def test_kind_filters_the_hidden_listing(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch = library.insert_record(patch_row("P"), kind="patch")
        perf_row = lc.canonicalize_performance(
            make_performance("Q"), resolve_patch=lambda b, p: None
        )
        perf = library.insert_record(perf_row, kind="performance")
        library.hide(perf)
        library.hide(patch)
        assert [r.id for r in library.list_hidden()] == [patch, perf]
        assert [r.id for r in library.list_hidden(kind="performance")] == [perf]
        rows = library.list_records(hidden_only=True, inactive=True)
        assert [r.id for r in rows] == [patch, perf]


def test_no_copy_of_the_index_logic_remains() -> None:
    source = inspect.getsource(syxdb)
    assert "_by_sound" not in source
    assert "fx_bytes(" not in source
    assert "HiddenSounds" in syxdb.__all__


def test_the_readme_lists_the_hide_lines() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    for line in (
        "`record N hidden`",
        "`record N was already hidden`",
        "`record N restored`",
        "`record N was not hidden`",
    ):
        assert line in flat
