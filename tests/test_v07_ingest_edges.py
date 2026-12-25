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

"""Edges of the rebuilt kwsed ingest: wiring, counts, hidden rows, the docs."""

from __future__ import annotations

import inspect
import os
from pathlib import Path
from typing import Any

import pytest

from kws.syxdb import SyxLibrary
from kwsed import libraryingest
from kwsed.libraryingest import import_path, parse_banks
from tests.test_libraryingest import _patch_only_syx
from vinsynlib import ingest, staging
from vinsynlib.syxdb import DuplicatePolicy

ROOT = Path(__file__).resolve().parents[1]


def test_the_commit_runs_through_the_shared_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []
    original = ingest.commit_units

    def spy(library: Any, units: Any, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return original(library, units, **kwargs)

    monkeypatch.setattr(ingest, "commit_units", spy)
    path = tmp_path / "one.syx"
    path.write_bytes(_patch_only_syx(patch_name="Spy Tone"))
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        import_path(str(path), library, policy=DuplicatePolicy.DISCARD_FULL)
    (kwargs,) = seen
    assert kwargs["on_store_error"] == "rollback-unit"
    assert kwargs["hidden"] == "auto"
    assert kwargs["policy"] is DuplicatePolicy.DISCARD_FULL


def test_the_names_are_the_shared_ones() -> None:
    assert libraryingest.IngestSummary is ingest.IngestSummary
    assert libraryingest.IngestIssue is ingest.IngestIssue
    assert set(libraryingest.__all__) == {
        "IngestIssue",
        "IngestSummary",
        "import_path",
        "parse_banks",
    }


def test_the_row_walk_is_gone() -> None:
    source = inspect.getsource(libraryingest)
    for name in ("apply_policy", "hidden_by_kind", "class IngestSummary", "Insert"):
        assert name not in source


def test_hidden_rows_are_skipped_unless_bypassed(tmp_path: Path) -> None:
    path = tmp_path / "one.syx"
    path.write_bytes(_patch_only_syx(patch_name="Hide Tone"))
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        import_path(str(path), library)
        for row in library.list_records(kind="patch"):
            library.hide(row.id)
        again = import_path(str(path), library)
        bypass = import_path(str(path), library, policy=DuplicatePolicy.BYPASS)
    assert (again.imported, again.hidden_skipped, again.skipped) == (0, 35, 35)
    assert (bypass.imported, bypass.hidden_skipped) == (35, 0)


def test_a_cancel_while_storing_keeps_the_stored_banks(tmp_path: Path) -> None:
    root = tmp_path / "banks"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir(parents=True)
    (root / "a" / "one.syx").write_bytes(_patch_only_syx(patch_name="Alpha One"))
    (root / "b" / "two.syx").write_bytes(_patch_only_syx(patch_name="Beta Two"))
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        summary = import_path(
            str(root),
            library,
            policy=DuplicatePolicy.BYPASS,
            cancel=lambda: library.count() >= 1,
        )
        assert library.count() == 35
    assert (summary.cancelled, summary.imported) == (True, 35)


def test_parse_progress_and_cancel(tmp_path: Path) -> None:
    root = tmp_path / "banks"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir(parents=True)
    (root / "a" / "one.syx").write_bytes(_patch_only_syx(patch_name="Alpha One"))
    (root / "b" / "two.syx").write_bytes(_patch_only_syx(patch_name="Beta Two"))
    calls: list[tuple[int, int, str]] = []
    with staging.stage_import_source(str(root)) as staged:
        batch = parse_banks(
            staged,
            progress=lambda d, t, s: calls.append((d, t, s)),
            cancel=lambda: bool(calls),
        )
    assert batch.cancelled is True
    assert len(batch.units) == 1
    assert calls == [(1, 2, "one.syx [RAM1]")]


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_scanned_counts_staging_issues_too(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "bank.syx").write_bytes(_patch_only_syx(patch_name="Near Here"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (source / "linked").symlink_to(elsewhere, target_is_directory=True)
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        summary = import_path(str(source), library)
    assert (summary.scanned, summary.files_failed) == (2, 1)


def test_the_docs_describe_the_per_bank_transaction() -> None:
    notes = (ROOT / "docs" / "RESOLUTION_NOTES.md").read_text(encoding="utf-8")
    flat = " ".join(notes.split())
    assert "parse_banks(staged)" in flat
    assert "vinsynlib.ingest.commit_units" in flat
    assert "rolled back whole" in flat
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert "Each bank is stored in one transaction" in readme
