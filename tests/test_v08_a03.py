# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026 kwsed contributors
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

"""Real shared-screen key routes, not a local replacement widget."""

from pathlib import Path

from textual.app import App
from textual.widgets import DataTable, Static

from kws import libcodec, syxdb
from kwsed import libraryscreen
from tests.test_libraryscreen import make_patch, make_performance
from vinsynlib.ui.dedupe import DedupeScreen
from vinsynlib.ui.detail import RecordDetailScreen
from vinsynlib.ui.help import HelpModal
from vinsynlib.ui.library import LibraryScreen


async def test_kind_detail_help_and_hidden_keys(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch_id = library.insert_record(
            libcodec.encode_patch_row(make_patch("[bold]")),
            kind="patch",
            rating=4,
            note="plain [red]",
        )
        library.insert_record(
            libcodec.canonicalize_performance(
                make_performance("Scene"), resolve_patch=lambda _b, _p: None
            ),
            kind="performance",
        )
        screen = libraryscreen.build_library_screen(library)
        assert type(screen) is LibraryScreen
        assert screen.library is library
        app: App[None] = App()
        async with app.run_test(size=(120, 40)) as pilot:
            app.push_screen(screen)
            await pilot.pause()
            assert len(screen.current_rows()) == 2
            await pilot.press("f")
            await pilot.pause()
            annotated = library.get(patch_id)
            assert annotated is not None and annotated.favourite
            await pilot.press("T")
            await pilot.pause()
            assert {row.kind for row in screen.current_rows()} == {"patch"}
            await pilot.press("d")
            await pilot.pause()
            detail = app.screen
            assert isinstance(detail, RecordDetailScreen)
            assert "name: [bold]" in detail.lines
            assert "note: plain [red]" in detail.lines
            await pilot.press("escape", "question_mark")
            await pilot.pause()
            help_screen = app.screen
            assert isinstance(help_screen, HelpModal)
            assert help_screen._sections is libraryscreen.LIBRARY_HELP_SECTIONS
            await pilot.press("escape", "H")
            await pilot.pause()
            hidden = library.get(patch_id)
            assert hidden is not None and not hidden.active
            assert not screen.current_rows()
            await pilot.press("v", "v", "v")
            await pilot.pause()
            assert screen.view == "hidden"
            assert [row.id for row in screen.current_rows()] == [patch_id]
            await pilot.press("H")
            await pilot.pause()
            restored = library.get(patch_id)
            assert restored is not None and restored.active
            assert not screen.current_rows()
            await pilot.press("escape")
            await pilot.pause()
        assert library.count() == 2


async def test_backup_key_creates_reopenable_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    with syxdb.SyxLibrary(str(path)) as library:
        library.insert_record(
            libcodec.encode_patch_row(make_patch("Amber")), kind="patch", note="memo"
        )
        screen = libraryscreen.build_library_screen(library)
        app: App[None] = App()
        async with app.run_test() as pilot:
            app.push_screen(screen)
            await pilot.pause()
            await pilot.press("B")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert not screen.chain_live
            text = str(screen.query_one("#library-status", Static).render())
            assert "library backup:" in text
            snapshots = list((tmp_path / "backups").glob("*.db"))
            assert len(snapshots) == 1
            with syxdb.SyxLibrary(str(snapshots[0])) as copied:
                assert copied.list_records()[0].note == "memo"


async def test_shared_dedupe_and_similarity_keys(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        a = bytearray(make_patch("Alpha"))
        b = bytearray(make_patch("Beta"))
        b[20] = 4
        library.insert_record(libcodec.encode_patch_row(bytes(a)), kind="patch")
        library.insert_record(libcodec.encode_patch_row(bytes(b)), kind="patch")
        screen = libraryscreen.build_library_screen(library)
        app: App[None] = App()
        async with app.run_test(size=(120, 40)) as pilot:
            app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D")
            await pilot.pause()
            dedupe = app.screen
            assert isinstance(dedupe, DedupeScreen)
            assert dedupe._discard_guard is not None
            await pilot.press("question_mark")
            await pilot.pause()
            help_screen = app.screen
            assert isinstance(help_screen, HelpModal)
            assert help_screen._sections is libraryscreen.DEDUPE_HELP_SECTIONS
            await pilot.press("escape", "s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert dedupe.query_one("#dedupe-table", DataTable).row_count == 1
            assert dedupe._pairs[0].a.kind == "patch"
            # The shared similar-mode Escape first returns to exact mode.
            await pilot.press("escape", "escape")
            await pilot.pause()
            assert library.count() == 2
            assert app.screen is screen
