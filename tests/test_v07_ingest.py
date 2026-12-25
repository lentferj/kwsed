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

"""vinsynlib 0.7.0: banks are parsed by kwsed and committed by vinsynlib.ingest."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kws.syxdb import SyxLibrary
from kwsed import cli
from kwsed.libraryingest import import_path, parse_banks
from tests.test_libraryingest import _full_bank_syx, _patch_only_syx
from vinsynlib import ingest, staging
from vinsynlib.syxdb import DuplicatePolicy


def _two_banks(root: Path) -> Path:
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir(parents=True)
    (root / "a" / "one.syx").write_bytes(_patch_only_syx(patch_name="Alpha One"))
    (root / "b" / "two.syx").write_bytes(_patch_only_syx(patch_name="Beta Two"))
    return root


def test_the_summary_and_issues_are_the_shared_types(tmp_path: Path) -> None:
    root = tmp_path / "mixed"
    root.mkdir()
    (root / "good.syx").write_bytes(_patch_only_syx(patch_name="Good Tone"))
    bad = root / "bad.syx"
    bad.write_bytes(b"NOT A SYSEX DUMP AT ALL")
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        summary = import_path(str(root), library)
    assert isinstance(summary, ingest.IngestSummary)
    (issue,) = summary.issues
    assert isinstance(issue, ingest.IngestIssue)
    assert issue.path == str(bad)
    assert issue.reason
    assert (summary.scanned, summary.imported, summary.files_failed) == (2, 35, 1)


def test_progress_is_called_once_per_stored_bank_with_its_label(
    tmp_path: Path,
) -> None:
    root = _two_banks(tmp_path / "banks")
    calls: list[tuple[int, int, str]] = []
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        import_path(
            str(root),
            library,
            policy=DuplicatePolicy.BYPASS,
            progress=lambda done, total, label: calls.append((done, total, label)),
        )
    assert calls == [(1, 2, "one.syx [RAM1]"), (2, 2, "two.syx [RAM1]")]


def test_a_bank_that_fails_to_store_is_rolled_back_and_the_run_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _two_banks(tmp_path / "banks")
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        original = library.insert_record
        inserts = 0

        def flaky(*args: Any, **kwargs: Any) -> int:
            nonlocal inserts
            inserts += 1
            if inserts == 3:
                raise ValueError("boom")
            return original(*args, **kwargs)

        monkeypatch.setattr(library, "insert_record", flaky)
        summary = import_path(str(root), library, policy=DuplicatePolicy.BYPASS)
        labels = {row.source_label for row in library.list_records(kind="patch")}
    assert labels == {"two.syx [RAM1]"}
    assert summary.imported == 35
    assert (summary.units_rolled_back, summary.files_failed) == (1, 1)
    assert [(i.path, i.reason) for i in summary.issues] == [
        ("one.syx [RAM1]", "record store failed: boom")
    ]


def test_a_cancel_while_reading_stores_nothing(tmp_path: Path) -> None:
    root = _two_banks(tmp_path / "banks")
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        summary = import_path(str(root), library, cancel=lambda: True)
        assert library.count() == 0
    assert summary.cancelled is True
    assert summary.imported == 0


def test_on_ask_gets_the_parsed_record(tmp_path: Path) -> None:
    path = tmp_path / "factory.syx"
    path.write_bytes(_full_bank_syx())
    asked: list[tuple[str, str | None]] = []
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        import_path(str(path), library)

        def on_ask(record: ingest.ParsedRecord, matches: list[Any]) -> bool:
            asked.append((record.kind, record.label))
            return False

        import_path(str(path), library, policy=DuplicatePolicy.PER_HIT, on_ask=on_ask)
    assert len(asked) == 85
    assert {label for _kind, label in asked} == {"factory.syx [RAM1]"}


def test_parse_banks_turns_each_bank_into_one_unit(tmp_path: Path) -> None:
    root = _two_banks(tmp_path / "banks")
    with staging.stage_import_source(str(root)) as staged:
        batch = parse_banks(staged)
    assert isinstance(batch, ingest.ParsedBatch)
    assert [unit.label for unit in batch.units] == ["one.syx [RAM1]", "two.syx [RAM1]"]
    first = batch.units[0]
    assert first.container == "file"
    assert first.provenance == (str(root / "a" / "one.syx"),)
    assert len(first.records) == 35
    assert {record.label for record in first.records} == {"one.syx [RAM1]"}
    assert {record.kind for record in first.records} == {"patch"}


def test_db_import_prints_each_issue_with_its_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "mixed"
    root.mkdir()
    (root / "good.syx").write_bytes(_patch_only_syx(patch_name="Good Tone"))
    bad = root / "bad.syx"
    bad.write_bytes(b"NOT A SYSEX DUMP AT ALL")
    code = cli.main(["db-import", str(root), "--db", str(tmp_path / "lib.db")])
    err = capsys.readouterr().err
    assert code == 1
    assert f"issue: {bad}: " in err
    assert "IngestIssue(" not in err
