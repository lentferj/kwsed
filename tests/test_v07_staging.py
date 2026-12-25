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

"""vinsynlib 0.7.0: archive and folder staging is the shared module."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path
from typing import Any

import pytest

from kws.syxdb import SyxLibrary
from kwsed import libraryingest
from tests.test_libraryingest import _patch_only_syx
from vinsynlib import staging

ROOT = Path(__file__).resolve().parents[1]


def test_the_project_copy_of_staging_is_gone() -> None:
    assert not (ROOT / "kws" / "staging.py").exists()
    assert vars(libraryingest)["staging"] is staging


def test_an_archive_import_stages_under_the_kwsed_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "pack.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("bank.syx", _patch_only_syx(patch_name="Quartz Mist"))
    seen: list[dict[str, Any]] = []
    original = staging.stage_import_source

    def recording(source: Any, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return original(source, **kwargs)

    monkeypatch.setattr(staging, "stage_import_source", recording)
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        summary = libraryingest.import_path(str(archive), library)
        rows = library.list_records(kind="patch")
    assert summary.imported == 35
    assert [kwargs.get("temp_prefix") for kwargs in seen] == ["kwsed-stage-"]
    assert rows[0].source_path.startswith("archive-v1:")


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_a_symlinked_folder_is_reported_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "other.syx").write_bytes(_patch_only_syx(patch_name="Far Away"))
    source = tmp_path / "source"
    source.mkdir()
    (source / "bank.syx").write_bytes(_patch_only_syx(patch_name="Near Here"))
    (source / "linked").symlink_to(outside, target_is_directory=True)
    with SyxLibrary(str(tmp_path / "lib.db")) as library:
        summary = libraryingest.import_path(str(source), library)
        names = {row.name for row in library.list_records(kind="patch")}
    assert names == {"Near Here"}
    assert any("symlinked directory not followed" in str(i) for i in summary.issues)
