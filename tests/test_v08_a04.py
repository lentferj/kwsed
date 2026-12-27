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

"""Real app key entry, label-card coexistence, and owned-store lifetime."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from textual.binding import Binding

from kws import libcodec, syxdb
from kwsed.app import KEY_HINTS, KwsedApp
from kwsed.demo import DemoDevice
from tests.test_libraryscreen import make_patch
from vinsynlib.ui.dedupe import DedupeScreen
from vinsynlib.ui.library import LibraryScreen


async def test_L_opens_and_reopens_file_library_without_selecting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = str(tmp_path / "lib.db")
    with syxdb.SyxLibrary(path) as library:
        row_id = library.insert_record(
            libcodec.encode_patch_row(make_patch("Invented")), kind="patch"
        )
    closed: list[syxdb.SyxLibrary] = []
    real_close = syxdb.SyxLibrary.close

    def close(store: syxdb.SyxLibrary) -> None:
        closed.append(store)
        real_close(store)

    monkeypatch.setattr(syxdb.SyxLibrary, "close", close)
    app = KwsedApp(DemoDevice(), library_path=path)
    assert app._library_store is None
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, LibraryScreen)
        store: syxdb.SyxLibrary = screen.library
        assert id(app._library_store) == id(store)
        assert screen.current_rows()[0].id == row_id
        await pilot.press("f", "down", "up", "D")
        await pilot.pause()
        assert isinstance(app.screen, DedupeScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert closed == []
        assert store.count() == 1
        await pilot.press("escape")
        await pilot.pause()
        assert closed == [store]
        assert app._library_store is None
        await pilot.press("L")
        await pilot.pause()
        reopened = app.screen
        assert isinstance(reopened, LibraryScreen)
        assert reopened.current_rows()[0].favourite
        await pilot.press("q")
        await pilot.pause()
        assert len(closed) == 2
        assert app.device.selected_log == []
    assert len(closed) == 2


async def test_ctrl_l_retains_existing_label_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = KwsedApp(DemoDevice())
    label = Mock()

    def label_action() -> None:
        # Textual introspects callbacks; a bare Mock synthesizes those fields.
        label()

    monkeypatch.setattr(app, "action_label_card", label_action)
    bindings = {
        binding.key: binding.action
        for binding in app.BINDINGS
        if isinstance(binding, Binding)
    }
    assert bindings["L"] == "library"
    assert bindings["ctrl+l"] == "label_card"
    assert "L library" in KEY_HINTS
    assert "ctrl+l label card" in KEY_HINTS
    async with app.run_test() as pilot:
        await pilot.press("ctrl+l")
        await pilot.pause()
        label.assert_called_once_with()
        await pilot.press("L")
        await pilot.pause()
        assert isinstance(app.screen, LibraryScreen)
        assert label.call_count == 1


@pytest.mark.parametrize("busy", ["gate", "exchange"])
async def test_busy_refusal_does_not_open_store(
    monkeypatch: pytest.MonkeyPatch, busy: str
) -> None:
    app = KwsedApp(DemoDevice())
    notify = Mock()
    monkeypatch.setattr(app, "notify_status", notify)
    async with app.run_test() as pilot:
        if busy == "gate":
            app._busy = True
        else:
            app._exchange.acquire()
        try:
            await pilot.press("L")
            await pilot.pause()
            assert app._library_store is None
            assert not isinstance(app.screen, LibraryScreen)
            assert any(
                call.args == ("busy",) and call.kwargs.get("refused")
                for call in notify.call_args_list
            )
        finally:
            if busy == "gate":
                app._busy = False
            else:
                app._exchange.release()
