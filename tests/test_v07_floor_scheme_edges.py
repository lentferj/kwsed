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

"""Edges of the shared re-index behind the kwsed wrapper."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from kws import syxdb
from tests.test_syxdb import patch_row

ROOT = Path(__file__).resolve().parents[1]


def test_reindex_delegates_to_the_shared_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        monkeypatch.setattr(library._store, "reindex", lambda: 7)
        assert library.reindex() == 7


def test_reindex_keeps_a_human_name_and_counts_hidden_rows(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        kept = library.insert_record(patch_row("Device"), kind="patch", name="Mine")
        hidden = library.insert_record(patch_row("Other"), kind="patch")
        library.set_active(hidden, False)
        assert library.reindex() == 2
        row = library.get(kept)
    assert row is not None
    assert row.name == "Mine"


def test_the_wrapper_keeps_no_scheme_logic_of_its_own() -> None:
    source = inspect.getsource(syxdb)
    assert "_ensure_digest_scheme" not in source
    assert '"_db"' not in source
    assert not hasattr(syxdb, "_DIGEST_SCHEME")
    assert not hasattr(syxdb, "_DIGEST_SCHEME_KEY")


def test_the_resolution_notes_describe_the_codec_scheme() -> None:
    text = (ROOT / "docs" / "RESOLUTION_NOTES.md").read_text(encoding="utf-8")
    assert "WavestationCodec.digest_scheme" in text
    assert "digests only" in text
