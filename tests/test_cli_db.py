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

"""Offline ``db-*`` CLI commands.  No MIDI, no real data dir, invented names."""

from __future__ import annotations

import pytest

from kws import libcodec
from kws.syxdb import SyxLibrary
from kwsed import cli
from tests.test_bankbuild import make_patch


def _row(name: str, wave: int = 10) -> bytes:
    patch = make_patch(name, waves=((3, wave), (3, wave), (3, wave), (3, wave)))
    return libcodec.canonicalize_patch(patch, source_scope="RAM1", sources={})


def _make_db(path):
    db = str(path)
    with SyxLibrary(db) as library:
        # Two identical sounds with different names (a duplicate group) plus a third.
        id_a = library.insert_record(_row("Alpha One", 10), kind="patch")
        id_b = library.insert_record(_row("Alpha Two", 10), kind="patch")
        id_c = library.insert_record(_row("Bright Bell", 11), kind="patch")
    return db, id_a, id_b, id_c


def _run(argv, capsys):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_db_list_filters_and_footer(tmp_path, capsys):
    db, _id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")

    code, out, _err = _run(["db-list", "--db", db], capsys)
    assert code == 0
    assert "Alpha One" in out
    assert "Alpha Two" in out
    assert "Bright Bell" in out
    assert "3 rows" in out

    code, out, _err = _run(["db-list", "--db", db, "--kind", "patch"], capsys)
    assert code == 0
    assert "Alpha One" in out

    code, out, _err = _run(["db-list", "--db", db, "--search", "Bright"], capsys)
    assert code == 0
    assert "Bright Bell" in out
    assert "Alpha One" not in out
    assert "1 row" in out

    # --favourites filters (none yet).
    code, out, _err = _run(["db-list", "--db", db, "--favourites"], capsys)
    assert code == 0
    assert "no rows" in out


def test_db_show_and_missing_id(tmp_path, capsys):
    db, id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")

    code, out, _err = _run(["db-show", str(id_a), "--db", db], capsys)
    assert code == 0
    assert "Alpha One" in out
    assert "kind" in out
    assert "patch" in out
    assert "sound_digest" in out
    assert "full_digest" in out
    assert "favourite" in out

    with pytest.raises(SystemExit) as exc:
        cli.main(["db-show", "9999", "--db", db])
    assert "no library row with id 9999" in str(exc.value)


def test_db_fav_rate_tag_note_persist(tmp_path, capsys):
    db, id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")

    code, out, _err = _run(["db-fav", str(id_a), "--db", db], capsys)
    assert code == 0
    assert "favourite" in out

    code, out, _err = _run(["db-rate", str(id_a), "4", "--db", db], capsys)
    assert code == 0
    assert "rating 4" in out

    code, out, _err = _run(["db-tag", str(id_a), "lead,bright", "--db", db], capsys)
    assert code == 0
    assert "lead,bright" in out

    code, out, _err = _run(["db-note", str(id_a), "good snap", "--db", db], capsys)
    assert code == 0
    assert "good snap" in out

    # Persisted: reopen and verify.
    with SyxLibrary(db) as library:
        row = library.get(id_a)
        assert row is not None
        assert row.favourite is True
        assert row.rating == 4
        assert row.tags == "lead,bright"
        assert row.note == "good snap"

    # --off clears favourite.
    code, out, _err = _run(["db-fav", str(id_a), "--off", "--db", db], capsys)
    assert code == 0
    assert "not favourite" in out
    with SyxLibrary(db) as library:
        row = library.get(id_a)
        assert row is not None
        assert row.favourite is False

    # Rating validation.
    with pytest.raises(SystemExit) as exc:
        cli.main(["db-rate", str(id_a), "9", "--db", db])
    assert "rating must be 0..5" in str(exc.value)


def test_db_dedupe_dry_run_then_real(tmp_path, capsys):
    db, id_a, id_b, id_c = _make_db(tmp_path / "lib.db")

    # Dry run changes nothing.
    code, out, _err = _run(["db-dedupe", "--db", db, "--dry-run"], capsys)
    assert code == 0
    assert "dry run" in out
    assert "1 group" in out
    assert "1 row" in out
    assert "would be removed" in out
    with SyxLibrary(db) as library:
        assert library.count() == 3
        assert library.get(id_a) is not None
        assert library.get(id_b) is not None

    # Annotate so the picked best stays best, while the other carries
    # annotations that must be merged into the survivor.
    with SyxLibrary(db) as library:
        groups = library.duplicate_groups(kind="patch")
        assert len(groups) == 1
        best_id = groups[0].best.id
        other_id = next(r.id for r in groups[0].others)
        # Make the best clearly remain best.
        library.set_rating(best_id, 5)
        library.set_favourite(best_id, True)
        # The other carries annotations the survivor lacks.
        library.set_rating(other_id, 4)
        library.set_tags(other_id, "keepme")
        library.set_note(other_id, "merged-note")

    code, out, _err = _run(["db-dedupe", "--db", db], capsys)
    assert code == 0
    assert "1 group" in out
    assert "1 row" in out
    assert "removed" in out
    with SyxLibrary(db) as library:
        assert library.count() == 2
        survivor = library.get(best_id)
        gone = library.get(other_id)
        assert survivor is not None
        assert gone is None
        # Annotations merged into survivor: max rating, favourite OR,
        # tags/note filled when the survivor lacked them.
        assert survivor.rating == 5
        assert survivor.favourite is True
        assert survivor.tags == "keepme"
        assert survivor.note == "merged-note"
        # The different sound remains.
        assert library.get(id_c) is not None


def test_db_hide_restore_hidden(tmp_path, capsys):
    db, id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")

    code, out, _err = _run(["db-hide", str(id_a), "--db", db], capsys)
    assert code == 0
    assert "hidden" in out

    # Hidden rows are not in normal list.
    code, out, _err = _run(["db-list", "--db", db], capsys)
    assert code == 0
    assert "Alpha One" not in out
    assert "2 rows" in out

    # db-hidden shows it.
    code, out, _err = _run(["db-hidden", "--db", db], capsys)
    assert code == 0
    assert "Alpha One" in out
    assert "1 row" in out

    # restore brings it back.
    code, out, _err = _run(["db-restore", str(id_a), "--db", db], capsys)
    assert code == 0
    assert "restored" in out

    code, out, _err = _run(["db-list", "--db", db], capsys)
    assert code == 0
    assert "Alpha One" in out
    assert "3 rows" in out


def test_db_reindex(tmp_path, capsys):
    db, _id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")
    code, out, _err = _run(["db-reindex", "--db", db], capsys)
    assert code == 0
    assert "reindexed 3 rows" in out


def test_db_commands_are_offline(tmp_path, capsys):
    # No --demo/--port and no device; offline dispatch must not try to open MIDI.
    db, id_a, _id_b, _id_c = _make_db(tmp_path / "lib.db")
    # Each of these would fail if main() tried to build a device.
    for argv in [
        ["db-list", "--db", db],
        ["db-show", str(id_a), "--db", db],
        ["db-hidden", "--db", db],
        ["db-reindex", "--db", db],
    ]:
        code, _out, _err = _run(argv, capsys)
        assert code == 0
