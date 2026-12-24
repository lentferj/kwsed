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

"""Offline db-import and db-similar CLI commands. Invented names only."""

from __future__ import annotations

import io
import zipfile
from typing import Any

from kws import banks, libcodec
from kws import messages as m
from kws import records as r
from kws.syxdb import SyxLibrary
from kwsed import cli
from tests.test_bankbuild import make_patch, make_performance, make_waveseq


def _run(argv: list[str], capsys: Any) -> tuple[int, str, str]:
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def _perf_dump(name: str = "Copper Field") -> bytes:
    perfs = []
    for i in range(banks.PERFORMANCES_PER_BANK):
        if i < banks.PATCHES_PER_BANK:
            parts: tuple[tuple[int, int], ...] = ((0, i),)
        else:
            parts = (
                (0, i % banks.PATCHES_PER_BANK),
                (0, (i + 7) % banks.PATCHES_PER_BANK),
            )
        perfs.append(make_performance(name, parts))
    return m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 0, b"".join(perfs))


def _patch_dump(name="Silver Ridge"):
    patches = [
        make_patch(name, waves=((3, 40 + i), (3, 40), (3, 40), (3, 40)))
        for i in range(banks.PATCHES_PER_BANK)
    ]
    return m.frame_bulk(m.Function.ALL_PATCH_DUMP, 0, b"".join(patches))


def _waveseq_dump():
    ws, _starts = make_waveseq({0: [40, 41]})
    return m.frame_bulk(m.Function.ALL_WAVESEQ_DUMP, 0, ws)


def _write_syx(path, *chunks):
    path.write_bytes(b"".join(chunks))
    return path


def test_db_import_file_and_reimport_policy(tmp_path, capsys):
    db = str(tmp_path / "lib.db")
    syx = _write_syx(tmp_path / "one.syx", _patch_dump("Silver Ridge"))

    code, out, err = _run(["db-import", str(syx), "--db", db], capsys)
    assert code == 0
    assert "scanned 1" in out
    assert "imported " in out
    assert "files_failed 0" in out
    assert err == ""
    with SyxLibrary(db) as library:
        count = library.count(kind="patch")
    assert count == banks.PATCHES_PER_BANK

    # Re-import same file: default policy skips duplicates, not a failure.
    code, out, err = _run(["db-import", str(syx), "--db", db], capsys)
    assert code == 0
    assert "imported 0" in out
    assert "skipped " in out
    assert "files_failed 0" in out
    with SyxLibrary(db) as library:
        assert library.count(kind="patch") == count

    # --no-dupe-check inserts duplicates.
    code, out, err = _run(
        ["db-import", str(syx), "--db", db, "--no-dupe-check"], capsys
    )
    assert code == 0
    assert "imported " in out
    assert "skipped 0" in out
    with SyxLibrary(db) as library:
        assert library.count(kind="patch") == count * 2


def test_db_import_directory_companions_and_no_recursive(tmp_path, capsys):
    db = str(tmp_path / "lib.db")
    root = tmp_path / "src"
    root.mkdir()
    # Companion files sharing a stem so they group into one logical bank.
    _write_syx(root / "NorthBank_Performances.syx", _perf_dump("Copper Field"))
    _write_syx(root / "NorthBank_Patches.syx", _patch_dump("Silver Ridge"))
    _write_syx(root / "NorthBank_Waveseq.syx", _waveseq_dump())

    code, out, err = _run(["db-import", str(root), "--db", db], capsys)
    assert code == 0
    assert "files_failed 0" in out
    assert err == ""
    with SyxLibrary(db) as library:
        # A complete grouped bank yields performance + patch rows.
        assert library.count(kind="performance") == banks.PERFORMANCES_PER_BANK
        assert library.count(kind="patch") == banks.PATCHES_PER_BANK

    # --no-recursive on a tree where the only file is nested imports nothing.
    db2 = str(tmp_path / "lib2.db")
    tree = tmp_path / "tree"
    nested = tree / "inner"
    nested.mkdir(parents=True)
    _write_syx(nested / "deep.syx", _patch_dump("Deep Stone"))
    code, out, err = _run(
        ["db-import", str(tree), "--db", db2, "--no-recursive"], capsys
    )
    assert code == 0
    assert "imported 0" in out
    with SyxLibrary(db2) as library:
        assert library.count() == 0

    # Recursive (default) imports the nested file.
    code, out, err = _run(["db-import", str(tree), "--db", db2], capsys)
    assert code == 0
    assert "imported " in out
    with SyxLibrary(db2) as library:
        assert library.count(kind="patch") == banks.PATCHES_PER_BANK


def test_db_import_zip_archive_source_path(tmp_path, capsys):
    db = str(tmp_path / "lib.db")
    inner = _patch_dump("Silver Ridge")
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("inner/bank.syx", inner)

    code, out, _err = _run(["db-import", str(archive), "--db", db], capsys)
    assert code == 0
    assert "files_failed 0" in out
    with SyxLibrary(db) as library:
        rows = library.list_records(kind="patch", order="id")
        assert rows
        assert rows[0].source_path.startswith("archive-v1:")


def test_db_import_corrupt_file_and_nonexistent_path(tmp_path, capsys):
    db = str(tmp_path / "lib.db")
    root = tmp_path / "mixed"
    root.mkdir()
    _write_syx(root / "good.syx", _patch_dump("Silver Ridge"))
    (root / "bad.syx").write_bytes(b"not a sysex dump at all")

    code, out, err = _run(["db-import", str(root), "--db", db], capsys)
    assert code == 1
    assert "issue:" in err
    assert "files_failed " in out
    # The good file's rows were still imported.
    with SyxLibrary(db) as library:
        assert library.count(kind="patch") == banks.PATCHES_PER_BANK

    # Nonexistent path -> exit code 2, no library opened/needed.
    missing = tmp_path / "nope.syx"
    code, out, err = _run(["db-import", str(missing), "--db", db], capsys)
    assert code == 2
    assert "error:" in err
    assert "does not exist" in err


def test_db_similar_reports_pairs_and_filters(tmp_path, capsys):
    db = str(tmp_path / "lib.db")
    # Two near-identical canonical patch rows: same waves, different names
    # and one settings byte differing so the sound digest differs.
    base = bytearray(
        make_patch("Alpha Tone", waves=((3, 40), (3, 40), (3, 40), (3, 40)))
    )
    other = bytearray(base)
    other[0:10] = b"Beta Tone "
    # Change one settings byte (patch offset 20, inside 16..90).
    other[20] = (other[20] ^ 0x01) & 0x7F

    row_a = libcodec.canonicalize_patch(bytes(base), source_scope="RAM1", sources={})
    row_b = libcodec.canonicalize_patch(bytes(other), source_scope="RAM1", sources={})

    with SyxLibrary(db) as library:
        library.insert_record(row_a, kind="patch", name="Alpha Tone")
        library.insert_record(row_b, kind="patch", name="Beta Tone")

    code, out, err = _run(["db-similar", "--db", db], capsys)
    assert code == 0
    assert err == ""
    assert "Alpha Tone" in out
    assert "Beta Tone" in out
    assert "scanned 2" in out
    assert "pairs 1" in out
    assert "~" in out

    # --min-score 101 suppresses the pair.
    code, out, err = _run(["db-similar", "--db", db, "--min-score", "101"], capsys)
    assert code == 0
    assert "pairs 0" in out
    assert " ~ " not in out

    # --kind performance ignores the patch rows.
    code, out, err = _run(["db-similar", "--db", db, "--kind", "performance"], capsys)
    assert code == 0
    assert "pairs 0" in out
    assert "scanned 0" in out


def test_db_import_and_similar_are_offline():
    # Registered as offline commands so cli.main never opens MIDI.
    assert "db-import" in cli._OFFLINE
    assert "db-similar" in cli._OFFLINE
    assert "db-import" in cli._COMMANDS
    assert "db-similar" in cli._COMMANDS
