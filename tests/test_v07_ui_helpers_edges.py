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

"""Edges of the shared UI helpers: delegation, exports, no copies left."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest

from kwsed import statusline
from vinsynlib.ui import status as shared

ROOT = Path(__file__).resolve().parents[1]


def test_the_shared_classifier_does_the_work(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def spy(text: str, **kwargs: Any) -> str:
        calls.append({"text": text, **kwargs})
        return "attention"

    monkeypatch.setattr(shared, "status_class", spy)
    assert statusline.status_class("hello", refused=True) == "attention"
    assert calls == [
        {
            "text": "hello",
            "refused": True,
            "attention": False,
            "warning_words": statusline.WARNING_WORDS,
        }
    ]


def test_exports_and_no_copied_word_lists() -> None:
    assert statusline.__all__ == [
        "ATTENTION_WORDS",
        "KWSED_WARNING_WORDS",
        "WARNING_WORDS",
        "status_class",
    ]
    source = inspect.getsource(statusline)
    assert '"connecting"' not in source
    assert '"offline"' not in source


def test_no_python_file_imports_the_deleted_modules() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for folder in ("kws", "kwsed", "tests", "tools", "quality")
        for path in (ROOT / folder).rglob("*.py")
        if not path.name.startswith("test_v07_")
        and any(
            name in path.read_text(encoding="utf-8")
            for name in ("kwsed.busy", "kwsed.helpmodal", "from kwsed import busy")
        )
    ]
    assert offenders == []


def test_shared_words_now_apply() -> None:
    assert statusline.status_class("archive member truncated") == "refused"
    assert statusline.status_class("staging the bank") == "attention"
    assert statusline.status_class("import refused: reading") == "refused"
    assert statusline.status_class("ready") == ""
