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

"""No trace of the old staging copy remains; the shared one is wired right."""

from __future__ import annotations

from pathlib import Path

from kwsed import ingest_sources
from vinsynlib import staging

ROOT = Path(__file__).resolve().parents[1]


def test_no_python_file_imports_the_old_module() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for folder in ("kws", "kwsed", "tests", "tools", "quality")
        for path in (ROOT / folder).rglob("*.py")
        if not path.name.startswith("test_v07_")
        and (
            "kws.staging" in path.read_text(encoding="utf-8")
            or "from kws import staging" in path.read_text(encoding="utf-8")
        )
    ]
    assert offenders == []


def test_the_old_staging_tests_left_with_the_module() -> None:
    assert not (ROOT / "tests" / "test_staging.py").exists()


def test_grouping_uses_the_shared_import_file() -> None:
    assert vars(ingest_sources)["ImportFile"] is staging.ImportFile


def test_the_resolution_notes_name_the_shared_module() -> None:
    text = (ROOT / "docs" / "RESOLUTION_NOTES.md").read_text(encoding="utf-8")
    assert "### Archive/directory staging (`vinsynlib.staging`)" in text
    assert "### Archive/directory staging (`kws/staging.py`)" not in text
    assert '`temp_prefix="kwsed-stage-"`' in text
