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

"""Old dependencies fail before importing either real entry module."""

import importlib
from unittest.mock import Mock

import pytest

import vinsynlib
from kwsed import entry


@pytest.mark.parametrize("command", ["app", "cli"])
def test_rejection_uses_stderr_and_never_imports_target(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    monkeypatch.setattr(vinsynlib, "__version__", "0.7.1")
    load = Mock(side_effect=AssertionError("real entry module imported"))
    monkeypatch.setattr(importlib, "import_module", load)
    assert getattr(entry, command)() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "needs vinsynlib 0.8.0 or newer" in captured.err
    load.assert_not_called()


def test_missing_diagnostic_keeps_install_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(vinsynlib, "__version__")
    problem = entry._diagnose("kwscli")
    assert problem is not None
    assert '"vinsynlib" is not installed' in problem
    assert 'pip install "vinsynlib[ui]>=0.8.0"' in problem
