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
#
# This module's behaviour and public API are ported from tg500ed.ui.busy
# (tg500ed, GPL-2.0-or-later).  Nothing here knows about MIDI, the bridge or
# stores, so it can move to ``vinsynlib`` unchanged.

"""A reusable "please wait" popup with the blue travelling dots.

Two layers:

* :class:`BusyScreen` -- the modal itself: a title, the animated indicator
  and a message line that can be updated while work runs.  It swallows the
  keys that would otherwise reach the application underneath.
* :func:`run_busy` -- the one-call helper: show the popup, run ``work``
  (in a thread, so the dots animate, or inline for work that must stay on
  the UI thread, such as SQLite connections or widget building), dismiss the
  popup, then hand the result or the error to ``on_done`` on the UI thread.

Use the thread mode for device and network reads.  Use ``thread=False`` for
anything that touches widgets or a thread-bound database connection; the
popup is painted once before the work starts, but the dots stand still while
the UI thread is blocked.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, ClassVar, TypeVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import LoadingIndicator, Static

__all__ = ["BUSY_GROUP", "BusyScreen", "run_busy"]

#: Worker group of every :func:`run_busy` job, so a test (or a shutdown
#: handler) can wait for exactly these and nothing else.
BUSY_GROUP = "busy"

T = TypeVar("T")

_log = logging.getLogger(__name__)


class BusyScreen(ModalScreen[None]):
    """A modal that shows the animated indicator while work is under way.

    ``prefix`` names the widget ids (``<prefix>-dialog``, ``-title``,
    ``-spinner``, ``-status``), so a subclass keeps its own ids and CSS hooks.
    """

    prefix: ClassVar[str] = "busy"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "wait", "Please wait"),
        Binding("q", "wait", "Please wait"),
        # Consume ``w`` and friends: falling through to the application would
        # start a write (a full safety backup) while the work is unfinished.
        Binding("w", "wait", "Please wait"),
    ]

    DEFAULT_CSS = """
    BusyScreen { align: center middle; }
    BusyScreen > Vertical {
        width: 68; height: auto; padding: 1 2; border: thick $accent;
    }
    BusyScreen .busy-title { height: auto; text-style: bold; }
    BusyScreen LoadingIndicator { height: 3; }
    BusyScreen .busy-status { height: auto; color: $text-muted; }
    BusyScreen .busy-status.attention {
        background: $warning; color: #101010; text-style: bold;
    }
    BusyScreen .busy-status.refused {
        background: $error; color: $text; text-style: bold;
    }
    """

    def __init__(
        self,
        message: str = "Working ...",
        *,
        title: str = "Please wait",
        waiting: str | None = None,
    ) -> None:
        super().__init__()
        self._message = str(message)
        self._title = str(title)
        self._waiting = waiting

    def compose(self) -> ComposeResult:
        prefix = self.prefix
        with Vertical(id=f"{prefix}-dialog"):
            yield Static(
                self._title, id=f"{prefix}-title", classes="busy-title", markup=False
            )
            yield LoadingIndicator(id=f"{prefix}-spinner")
            yield Static(
                self._message,
                id=f"{prefix}-status",
                classes="busy-status attention",
                markup=False,
            )

    def set_message(self, text: str) -> None:
        """Replace the message line; safe to call before the screen mounts."""
        self._message = str(text)
        try:
            self.query_one(f"#{self.prefix}-status", Static).update(self._message)
        except Exception as exc:
            _log.debug("busy status widget is not mounted", exc_info=exc)

    def action_wait(self) -> None:
        self.set_message(self._waiting or "Still working; please wait ...")


def run_busy(  # noqa: C901
    app: App[Any],
    work: Callable[[], T],
    on_done: Callable[[T | None, BaseException | None], None] | None = None,
    *,
    title: str = "Please wait",
    message: str = "Working ...",
    thread: bool = True,
    screen_class: type[BusyScreen] = BusyScreen,
) -> BusyScreen:
    """Show the busy popup, run ``work``, dismiss, then call ``on_done``.

    ``on_done(result, error)`` runs on the UI thread after the popup is gone;
    exactly one of the two is meaningful (``error`` is ``None`` on success).
    With ``thread=True`` the work runs in a worker thread and must not touch
    widgets; with ``thread=False`` it runs on the UI thread after the popup
    has been painted once.  Returns the popup, so a long job can call its
    :meth:`BusyScreen.set_message` (from a thread, via ``call_from_thread``).
    """
    screen = screen_class(message, title=title)
    app.push_screen(screen)

    def finish(result: T | None, error: BaseException | None) -> None:
        try:
            # Pop synchronously so the popup is gone before on_done runs.
            if getattr(app, "screen", None) is screen:
                app.pop_screen()
            else:
                screen.dismiss(None)
        except Exception as exc:
            _log.debug("busy screen was already dismissed", exc_info=exc)
        if on_done is not None:
            on_done(result, error)
        elif error is not None:
            _log.error("busy work failed with no on_done handler: %s", error)

    if thread:

        def threaded() -> None:
            try:
                result = work()
            except BaseException as exc:  # reported to on_done, never lost
                app.call_from_thread(finish, None, exc)
                return
            app.call_from_thread(finish, result, None)

        app.run_worker(threaded, thread=True, exit_on_error=False, group=BUSY_GROUP)
    else:

        async def inline() -> None:
            # Yield to the event loop so the popup paints before the UI
            # thread blocks on the work.
            await asyncio.sleep(0.05)
            try:
                result = work()
            except BaseException as exc:
                finish(None, exc)
                return
            finish(result, None)

        app.run_worker(inline(), exit_on_error=False, group=BUSY_GROUP)
    return screen
