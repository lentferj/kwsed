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

"""Abnormal exits, retry, and zero library-to-unit wiring."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from kws import syxdb
from kwsed.app import KwsedApp
from kwsed.demo import DemoDevice
from vinsynlib.ui.library import LibraryScreen


async def test_default_is_lazy_memory_and_unit_keys_do_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = DemoDevice()
    forbidden = {}
    for name in (
        "select",
        "select_multi",
        "read_bank",
        "read_bank_names",
        "identify",
        "write_bank",
        "write_bank_bundle",
        "read_multi",
        "write_multi",
        "write_patch",
        "write_performance",
        "send_performance_to_buffer",
    ):
        spy = Mock(side_effect=AssertionError(f"offline library called {name}"))
        monkeypatch.setattr(device, name, spy)
        forbidden[name] = spy
    app = KwsedApp(device)
    assert app._library_store is None
    async with app.run_test() as pilot:
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, LibraryScreen)
        assert screen.library.path == ":memory:"
        app.action_library()
        assert app._library_store is screen.library
        before = app._write_gate.armed
        for key in ("down", "up", "enter", "l", "i", "w", "c", "I", "r"):
            await pilot.press(key)
            await pilot.pause()
        assert app._write_gate.armed is before
        assert all(spy.call_count == 0 for spy in forbidden.values())


async def test_push_failure_closes_once_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[syxdb.SyxLibrary] = []
    real_close = syxdb.SyxLibrary.close

    def close(store: syxdb.SyxLibrary) -> None:
        closed.append(store)
        real_close(store)

    monkeypatch.setattr(syxdb.SyxLibrary, "close", close)
    app = KwsedApp(DemoDevice(), library_path=str(tmp_path / "lib.db"))
    async with app.run_test() as pilot:
        push = app.push_screen
        notify = Mock()
        with monkeypatch.context() as patch:
            patch.setattr(app, "notify_status", notify)
            patch.setattr(
                app, "push_screen", Mock(side_effect=RuntimeError("push failed"))
            )
            app.action_library()
        assert len(closed) == 1 and app._library_store is None
        notify.assert_called_with("cannot open library: push failed", refused=True)
        assert app.push_screen == push
        await pilot.press("L")
        await pilot.pause()
        assert isinstance(app.screen, LibraryScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert len(closed) == 2 and app._library_store is None
    assert len(closed) == 2


async def test_abrupt_app_exit_closes_owned_library_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[syxdb.SyxLibrary] = []
    real_close = syxdb.SyxLibrary.close

    def close(store: syxdb.SyxLibrary) -> None:
        closed.append(store)
        real_close(store)

    monkeypatch.setattr(syxdb.SyxLibrary, "close", close)
    app = KwsedApp(DemoDevice())
    async with app.run_test() as pilot:
        await pilot.press("L")
        await pilot.pause()
        assert isinstance(app.screen, LibraryScreen)
        app.exit()
    assert len(closed) == 1
    assert app._library_store is None


async def test_bad_path_reports_error_and_root_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "not-sqlite.db"
    bad.write_text("invented invalid sqlite")
    app = KwsedApp(DemoDevice(), library_path=str(bad))
    notify = Mock()
    async with app.run_test() as pilot:
        monkeypatch.setattr(app, "notify_status", notify)
        await pilot.press("L")
        await pilot.pause()
        assert app._library_store is None
        assert not isinstance(app.screen, LibraryScreen)
        assert any(
            str(call.args[0]).startswith("cannot open library:")
            and call.kwargs.get("refused")
            for call in notify.call_args_list
        )
