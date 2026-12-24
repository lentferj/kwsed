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

"""Tests for safe archive staging and provenance materialisation."""

from __future__ import annotations

import gzip
import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from kws.staging import (
    ArchiveError,
    ArchiveLimits,
    decode_archive_provenance,
    encode_archive_provenance,
    is_archive_path,
    materialize_source,
    stage_import_source,
)


def write_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def write_tar_gz(path: Path, members: dict[str, bytes]) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def write_gzip(path: Path, data: bytes) -> Path:
    with gzip.open(path, "wb") as handle:
        handle.write(data)
    return path


def test_single_file_staged_with_absolute_provenance(tmp_path: Path) -> None:
    source = tmp_path / "alpha.syx"
    source.write_bytes(b"hello")
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert staged.root is None
        assert len(staged.files) == 1
        item = staged.files[0]
        assert item.provenance == str(source.resolve())
        assert item.display_path == "alpha.syx"
        assert item.local_path == source.resolve()
        assert item.local_path.read_bytes() == b"hello"
    assert source.exists()


def test_directory_recursive_sorted_and_recursive_false(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "zeta.txt").write_bytes(b"z")
    (root / "alpha.txt").write_bytes(b"a")
    (root / "mid").mkdir()
    (root / "mid" / "beta.txt").write_bytes(b"b")
    (root / "mid" / "aardvark.txt").write_bytes(b"aa")

    with stage_import_source(root) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "alpha.txt",
            "mid/aardvark.txt",
            "mid/beta.txt",
            "zeta.txt",
        ]

    with stage_import_source(root, recursive=False) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "alpha.txt",
            "zeta.txt",
        ]


def test_zip_staging_and_provenance_round_trip(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "bundle.zip",
        {"Folder/one.syx": b"one", "Folder/two.syx": b"two"},
    )
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert staged.root is not None and staged.root.exists()
        assert [item.display_path for item in staged.files] == [
            "bundle.zip!Folder/one.syx",
            "bundle.zip!Folder/two.syx",
        ]
        assert staged.files[0].local_path.read_bytes() == b"one"
        decoded = decode_archive_provenance(staged.files[0].provenance)
        assert decoded is not None
        archive, chain = decoded
        assert archive == source.resolve()
        assert chain == ("Folder/one.syx",)
        assert is_archive_path(staged.files[0].provenance)
        assert not is_archive_path(staged.files[0].local_path)
    # temp root cleaned up after context exit
    assert not staged.root.exists()


def test_targz_and_single_gz_staging(tmp_path: Path) -> None:
    tar_source = write_tar_gz(
        tmp_path / "pack.tar.gz",
        {"inner/alpha.syx": b"aaa", "note.txt": b"note"},
    )
    with stage_import_source(tar_source) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "pack.tar.gz!inner/alpha.syx",
            "pack.tar.gz!note.txt",
        ]
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"aaa",
            b"note",
        ]

    gz_source = write_gzip(tmp_path / "solo.syx.gz", b"solo-data")
    with stage_import_source(gz_source) as staged:
        assert staged.issues == ()
        assert len(staged.files) == 1
        item = staged.files[0]
        assert item.display_path == "solo.syx.gz!solo.syx"
        assert item.local_path.read_bytes() == b"solo-data"
        archive, chain = decode_archive_provenance(item.provenance) or (None, ())
        assert archive == gz_source.resolve()
        assert chain == ("solo.syx",)


def test_nested_zip_to_depth_two_and_depth_limit(tmp_path: Path) -> None:
    inner = tmp_path / "inner.zip"
    write_zip(inner, {"deep/thing.bin": b"deep"})
    outer = tmp_path / "outer.zip"
    outer_bytes = inner.read_bytes()
    with zipfile.ZipFile(outer, "w") as archive:
        archive.writestr("inner.zip", outer_bytes)
        archive.writestr("top.txt", b"top")

    with stage_import_source(outer, limits=ArchiveLimits(max_depth=2)) as staged:
        assert [item.display_path for item in staged.files] == [
            "outer.zip!inner.zip!deep/thing.bin",
            "outer.zip!top.txt",
        ]
        assert staged.issues == ()

    # A rejected archive must not reach a downstream archive-capable reader.
    with stage_import_source(outer, limits=ArchiveLimits(max_depth=1)) as staged:
        displays = [item.display_path for item in staged.files]
        assert displays == ["outer.zip!top.txt"]
        assert any(
            "maximum archive depth" in issue.reason and "inner.zip" in issue.path
            for issue in staged.issues
        )

    with stage_import_source(outer, limits=ArchiveLimits(max_depth=0)) as staged:
        assert staged.files == ()
        assert len(staged.issues) == 1
        assert staged.issues[0].path == "outer.zip"
        assert "maximum archive depth 0" in staged.issues[0].reason


def test_unsafe_zip_member_becomes_issue_and_is_not_written(tmp_path: Path) -> None:
    source = tmp_path / "bad.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("../escape.txt", b"bad")
        archive.writestr("/abs.txt", b"bad2")
        archive.writestr("ok.txt", b"good")
    with stage_import_source(source) as staged:
        assert [item.display_path for item in staged.files] == ["bad.zip!ok.txt"]
        reasons = [issue.reason for issue in staged.issues]
        assert any("traverses outside" in r for r in reasons)
        assert any("absolute member path" in r for r in reasons)
        # nothing escaped into the temp root's parent
        assert not (tmp_path / "escape.txt").exists()
        if staged.root is not None:
            for p in staged.root.rglob("*"):
                # every extracted file stays under root
                assert staged.root in p.resolve().parents or p.resolve() == staged.root


def test_encrypted_and_corrupt_zip_are_issues_not_crashes(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"PK\x03\x04 this is not a real zip")
    with stage_import_source(corrupt) as staged:
        assert staged.files == ()
        assert len(staged.issues) == 1
        assert "corrupt" in staged.issues[0].reason.lower()

    # Encrypted member: craft a zip then flip the encrypted flag bit on the
    # "secret.txt" entry (stdlib zipfile cannot write encrypted members).
    enc = tmp_path / "enc.zip"
    with zipfile.ZipFile(enc, "w") as archive:
        archive.writestr("secret.txt", "hidden")
        archive.writestr("plain.txt", "visible")
    data = bytearray(enc.read_bytes())
    # Flip bit 0 (encrypted) in general-purpose flags for local + central headers.
    # Local header: PK\x03\x04, flags at offset 6 (2 bytes LE).
    # Central header: PK\x01\x02, flags at offset 8 (2 bytes LE).
    needle = b"secret.txt"
    pos = 0
    patched = 0
    while True:
        idx = data.find(needle, pos)
        if idx == -1:
            break
        # locate the nearest preceding header signature
        # central header name starts at idx, flags at idx-10? easier scan back
        # Find local header
        lh = data.rfind(b"PK\x03\x04", 0, idx)
        if lh != -1 and lh + 30 + len(needle) >= idx:
            data[lh + 6] |= 0x01
            patched += 1
        ch = data.rfind(b"PK\x01\x02", 0, idx)
        if ch != -1:
            data[ch + 8] |= 0x01
            patched += 1
        pos = idx + 1
    assert patched >= 2
    enc.write_bytes(bytes(data))
    with stage_import_source(enc) as staged:
        assert [item.display_path for item in staged.files] == ["enc.zip!plain.txt"]
        assert any("encrypted" in issue.reason for issue in staged.issues)


def test_rar_recognised_as_unsupported_without_opening(tmp_path: Path) -> None:
    # Suffix-based RAR: content is not a real RAR, but it must not be opened.
    rar = tmp_path / "bundle.rar"
    rar.write_bytes(b"not really a rar payload")
    with stage_import_source(rar) as staged:
        assert staged.files == ()
        assert len(staged.issues) == 1
        issue = staged.issues[0]
        assert issue.unsupported_archive is True
        assert "RAR" in issue.reason

    # Magic-based RAR (wrong suffix) also recognised.
    rar_magic = tmp_path / "bundle.bin"
    rar_magic.write_bytes(b"Rar!\x1a\x07" + b"garbage")
    with stage_import_source(rar_magic) as staged:
        assert staged.files == ()
        assert len(staged.issues) == 1
        assert staged.issues[0].unsupported_archive is True


def test_unknown_suffix_plain_file_is_staged(tmp_path: Path) -> None:
    # Plain content is never judged here; an unknown suffix is just a file.
    source = tmp_path / "notes.dat"
    source.write_bytes(b"data")
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert len(staged.files) == 1
        assert staged.files[0].display_path == "notes.dat"
        assert staged.files[0].local_path.read_bytes() == b"data"


def test_size_and_count_limits_produce_issues(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "many.zip",
        {
            "a.txt": b"aaaaa",
            "b.txt": b"bbbbb",
            "c.txt": b"ccccc",
        },
    )
    # member count limit
    with stage_import_source(source, limits=ArchiveLimits(max_members=2)) as staged:
        assert len(staged.files) == 2
        assert any("maximum member count" in issue.reason for issue in staged.issues)

    # per-member size limit
    with stage_import_source(
        source, limits=ArchiveLimits(max_member_bytes=3)
    ) as staged:
        assert staged.files == ()
        assert len(staged.issues) == 3
        assert all("member" in issue.reason.lower() for issue in staged.issues)

    # total size limit
    with stage_import_source(source, limits=ArchiveLimits(max_total_bytes=8)) as staged:
        # first member (5 bytes) fits, second pushes total over 8
        assert len(staged.files) == 1
        assert any("total" in issue.reason.lower() for issue in staged.issues)


def test_materialize_source_reextracts_chain_and_cleans_up(tmp_path: Path) -> None:
    # Build outer.zip containing Disk1/a.syx (the example from the task).
    inner = write_zip(tmp_path / "inner.zip", {"Disk1/a.syx": b"payload"})
    # Also test a nested chain: outer.zip -> inner.zip -> Disk1/a.syx
    outer = tmp_path / "outer.zip"
    with zipfile.ZipFile(outer, "w") as archive:
        archive.writestr("inner.zip", inner.read_bytes())

    with stage_import_source(outer, limits=ArchiveLimits(max_depth=2)) as staged:
        assert len(staged.files) == 1
        item = staged.files[0]
        assert item.display_path == "outer.zip!inner.zip!Disk1/a.syx"
        provenance = item.provenance
        # local path works while staged
        assert item.local_path.read_bytes() == b"payload"

    # After staging context exit, materialize from durable provenance.
    with materialize_source(provenance, limits=ArchiveLimits(max_depth=2)) as local:
        assert local.is_file()
        assert local.read_bytes() == b"payload"
        # layout preserved: the yielded member sits under Disk1/
        assert local.name == "a.syx"
        assert local.parent.name == "Disk1"
        temp_root = local.parents[2]  # level dir / extract root / temp root
    # temp dir cleaned up after materialize context exit
    assert not temp_root.exists()


def test_materialize_plain_missing_raises(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope.syx")
    with pytest.raises(ArchiveError), materialize_source(missing):
        pass


def test_encode_decode_archive_provenance_round_trip(tmp_path: Path) -> None:
    archive = tmp_path / "pack.zip"
    members = ("Disk1/a.syx", "Disk2/b.syx")
    encoded = encode_archive_provenance(archive, members)
    assert encoded.startswith("archive-v1:")
    decoded = decode_archive_provenance(encoded)
    assert decoded == (archive, members)
    assert decode_archive_provenance("not-a-provenance") is None
    assert decode_archive_provenance("archive-v1:{broken") is None
