# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  kwsed contributors
#
# This file is part of kwsed.
#
# kwsed is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software
# Foundation, either version 2 of the License, or (at your option) any later
# version.

"""The reusable contextual help modal and its plain-text renderer."""

from __future__ import annotations

import io

import pytest
from rich.console import Console
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from kwsed.helpmodal import HelpModal, format_help, render_help


class _Host(App[None]):
    """Minimal host app for pushing the modal."""

    def compose(self) -> ComposeResult:
        yield Static("host")


def _render_to_text(renderable: object) -> str:
    """Render a Rich renderable to plain text for assertions."""
    output = io.StringIO()
    console = Console(file=output, force_terminal=False, width=100)
    console.print(renderable)
    return output.getvalue()


def _static_content(static: Static) -> object:
    """Return a Static's content across Textual versions."""
    for attr in ("renderable", "content", "_Static__content"):
        if hasattr(static, attr):
            return getattr(static, attr)
    raise AssertionError("cannot read Static content")


def _sample_sections() -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
    return (
        (
            "Navigation",
            (
                ("up / down", "move the cursor"),
                ("enter", "open the selected item"),
            ),
        ),
        (
            "Actions",
            (("q", "quit the window"),),
        ),
    )


def test_format_help_renders_headings_keys_and_descriptions_aligned() -> None:
    text = format_help(_sample_sections())
    assert "Navigation" in text
    assert "Actions" in text
    assert "up / down" in text
    assert "move the cursor" in text
    assert "quit the window" in text
    # Keys are aligned globally: "enter" is padded to the width of "up / down".
    lines = text.splitlines()
    nav_up = next(line for line in lines if "up / down" in line)
    nav_enter = next(line for line in lines if line.strip().startswith("enter"))
    # Both descriptions start at the same column.
    assert nav_up.index("move the cursor") == nav_enter.index("open the selected item")
    # Sections separated by a blank line.
    assert "" in lines
    # Trailing newline is stripped.
    assert not text.endswith("\n")


def test_format_help_empty_sections_returns_empty_string() -> None:
    assert format_help(()) == ""


def test_render_help_contains_markup_like_brackets_safely() -> None:
    sections = (
        (
            "Labels [special]",
            (("[x]", "toggle [thing] on/off"),),
        ),
    )
    # Rendering must not raise on markup-like characters.
    rendered = _render_to_text(render_help(sections))
    assert "Labels [special]" in rendered
    assert "[x]" in rendered
    assert "toggle [thing] on/off" in rendered


@pytest.mark.asyncio
async def test_helpmodal_shows_title_and_section_content() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        screen = HelpModal(_sample_sections(), title="Window Help")
        app.push_screen(screen)
        await pilot.pause()

        assert isinstance(app.screen, HelpModal)
        title = app.screen.query_one("#help-title", Static)
        assert str(_static_content(title)) == "Window Help"

        help_static = app.screen.query_one("#help", Static)
        rendered = _render_to_text(_static_content(help_static))
        assert "Navigation" in rendered
        assert "up / down" in rendered
        assert "move the cursor" in rendered
        assert "Actions" in rendered


@pytest.mark.asyncio
async def test_helpmodal_escape_dismisses() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        app.push_screen(HelpModal(_sample_sections(), title="T"))
        await pilot.pause()
        assert isinstance(app.screen, HelpModal)
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, HelpModal)


@pytest.mark.asyncio
async def test_helpmodal_q_dismisses() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        app.push_screen(HelpModal(_sample_sections(), title="T"))
        await pilot.pause()
        assert isinstance(app.screen, HelpModal)
        await pilot.press("q")
        await pilot.pause()
        assert not isinstance(app.screen, HelpModal)


@pytest.mark.asyncio
async def test_helpmodal_question_mark_dismisses() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        app.push_screen(HelpModal(_sample_sections(), title="T"))
        await pilot.pause()
        assert isinstance(app.screen, HelpModal)
        await pilot.press("question_mark")
        await pilot.pause()
        assert not isinstance(app.screen, HelpModal)


@pytest.mark.asyncio
async def test_helpmodal_default_sections_none_with_footer() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        app.push_screen(HelpModal(None, footer=("alpha", "beta")))
        await pilot.pause()

        assert isinstance(app.screen, HelpModal)
        help_static = app.screen.query_one("#help", Static)
        rendered = _render_to_text(_static_content(help_static))
        assert "alpha" in rendered
        assert "beta" in rendered

        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, HelpModal)


@pytest.mark.asyncio
async def test_helpmodal_default_sections_none_without_footer() -> None:
    app = _Host()
    async with app.run_test() as pilot:
        app.push_screen(HelpModal(None))
        await pilot.pause()

        assert isinstance(app.screen, HelpModal)
        help_static = app.screen.query_one("#help", Static)
        rendered = _render_to_text(_static_content(help_static))
        assert "No help sections were supplied" in rendered


@pytest.mark.asyncio
async def test_helpmodal_many_rows_has_scroll_and_dismisses() -> None:
    rows = tuple((f"key-{i}", f"description for row {i}") for i in range(60))
    sections = (("Long section", rows),)
    app = _Host()
    async with app.run_test() as pilot:
        screen = HelpModal(sections, title="Many")
        app.push_screen(screen)
        await pilot.pause()

        assert isinstance(app.screen, HelpModal)
        # The content lives inside a VerticalScroll.
        scroll = app.screen.query_one("#help-scroll", VerticalScroll)
        assert scroll is not None

        # Dismisses fine after showing many rows.
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, HelpModal)
