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

"""The minimum matches the actual shared UI API used."""

import tomllib
from pathlib import Path

import pytest

import vinsynlib
from kwsed import entry


def test_manifest_and_runtime_floor_agree() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    assert "vinsynlib[ui]>=0.8.0" in project["dependencies"]
    assert entry.MINIMUM == (0, 8, 0)
    assert entry.SOURCE == "vinsynlib[ui]>=0.8.0"


@pytest.mark.parametrize(
    "version,accepted", [("0.7.1", False), ("0.8.0", True), ("0.9.1", True)]
)
def test_versions_are_diagnosed(
    monkeypatch: pytest.MonkeyPatch, version: str, accepted: bool
) -> None:
    monkeypatch.setattr(vinsynlib, "__version__", version)
    problem = entry._diagnose("kwsed")
    if accepted:
        assert problem is None
    else:
        assert problem is not None
        assert "needs vinsynlib 0.8.0 or newer" in problem
        assert "0.7.1 is installed" in problem
        assert 'pip install --upgrade "vinsynlib[ui]>=0.8.0"' in problem
