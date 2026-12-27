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

"""Default safety, explicit overrides and last-dependency guard integration."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from textual.app import App
from textual.widgets import Static

from kws import libcodec, syxdb
from kwsed import libraryscreen
from tests.test_libraryscreen import make_patch, make_performance
from vinsynlib.ui.dedupe import DedupeScreen


def test_offline_defaults_and_explicit_overrides(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(":memory:") as library:
        screen = libraryscreen.build_library_screen(library)
        assert screen._favorites is library
        assert screen._send_handler is None
        assert screen._previewer is None and screen._preview_request is None
        assert screen._capture_source is None and screen._import_source is None
        assert screen._write_gate is None and screen._dedupe_arm_write is None
        assert screen._clear_sidecars is None
        assert screen._folder_import_controller is None
        assert screen.check_action("backup_library", ()) is False
        assert screen.check_action("clear_library", ()) is False
        explicit = libraryscreen.build_library_screen(
            library,
            detail_provider=None,
            help_sections=None,
            dedupe_screen=False,
            erase_guard=None,
            discard_guard=None,
            kind_cycle=(),
            backup_dir=lambda: tmp_path,
            favorites=None,
        )
        assert explicit._detail_provider is None and explicit._help_sections is None
        assert not explicit._dedupe_screen
        assert explicit._erase_guard is None and explicit._discard_guard is None
        assert explicit._kind_cycle == ()
        assert explicit._favorites is None
        assert explicit._backup_dir is not None
        assert explicit._backup_dir() == tmp_path


def test_detail_is_plain_and_wrong_width_is_honest(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        row_id = library.insert_record(
            libcodec.encode_patch_row(make_patch("Invented")),
            kind="patch",
            favourite=True,
            rating=3,
            tags="one,two",
            note="[bold]",
            source_path="source.syx",
        )
        row = library.get(row_id)
        assert row is not None
        assert libraryscreen.record_detail_lines(row) == [
            f"row: {row_id}",
            "name: Invented",
            "kind: patch",
            "summary: no wave sequences",
            "favourite: yes",
            "rating: 3",
            "tags: one,two",
            "note: [bold]",
            "source: source.syx",
        ]
        assert "summary: unreadable canonical record" in (
            libraryscreen.record_detail_lines(replace(row, record=b"bad"))
        )


async def test_last_required_patch_erase_is_refused_and_hide_is_reversible(
    tmp_path: Path,
) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch = libcodec.encode_patch_row(make_patch("Invented"))
        row_id = library.insert_record(patch, kind="patch")
        perf = libcodec.canonicalize_performance(
            make_performance(parts=((0, 0),)),
            resolve_patch=lambda _b, _p: bytes.fromhex(
                syxdb.sound_digest(patch, "patch")
            ),
        )
        library.insert_record(perf, kind="performance")
        screen = libraryscreen.build_library_screen(library)
        app: App[None] = App()
        async with app.run_test() as pilot:
            app.push_screen(screen)
            await pilot.pause()
            await pilot.press("E")
            await pilot.pause()
            assert "required by a stored performance" in str(
                screen.query_one("#library-status", Static).render()
            )
            assert app.screen is screen
            assert library.count() == 2
            await pilot.press("H")
            await pilot.pause()
            row = library.get(row_id)
            assert row is not None and not row.active


async def test_confirmed_exact_fold_keeps_dependency_resolvable(tmp_path: Path) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "lib.db")) as library:
        patch = libcodec.encode_patch_row(make_patch("Invented"))
        first = library.insert_record(patch, kind="patch", rating=5)
        second = library.insert_record(patch, kind="patch", note="merged")
        library.insert_record(
            libcodec.canonicalize_performance(
                make_performance(parts=((0, 0),)),
                resolve_patch=lambda _b, _p: bytes.fromhex(
                    syxdb.sound_digest(patch, "patch")
                ),
            ),
            kind="performance",
        )
        screen = libraryscreen.build_library_screen(library)
        app: App[None] = App()
        async with app.run_test() as pilot:
            app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D")
            await pilot.pause()
            dedupe = app.screen
            assert isinstance(dedupe, DedupeScreen)
            await pilot.press("k")
            await pilot.pause()
            assert library.get(second) is not None
            await pilot.press("y")
            await pilot.pause()
            assert library.get(second) is None
            survivor = library.get(first)
            assert (
                survivor is not None and survivor.active and survivor.note == "merged"
            )
            await pilot.press("escape")
            await pilot.pause()
            assert [row.id for row in screen.current_rows()] == [
                row.id for row in library.list_records()
            ]


def test_failed_implicit_factory_closes_only_its_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with syxdb.SyxLibrary(str(tmp_path / "owned.db")) as owned:
        close = Mock(wraps=owned.close)
        monkeypatch.setattr(owned, "close", close)
        monkeypatch.setattr(libraryscreen, "SyxLibrary", Mock(return_value=owned))
        monkeypatch.setattr(
            libraryscreen, "LibraryScreen", Mock(side_effect=RuntimeError("broken"))
        )
        with pytest.raises(RuntimeError, match="broken"):
            libraryscreen.build_library_screen()
        assert close.call_count == 1
        close.reset_mock()
        with pytest.raises(RuntimeError, match="broken"):
            libraryscreen.build_library_screen(owned)
        assert close.call_count == 0
