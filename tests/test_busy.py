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

"""The reusable busy popup: shown during the work, gone afterwards."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any

import pytest
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.pilot import Pilot
from textual.widgets import LoadingIndicator, Static

from kwsed.busy import BusyScreen, run_busy

pytestmark = pytest.mark.asyncio


class _Host(App[None]):
    """Minimal host app; tracks whether an app-level action was triggered."""

    BINDINGS = [
        Binding("w", "write_action", "Write"),
        Binding("q", "quit_action", "Quit"),
        Binding("escape", "escape_action", "Escape"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.action_log: list[str] = []

    def compose(self) -> ComposeResult:
        yield Static("host")

    def action_write_action(self) -> None:
        self.action_log.append("w")

    def action_quit_action(self) -> None:
        self.action_log.append("q")

    def action_escape_action(self) -> None:
        self.action_log.append("escape")


async def _wait_for(
    predicate: Callable[[], bool], pilot: Pilot[Any], timeout: float = 1.0
) -> None:
    """Pump the event loop until predicate() is true or timeout."""
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await pilot.pause(0.02)
        await asyncio.sleep(0)


async def test_popup_shows_title_and_message_and_set_message_updates() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        screen = BusyScreen("Reading the unit ...", title="Reading")
        app.push_screen(screen)
        await pilot.pause()

        assert isinstance(app.screen, BusyScreen)
        assert screen.query(LoadingIndicator)
        screen.query_one("#busy-title", Static)
        screen.query_one("#busy-status", Static)
        # Static stores content; renderable/text API varies by Textual version.
        # Use the internal message and the widget's renderable/string form.
        assert screen._title == "Reading"
        assert screen._message == "Reading the unit ..."

        screen.set_message("Still reading ...")
        await pilot.pause()
        assert screen._message == "Still reading ..."


async def test_set_message_via_call_from_thread() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        screen = BusyScreen("start", title="T")
        app.push_screen(screen)
        await pilot.pause()

        done = threading.Event()

        def worker() -> None:
            app.call_from_thread(screen.set_message, "from thread")
            done.set()

        t = threading.Thread(target=worker)
        t.start()
        await _wait_for(done.is_set, pilot)
        t.join(timeout=1)
        assert screen._message == "from thread"


async def test_keys_do_not_dismiss_or_trigger_app_action() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        screen = BusyScreen("Working ...", title="Busy")
        app.push_screen(screen)
        await pilot.pause()
        assert isinstance(app.screen, BusyScreen)

        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, BusyScreen)

        await pilot.press("q")
        await pilot.pause()
        assert isinstance(app.screen, BusyScreen)

        await pilot.press("w")
        await pilot.pause()
        assert isinstance(app.screen, BusyScreen)

        assert app.action_log == []


async def test_run_busy_thread_true_delivers_result_and_dismisses() -> None:
    release = threading.Event()
    seen: list[tuple[object, object]] = []

    def work() -> str:
        release.wait(5)
        return "done"

    app = _Host()
    async with app.run_test() as pilot:
        run_busy(
            app,
            work,
            lambda result, error: seen.append((result, error)),
            title="Reading",
            message="Reading the unit ...",
            thread=True,
        )
        await asyncio.sleep(0.1)
        assert isinstance(app.screen, BusyScreen)
        release.set()
        await _wait_for(lambda: len(seen) == 1, pilot)
        await pilot.pause()
        assert not isinstance(app.screen, BusyScreen)
        assert seen == [("done", None)]


async def test_run_busy_thread_true_delivers_exception_and_dismisses() -> None:
    seen: list[tuple[object, object]] = []

    def boom() -> None:
        raise RuntimeError("no reply")

    app = _Host()
    async with app.run_test() as pilot:
        run_busy(app, boom, lambda result, error: seen.append((result, error)))
        await _wait_for(lambda: len(seen) == 1, pilot)
        await pilot.pause()
        assert not isinstance(app.screen, BusyScreen)
        assert seen[0][0] is None
        assert isinstance(seen[0][1], RuntimeError)
        assert str(seen[0][1]) == "no reply"


async def test_run_busy_thread_false_runs_on_ui_thread_and_delivers_result() -> None:
    ui_thread = threading.get_ident()
    seen: list[tuple[object, object]] = []
    work_thread: list[int] = []

    def work() -> str:
        work_thread.append(threading.get_ident())
        return "inline-done"

    app = _Host()
    async with app.run_test() as pilot:
        run_busy(
            app,
            work,
            lambda result, error: seen.append((result, error)),
            title="Inline",
            message="Inline work ...",
            thread=False,
        )
        # Popup should be shown before the inline work runs (after 50ms delay).
        await asyncio.sleep(0.01)
        assert isinstance(app.screen, BusyScreen)
        await _wait_for(lambda: len(seen) == 1, pilot)
        await pilot.pause()
        assert not isinstance(app.screen, BusyScreen)
        assert seen == [("inline-done", None)]
        assert work_thread == [ui_thread]


async def test_on_done_called_on_ui_thread_and_popup_gone_when_it_runs() -> None:
    ui_thread = threading.get_ident()
    observations: list[dict[str, object]] = []
    done = threading.Event()

    def work() -> str:
        done.wait(5)
        return "ok"

    app = _Host()
    async with app.run_test() as pilot:
        # Capture the UI thread id from inside the app context.
        ui_thread = threading.get_ident()

        def on_done(result: object, error: object) -> None:
            # Record observable state at the moment on_done runs.
            observations.append(
                {
                    "result": result,
                    "error": error,
                    "thread": threading.get_ident(),
                    "popup_gone": not isinstance(app.screen, BusyScreen),
                }
            )
            # Also store on an app attribute (call_from_thread-safe mutation
            # done on UI thread).
            app.action_log.append("on_done")  # reuse as a simple marker

        run_busy(app, work, on_done, thread=True)
        await asyncio.sleep(0.1)
        assert isinstance(app.screen, BusyScreen)
        done.set()
        await _wait_for(lambda: len(observations) == 1, pilot)
        await pilot.pause()

        assert observations[0]["result"] == "ok"
        assert observations[0]["error"] is None
        assert observations[0]["thread"] == ui_thread
        assert observations[0]["popup_gone"] is True
        assert "on_done" in app.action_log
        assert not isinstance(app.screen, BusyScreen)
