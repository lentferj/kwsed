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
# This module's HelpModal shape and structured help renderer are ported from
# tg500ed.app.HelpModal and tg500ed.screens.help (tg500ed, GPL-2.0-or-later),
# reduced to the generic parts only.  No tg500ed-specific help text or names.

"""A reusable contextual help modal for kwsed.

The content is structured as sections of ``(key, description)`` rows so the
same data can be rendered as plain text or as a Rich table inside a Textual
modal.  The modal knows nothing about MIDI, the bridge or the main app.
"""

from __future__ import annotations

import logging
from typing import ClassVar

from rich.console import RenderableType
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

_log = logging.getLogger(__name__)

__all__ = ["HelpModal", "HelpSections", "format_help", "render_help"]

#: Structured help: (section heading, ((key/label, description), ...)).
HelpSections = tuple[tuple[str, tuple[tuple[str, str], ...]], ...]

_DEFAULT_HINT = "↑↓ scroll   ? / esc close"
_PLACEHOLDER_SECTIONS: HelpSections = (
    (
        "Help",
        (("", "No help sections were supplied for this window."),),
    ),
)


def _sections_for_footer(footer: tuple[str, ...]) -> HelpSections:
    """Build a minimal default section that surfaces the given footer hints."""
    rows = tuple((item, "") for item in footer) or (
        ("", "No help sections were supplied for this window."),
    )
    return (("Keys", rows),)


def format_help(sections: HelpSections) -> str:
    """Render structured help as plain text.

    Each section starts with its heading, followed by aligned ``key  description``
    rows.  Sections are separated by a blank line.  The trailing newline is
    stripped; empty sections yield an empty string.
    """
    if not sections:
        return ""

    # Align across all sections so the result reads consistently.
    key_width = 0
    for _title, rows in sections:
        for key, _description in rows:
            key_width = max(key_width, len(key))

    lines: list[str] = []
    for index, (title, rows) in enumerate(sections):
        if index:
            lines.append("")
        lines.append(title)
        for key, description in rows:
            if key and description:
                lines.append(f"  {key:<{key_width}}  {description}")
            elif key:
                lines.append(f"  {key}")
            elif description:
                # Paragraph row: indent to the description column when there are
                # keyed rows, otherwise just indent a little.
                indent = "  " + (" " * key_width) + "  " if key_width else "  "
                lines.append(f"{indent}{description}")
            else:
                lines.append("")
    return "\n".join(lines)


def render_help(sections: HelpSections) -> RenderableType:
    """Render structured help as a Rich grid.

    Caller-supplied text is inserted as ``rich.text.Text`` objects so markup
    characters (like ``[``) are never interpreted.
    """
    table = Table.grid(padding=(0, 2), expand=True)
    table.add_column(no_wrap=True, style="bold")
    table.add_column(overflow="fold")
    for title, rows in sections:
        table.add_row(Text(""), Text(title, style="bold"))
        for key, description in rows:
            key_cell = Text(f"  {key}" if key else "")
            table.add_row(key_cell, Text(description))
        table.add_row(Text(""), Text(""))
    return table


class HelpModal(ModalScreen[None]):
    """A scrollable help window, dismissed with Escape, ``q`` or ``?``."""

    BINDINGS: ClassVar[list[Binding | tuple[str, str] | tuple[str, str, str]]] = [
        Binding("escape", "close", "Close", show=True),
        Binding("q", "close", "Close", show=True),
        Binding("question_mark", "close", "Close", show=True),
    ]

    DEFAULT_CSS = """
    HelpModal {
        align: center middle;
    }
    #help-scroll {
        width: 90%;
        max-width: 120;
        height: auto;
        max-height: 85%;
        padding: 1 2;
        border: round $panel;
    }
    #help {
        width: 100%;
        height: auto;
    }
    #help-title {
        width: 90%;
        max-width: 120;
        text-style: bold;
    }
    #help-footer {
        width: 90%;
        max-width: 120;
        color: $text-muted;
    }
    """

    def __init__(
        self,
        sections: HelpSections | None = None,
        *,
        title: str = "",
        footer: tuple[str, ...] | None = None,
    ) -> None:
        super().__init__()
        if sections is None:
            sections = (
                _sections_for_footer(footer)
                if footer is not None
                else _PLACEHOLDER_SECTIONS
            )
        self._sections = sections
        self._title = title

    def compose(self) -> ComposeResult:
        if self._title:
            yield Static(self._title, id="help-title", markup=False)
        with VerticalScroll(id="help-scroll"):
            yield Static(render_help(self._sections), id="help")
        yield Static(_DEFAULT_HINT, id="help-footer", markup=False)

    def on_mount(self) -> None:
        try:
            self.query_one("#help-scroll", VerticalScroll).focus()
        except Exception as exc:
            _log.debug("help scroll widget is not mounted", exc_info=exc)

    def action_close(self) -> None:
        self.dismiss(None)
