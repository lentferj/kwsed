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
# Archive staging is adapted from tg500ed (tg500/archiveimport.py),
# GPL-2.0-or-later, by tg500ed contributors.

"""Safely stage plain files and archives for a later import.

A source may be a plain file, a directory, or an archive (ZIP, gzip, xz,
tar, tar.gz/tar.xz and the short tar suffixes).  Archives are detected by
both their leading magic bytes and their suffix, may be nested, and are
expanded member by member into a private temporary directory -- never with
an archive member's own path taken on trust.  Absolute member paths,
``..`` components, links and special entries are reported as scan issues
and skipped; member-count, size, total-size and compression-ratio limits
are enforced while streaming, so a lying header cannot grow a member past
them.  RAR data is recognised and reported as unsupported, never opened.

Every staged file carries durable provenance.  A plain file's provenance
is its absolute path.  A file inside an archive is encoded as
``archive-v1:`` followed by a JSON list holding the absolute path of the
outermost archive and then each staged member name from the outside in
(duplicate members carry their ``~n`` staged suffix), so the same string
round-trips through :func:`materialize_source` long after the staging
directory is gone.  Materialisation extracts the whole archive chain
preserving each archive's internal layout, so siblings such as ``Disk1/``
next to ``Disk2/`` resolve relative to the yielded member exactly as they
did inside the archive.

Plain (non-archive) content is never judged here: a file that turns out
to hold no importable records is the ingest caller's problem to report.
Only archive *structure* errors -- corrupt, encrypted, unsafe or
over-limit archives -- become :class:`ScanIssue` entries.
"""

from __future__ import annotations

import bz2
import gzip
import io
import json
import lzma
import os
import re
import stat
import struct
import tarfile
import tempfile
import zipfile
import zlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO, Any, cast

__all__ = [
    "ArchiveError",
    "ArchiveLimits",
    "ImportFile",
    "ScanIssue",
    "StagedImport",
    "decode_archive_provenance",
    "encode_archive_provenance",
    "is_archive_path",
    "materialize_source",
    "stage_import_source",
]

_ARCHIVE_PREFIX = "archive-v1:"

#: Suffixes that mark a filesystem path (or a plain stored path) as an
#: archive file.  RAR is included: it is an archive, just an unsupported
#: one.
_ARCHIVE_SUFFIXES = (
    ".zip",
    ".tar",
    ".tar.gz",
    ".tar.xz",
    ".tgz",
    ".txz",
    ".gz",
    ".xz",
    ".rar",
)

_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_RAR_MAGIC = b"Rar!\x1a\x07"
_GZIP_MAGIC = b"\x1f\x8b"
_XZ_MAGIC = b"\xfd7zXZ\x00"
_BZ2_MAGIC = b"BZh"
_CHUNK_SIZE = 64 * 1024

#: Per-member allowance, in decompressed bytes, for a tar header block,
#: its data padding, and any pax/GNU long-name header belonging to it.
#: Used only to size the bounded tar-stream scan budget (see
#: :func:`_tar_scan_budget`); declared member sizes are checked against
#: the limits themselves, long before this allowance is reached.
_TAR_MEMBER_OVERHEAD = 2048

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:($|[\\/])")
_SEPARATORS = re.compile(r"[/\\]+")

#: Errors the archive readers raise for malformed input.  All of them are
#: turned into a scan issue (while staging) or an :class:`ArchiveError`
#: (while materialising) rather than escaping to the caller.
_CORRUPT_ERRORS: tuple[type[Exception], ...] = (
    EOFError,
    NotImplementedError,
    OSError,
    RuntimeError,
    ValueError,
    lzma.LZMAError,
    struct.error,
    tarfile.TarError,
    zipfile.BadZipFile,
    zlib.error,
)


# --- errors and limits -------------------------------------------------------


class ArchiveError(ValueError):
    """An archive provenance cannot be materialised safely."""


@dataclass(frozen=True)
class ArchiveLimits:
    """Bounds on archive expansion, applied while streaming members out."""

    max_depth: int = 4
    max_members: int = 2000
    max_total_bytes: int = 512 * 1024 * 1024
    max_member_bytes: int = 128 * 1024 * 1024
    max_ratio: float = 1000.0


# --- staged results ----------------------------------------------------------


@dataclass(frozen=True)
class ImportFile:
    """One candidate file produced by staging a source.

    ``provenance`` is the durable string to store: a plain absolute path,
    or an ``archive-v1:`` chain (see :func:`encode_archive_provenance`).
    ``display_path`` joins the scanned source's display name to any
    archive member names with ``!``.  ``local_path`` is where the bytes
    can be read while the staging context is open -- the file itself for
    plain files, the extracted copy for archive members.
    """

    provenance: str
    display_path: str
    local_path: Path


@dataclass(frozen=True)
class ScanIssue:
    """Something found while scanning that could not be staged."""

    path: str
    reason: str
    unsupported_archive: bool = False


@dataclass(frozen=True)
class StagedImport:
    """The outcome of :func:`stage_import_source`.

    ``root`` is the private temporary directory holding extracted
    members, or ``None`` when nothing needed extracting.  It exists only
    while the staging context is open.
    """

    files: tuple[ImportFile, ...]
    issues: tuple[ScanIssue, ...]
    root: Path | None


# --- provenance --------------------------------------------------------------


def encode_archive_provenance(archive: Path, members: Sequence[str]) -> str:
    """Encode an archive-and-member-chain provenance string.

    ``archive`` is the outermost archive's path (callers pass its
    absolute path) and ``members`` are the member names from the outside
    archive inwards to the staged file itself.
    """
    payload = [str(archive), *(str(member) for member in members)]
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return _ARCHIVE_PREFIX + encoded


def decode_archive_provenance(
    text: str,
) -> tuple[Path, tuple[str, ...]] | None:
    """Decode an archive provenance string, or ``None`` if it is not one.

    Plain paths and malformed ``archive-v1:`` strings both decode to
    ``None``; callers that must tell those apart (materialisation does)
    check the prefix themselves.
    """
    if not isinstance(text, str) or not text.startswith(_ARCHIVE_PREFIX):
        return None
    try:
        data = json.loads(text[len(_ARCHIVE_PREFIX) :])
    except ValueError:
        return None
    if not isinstance(data, list) or not data:
        return None
    if not all(isinstance(item, str) for item in data) or not data[0]:
        return None
    return Path(data[0]), tuple(data[1:])


def is_archive_path(path: str | Path) -> bool:
    """Whether ``path`` denotes an archive.

    True for a valid ``archive-v1:`` provenance string, and for a
    filesystem path carrying an archive suffix (``.zip``, ``.tar.gz``,
    ``.rar`` and friends).
    """
    text = str(path)
    if text.startswith(_ARCHIVE_PREFIX):
        return decode_archive_provenance(text) is not None
    return text.lower().endswith(_ARCHIVE_SUFFIXES)


# --- member name safety ------------------------------------------------------


def _member_parts(name: str) -> list[str]:
    """A member name split on either separator, sans empty/dot parts."""
    return [part for part in _SEPARATORS.split(name) if part not in ("", ".")]


def _unsafe_reason(name: str) -> str | None:
    """Why a member name cannot be written under an extraction root."""
    if not name:
        return "empty member name"
    if "\x00" in name:
        return "member name contains a NUL byte"
    if name.startswith(("/", "\\")) or _DRIVE_PREFIX.match(name):
        return f"absolute member path {name!r} is not allowed"
    parts = _member_parts(name)
    if not parts:
        return "empty member name"
    if ".." in parts:
        return f"member path {name!r} traverses outside the archive"
    return None


def _directory_reason(name: str) -> str | None:
    """The unsafe-reason for a directory entry, ignoring ``./`` noise."""
    if not _member_parts(name):
        return None
    return _unsafe_reason(name)


def _member_dest(base: Path, name: str) -> Path:
    """The extraction destination for a member already deemed safe."""
    converted = name.replace("\\", "/")
    parts = [part for part in PurePosixPath(converted).parts if part not in ("", ".")]
    return base.joinpath(*parts) if parts else base


def _unique_dest(dest: Path) -> Path:
    """``dest``, or a ``~n`` sibling when an earlier member took it."""
    if not dest.exists() and not dest.is_symlink():
        return dest
    counter = 2
    while True:
        candidate = dest.with_name(f"{dest.name}~{counter}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        counter += 1


def _without_duplicate_marker(name: str) -> str:
    """``name`` without trailing staging ``~n`` duplicate markers."""
    stripped = name
    while True:
        head, sep, tail = stripped.rpartition("~")
        if not sep or not head or not tail.isdigit():
            return stripped
        stripped = head


def _zip_reject_reason(info: zipfile.ZipInfo) -> str | None:
    """Why a ZIP member must be skipped, beyond a merely unsafe name."""
    reason = _unsafe_reason(info.filename)
    if reason is not None:
        return reason
    file_type = stat.S_IFMT(info.external_attr >> 16)
    if file_type == stat.S_IFLNK:
        return f"symlink member {info.filename!r} is not allowed"
    if file_type == stat.S_IFDIR:
        return f"directory member {info.filename!r} is not a regular file"
    if file_type not in (0, stat.S_IFREG):
        return f"special member {info.filename!r} is not a regular file"
    if info.flag_bits & 0x1:
        return f"encrypted member {info.filename!r} cannot be read"
    return None


def _tar_reject_reason(member: tarfile.TarInfo) -> str | None:
    """Why a tar member must be skipped, beyond a merely unsafe name."""
    reason = _unsafe_reason(member.name)
    if reason is not None:
        return reason
    if member.issym() or member.islnk():
        return f"link member {member.name!r} is not allowed"
    if member.isdev():
        return f"special member {member.name!r} is not a regular file"
    if not member.isfile():
        return f"member {member.name!r} is not a regular file"
    return None


def _tar_skip_reason(
    member: tarfile.TarInfo,
) -> tuple[bool, str | None]:
    """Whether a tar member is skipped outright, and why to report.

    Directories are skipped silently unless their name is unsafe;
    other rejected members carry their reject reason.
    """
    if member.isdir():
        return True, _directory_reason(member.name)
    reason = _tar_reject_reason(member)
    return reason is not None, reason


# --- limits while streaming --------------------------------------------------


@dataclass
class _Budget:
    """Running uncompressed-byte total for one top-level archive."""

    limits: ArchiveLimits
    total: int = 0

    def check_declared(self, size: int, compressed: int | None = None) -> None:
        """Reject a member whose header already breaks a limit."""
        if size > self.limits.max_member_bytes:
            raise ArchiveError(
                f"member size {size} exceeds the "
                f"{self.limits.max_member_bytes}-byte member limit"
            )
        if self.total + size > self.limits.max_total_bytes:
            raise ArchiveError(
                f"member size {size} would exceed the "
                f"{self.limits.max_total_bytes}-byte total limit"
            )
        if compressed and size / compressed > self.limits.max_ratio:
            raise ArchiveError(
                f"compression ratio {size / compressed:.1f} exceeds "
                f"the {self.limits.max_ratio} limit"
            )


def _copy_stream(
    source: IO[bytes],
    dest: IO[bytes],
    budget: _Budget,
    compressed_size: int | None = None,
) -> int:
    """Copy one member out, enforcing the limits on bytes actually read.

    The budget is charged only on success, so a member aborted halfway
    (a lying header, a zip bomb expanding past its declared ratio) never
    consumes the total allowance.
    """
    written = 0
    while chunk := source.read(_CHUNK_SIZE):
        written += len(chunk)
        if written > budget.limits.max_member_bytes:
            raise ArchiveError(
                f"member exceeds the {budget.limits.max_member_bytes}-byte member limit"
            )
        if budget.total + written > budget.limits.max_total_bytes:
            raise ArchiveError(
                f"extraction exceeds the {budget.limits.max_total_bytes}-byte "
                "total limit"
            )
        if compressed_size and written > (compressed_size * budget.limits.max_ratio):
            raise ArchiveError(
                f"compression ratio exceeds the {budget.limits.max_ratio} limit"
            )
        dest.write(chunk)
    budget.total += written
    return written


class _BoundedReader(io.RawIOBase):
    """A decompressed stream that refuses to deliver past a byte budget.

    Tarfile reads headers (including pax/GNU long-name payloads) itself
    before returning a member, so checking declared sizes member by
    member is not enough on its own: this wrapper caps the total number
    of decompressed bytes tarfile can pull through, whatever it is
    reading them for, and raises :class:`ArchiveError` past the cap.
    """

    def __init__(self, source: IO[bytes], budget: int) -> None:
        super().__init__()
        self._source = source
        self._budget = budget
        self._seen = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int | None = -1) -> bytes:
        if self.closed:
            return b""
        if size is None or size < 0:
            data = self._source.read()
        else:
            data = self._source.read(size)
        self._seen += len(data)
        if self._seen > self._budget:
            raise ArchiveError(
                f"decompressed tar stream exceeds the {self._budget}-byte scan limit"
            )
        return data

    def readinto(self, buffer: Any) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if self.closed:
            return
        try:
            self._source.close()
        finally:
            super().close()


class _PrefixedReader(io.RawIOBase):
    """``prefix`` bytes followed by the rest of ``source``.

    Streaming tar extraction peeks at the first bytes of a member to
    decide whether it passes the extension filter.  The peeked bytes
    must not be lost when the member is then extracted, and a stream
    cannot seek back to re-read them, so they are replayed first.
    """

    def __init__(self, prefix: bytes, source: IO[bytes]) -> None:
        super().__init__()
        self._prefix = io.BytesIO(prefix)
        self._source = source

    def readable(self) -> bool:
        return True

    def read(self, size: int | None = -1) -> bytes:
        if self.closed:
            return b""
        if size is None or size < 0:
            return self._prefix.read() + self._source.read()
        data = self._prefix.read(size)
        if len(data) < size:
            data += self._source.read(size - len(data))
        return data

    def readinto(self, buffer: Any) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


def _tar_scan_budget(compressed_size: int, limits: ArchiveLimits) -> int:
    """Decompressed-byte budget for scanning one tar stream.

    The budget has to cover every byte a legitimate, within-limits tar
    could make the scanner read: member data (bounded both by
    ``max_total_bytes`` and by ``max_ratio`` times the archive's own
    size, since tar has no per-member compressed size) plus header,
    padding and end-of-archive blocks.  Taking the smaller of the two
    bounds keeps a tiny compressed input from buying a large scan:
    a stream whose declared members already break the ratio is
    rejected from its headers, and this budget is the backstop for
    bytes tarfile consumes internally (headers it parses itself,
    bodies it skips over) before any declared size is even seen.
    """
    member_allowance = (max(limits.max_members, 0) + 1) * _TAR_MEMBER_OVERHEAD
    overhead = tarfile.RECORDSIZE + member_allowance
    by_total = limits.max_total_bytes + overhead
    if compressed_size > 0:
        by_ratio = int(compressed_size * limits.max_ratio) + overhead
        return min(by_total, by_ratio)
    return by_total


def _guard_tar_member(
    member: tarfile.TarInfo,
    declared_total: int,
    compressed_size: int,
    limits: ArchiveLimits,
) -> int:
    """Reject a tar member from its header, before its body is read.

    Returns the running sum of regular-member sizes including this
    member.  Raising here -- as soon as a header is seen, before
    tarfile is asked to skip over or extract the body -- is what
    keeps a tiny compressed stream declaring a huge member from
    forcing a full decompression just to be rejected.
    """
    if member.isfile():
        declared_total += member.size
    if (
        compressed_size
        and member.isfile()
        and declared_total / compressed_size > limits.max_ratio
    ):
        raise ArchiveError(
            f"compression ratio "
            f"{declared_total / compressed_size:.1f} exceeds "
            f"the {limits.max_ratio} limit"
        )
    if member.size > limits.max_total_bytes:
        raise ArchiveError(
            f"member size {member.size} would exceed the "
            f"{limits.max_total_bytes}-byte total limit"
        )
    return declared_total


# --- archive detection -------------------------------------------------------


def _is_ustar(header: bytes) -> bool:
    return len(header) >= 262 and header[257:262] == b"ustar"


def _magic_compression_kind(name: str, header: bytes) -> str | None:
    """Kind from gzip/xz magic, honouring composite tar suffixes."""
    lower = name.lower()
    if header.startswith(_GZIP_MAGIC):
        return "tar" if lower.endswith((".tar.gz", ".tgz")) else "gzip"
    if header.startswith(_XZ_MAGIC):
        return "tar" if lower.endswith((".tar.xz", ".txz")) else "xz"
    return None


def _suffix_kind(name: str) -> str | None:
    """Kind from the file name alone, when the magic says nothing."""
    lower = name.lower()
    if lower.endswith(".rar"):
        return "rar"
    if lower.endswith((".tar.gz", ".tar.xz", ".tgz", ".txz", ".tar")):
        return "tar"
    if lower.endswith(".zip"):
        return "zip"
    if lower.endswith(".gz"):
        return "gzip"
    if lower.endswith(".xz"):
        return "xz"
    return None


def _detect_kind(name: str, header: bytes) -> str | None:
    """Classify a file as ``zip``/``tar``/``gzip``/``xz``/``rar``/plain.

    Unambiguous magic (ZIP, RAR, a tar ``ustar`` field) wins over the
    suffix; gzip/xz magic keeps a composite tar suffix meaningful; the
    suffix decides only when the leading bytes are silent.
    """
    if header.startswith(_RAR_MAGIC):
        return "rar"
    if header.startswith(_ZIP_MAGICS):
        return "zip"
    if _is_ustar(header):
        return "tar"
    kind = _magic_compression_kind(name, header)
    if kind is not None:
        return kind
    return _suffix_kind(name)


def _read_header(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(512)


def _is_compressed_tar(path: Path, limits: ArchiveLimits | None = None) -> bool:
    """Whether a gzip/xz file decompresses to a tar with any members.

    Only the first member's header is read: opening the bounded
    stream already parses it (a huge first member is reported from
    that header alone, without touching its body), so detection
    never decompresses past the first record.  Requiring a member
    keeps a compressed run of zero bytes -- which a tar reader
    reports as an empty tar -- on the single-file side, where
    :func:`_copy_stream` bounds it instead.
    """
    try:
        with _open_tar_stream(
            path, limits if limits is not None else ArchiveLimits()
        ) as archive:
            return archive.next() is not None
    except _CORRUPT_ERRORS:
        return False


def _kind_of_file(path: Path, limits: ArchiveLimits | None = None) -> str | None:
    """The archive kind of a file on disk, resolving gzip/xz-of-tar."""
    try:
        header = _read_header(path)
    except OSError as exc:
        raise ArchiveError(f"cannot read {path}: {exc}") from exc
    kind = _detect_kind(path.name, header)
    if kind in ("gzip", "xz") and _is_compressed_tar(
        path, limits if limits is not None else ArchiveLimits()
    ):
        return "tar"
    return kind


def _derived_member_name(archive_name: str) -> str:
    """A single-file gzip/xz member's name: the archive name stripped."""
    name = _without_duplicate_marker(Path(archive_name).name)
    lower = name.lower()
    if lower.endswith((".gz", ".xz")):
        name = name[:-3]
    if name in ("", ".", ".."):
        return "decompressed"
    return name


# --- low-level extraction (shared by staging and materialising) -------------


def _open_zip(path: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except _CORRUPT_ERRORS as exc:
        raise ArchiveError(f"corrupt zip archive {path}: {exc}") from exc


def _decompressed_tar_stream(path: Path) -> IO[bytes]:
    """The tar bytes of ``path``, decompressed (plain tar as-is).

    Chosen by leading magic, mirroring tarfile's transparent
    detection, so a misnamed archive is still read the way its
    bytes dictate.  Callers own the returned stream.
    """
    header = _read_header(path)
    if header.startswith(_GZIP_MAGIC):
        return cast(IO[bytes], gzip.open(path, "rb"))
    if header.startswith(_XZ_MAGIC):
        return cast(IO[bytes], lzma.open(path, "rb"))
    if header.startswith(_BZ2_MAGIC):
        return cast(IO[bytes], bz2.open(path, "rb"))
    return path.open("rb")


@contextmanager
def _open_tar_stream(path: Path, limits: ArchiveLimits) -> Iterator[tarfile.TarFile]:
    """A tar opened for one bounded, sequential pass over its members.

    The decompressed bytes are capped by :func:`_tar_scan_budget`;
    members are then examined one header at a time by the caller
    (see :func:`_guard_tar_member`), so a member whose header breaks
    a limit is rejected before its body is ever decompressed --
    there is no ``getmembers()``-style full scan of the stream.
    """
    try:
        compressed_size = path.stat().st_size
    except OSError as exc:
        raise ArchiveError(f"cannot stat {path}: {exc}") from exc
    bounded: _BoundedReader | None = None
    try:
        bounded = _BoundedReader(
            _decompressed_tar_stream(path),
            _tar_scan_budget(compressed_size, limits),
        )
        with tarfile.open(fileobj=bounded, mode="r|") as archive:
            yield archive
    except ArchiveError:
        raise
    except _CORRUPT_ERRORS as exc:
        raise ArchiveError(f"corrupt tar archive {path}: {exc}") from exc
    finally:
        if bounded is not None:
            bounded.close()


def _extract_zip_member(
    budget: _Budget, archive: zipfile.ZipFile, info: zipfile.ZipInfo, dest: Path
) -> None:
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info, "r") as source, dest.open("wb") as out:
            _copy_stream(source, out, budget, info.compress_size)
    except ArchiveError:
        raise
    except _CORRUPT_ERRORS as exc:
        raise ArchiveError(
            f"corrupt or encrypted zip member {info.filename!r}: {exc}"
        ) from exc


def _close_member_source(source: IO[bytes] | None) -> None:
    if source is not None:
        source.close()


def _extract_tar_member(
    budget: _Budget,
    source: IO[bytes] | None,
    member: tarfile.TarInfo,
    dest: Path,
    prefix: bytes = b"",
) -> None:
    """Extract the stream's current member from its open ``source``.

    A streaming tar cannot re-open a member it has moved past (and
    one whose first bytes were peeked at for the extension filter
    cannot be re-read at all), so the caller hands over the member's
    file object -- plus any peeked prefix -- instead of the archive.
    The caller owns closing ``source``.
    """
    try:
        if source is None:
            raise ArchiveError(f"tar member {member.name!r} has no readable data")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as out:
            _copy_stream(
                cast(IO[bytes], _PrefixedReader(prefix, source)) if prefix else source,
                out,
                budget,
            )
    except ArchiveError:
        raise
    except _CORRUPT_ERRORS as exc:
        raise ArchiveError(f"corrupt tar member {member.name!r}: {exc}") from exc


def _extract_single_file(path: Path, dest: Path, budget: _Budget) -> None:
    """Decompress a single-file gzip/xz archive to ``dest``."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        kind = _detect_kind(path.name, _read_header(path))
        if kind not in ("gzip", "xz"):
            raise ArchiveError(f"{path} is not a gzip or xz archive")
        with (
            (
                gzip.open(path, "rb") if kind == "gzip" else lzma.open(path, "rb")
            ) as source,
            dest.open("wb") as out,
        ):
            _copy_stream(cast(IO[bytes], source), out, budget, path.stat().st_size)
    except ArchiveError:
        raise
    except _CORRUPT_ERRORS as exc:
        raise ArchiveError(f"corrupt compressed file {path}: {exc}") from exc


# --- staging -----------------------------------------------------------------


def _normalize_extensions(
    extensions: Sequence[str] | None,
) -> frozenset[str] | None:
    """Lower-case dotted suffixes, or ``None`` for no filtering."""
    if extensions is None:
        return None
    normalized: set[str] = set()
    for extension in extensions:
        text = extension.strip().lower()
        if not text:
            continue
        normalized.add(text if text.startswith(".") else f".{text}")
    return frozenset(normalized)


def _has_allowed_suffix(name: str, extensions: frozenset[str]) -> bool:
    """Whether ``name`` ends in one of ``extensions`` (case-insensitive)."""
    if not extensions:
        return False
    return name.lower().endswith(tuple(extensions))


def _is_archive_name(name: str) -> bool:
    """Whether ``name`` alone marks its bearer as an archive."""
    return _suffix_kind(name) is not None


def _directory_candidate_included(ctx: _ScanContext, entry: Path) -> bool:
    """Whether a directory entry passes the extension filter.

    Archives by suffix or by leading magic are always let through (they
    are expanded, and their own members filtered in turn); other files
    need an allowed suffix.  ``ctx.extensions is None`` lets all through.
    """
    if ctx.extensions is None:
        return True
    if _is_archive_name(entry.name):
        return True
    if _has_allowed_suffix(entry.name, ctx.extensions):
        return True
    try:
        header = _read_header(entry)
    except OSError:
        return False
    return _detect_kind(entry.name, header) is not None


def _zip_member_included(
    ctx: _ScanContext, archive: zipfile.ZipFile, info: zipfile.ZipInfo
) -> bool:
    """Whether a ZIP member passes the filter, without extracting it.

    An archive suffix, an allowed suffix, or archive magic in the first
    decompressed bytes lets a member through; anything else is skipped
    before extraction.
    """
    if ctx.extensions is None:
        return True
    if _is_archive_name(info.filename):
        return True
    if _has_allowed_suffix(info.filename, ctx.extensions):
        return True
    try:
        with archive.open(info, "r") as source:
            header = source.read(512)
    except _CORRUPT_ERRORS:
        return False
    return _detect_kind(info.filename, header) is not None


def _tar_member_filter(
    ctx: _ScanContext, source: IO[bytes] | None, member: tarfile.TarInfo
) -> tuple[bool, bytes]:
    """Whether a tar member passes the filter, and any peeked prefix.

    Peeking consumes the member's first bytes from the stream, so
    they are handed back for :class:`_PrefixedReader` to replay when
    the member is extracted; a declined member is simply skipped.
    """
    if ctx.extensions is None:
        return True, b""
    if _is_archive_name(member.name):
        return True, b""
    if _has_allowed_suffix(member.name, ctx.extensions):
        return True, b""
    if source is None:
        return False, b""
    try:
        header = source.read(512)
    except _CORRUPT_ERRORS:
        return False, b""
    return _detect_kind(member.name, header) is not None, header


def _single_member_is_archive(path: Path, member: str) -> bool:
    """Whether a gzip/xz file decompresses to an archive (peek only)."""
    try:
        kind = _detect_kind(path.name, _read_header(path))
        if kind not in ("gzip", "xz"):
            return False
        opener = gzip.open if kind == "gzip" else lzma.open
        with opener(path, "rb") as source:
            header = source.read(512)
    except _CORRUPT_ERRORS:
        return False
    return _detect_kind(member, header) is not None


@dataclass
class _ScanContext:
    """Mutable state for one :func:`stage_import_source` call."""

    limits: ArchiveLimits
    extensions: frozenset[str] | None = None
    budget: _Budget = field(init=False)
    files: list[ImportFile] = field(default_factory=list)
    issues: list[ScanIssue] = field(default_factory=list)
    _temp: tempfile.TemporaryDirectory[str] | None = field(
        default=None, init=False, repr=False
    )
    _counter: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        self.budget = _Budget(self.limits)

    @property
    def root(self) -> Path | None:
        """The extraction root, once anything has been extracted."""
        return Path(self._temp.name) if self._temp is not None else None

    def fail(self, path: str, reason: str, *, unsupported: bool = False) -> None:
        self.issues.append(
            ScanIssue(path=path, reason=reason, unsupported_archive=unsupported)
        )

    def new_extract_dir(self) -> Path:
        """A fresh private directory for one archive's members."""
        if self._temp is None:
            self._temp = tempfile.TemporaryDirectory(prefix="kwsed-stage-")
        self._counter += 1
        directory = Path(self._temp.name) / f"extract-{self._counter:04d}"
        directory.mkdir(parents=True)
        return directory

    def cleanup(self) -> None:
        if self._temp is not None:
            self._temp.cleanup()
            self._temp = None


def _chain_prefix(chain: tuple[str, ...], path: Path) -> tuple[str, ...]:
    """The provenance chain a member of ``path`` extends."""
    return chain if chain else (str(path.absolute()),)


def _append_file(
    ctx: _ScanContext, path: Path, display: str, chain: tuple[str, ...]
) -> None:
    if chain:
        provenance = encode_archive_provenance(Path(chain[0]), chain[1:])
        local_path = path
    else:
        provenance = str(path.absolute())
        local_path = path.absolute()
    ctx.files.append(
        ImportFile(provenance=provenance, display_path=display, local_path=local_path)
    )


def _process_file(
    ctx: _ScanContext,
    path: Path,
    display: str,
    chain: tuple[str, ...],
    depth: int,
    *,
    force_include: bool = False,
) -> None:
    """Stage one file, expanding it first if it is a known archive.

    ``depth`` counts the archives already expanded to reach this file,
    so expanding this file itself would be level ``depth + 1``.  Past
    ``max_depth`` the archive is rejected and the depth excess is reported;
    it must not be handed to an archive-capable downstream reader.

    With an extension filter active a plain (non-archive) file whose
    name -- the provenance chain's last element for an archive member,
    the file name otherwise -- lacks an allowed suffix is dropped
    silently, unless ``force_include`` marks it as the explicit single
    file the user chose.  Archive-detected files are expanded whatever
    their name, so their members are filtered by the expansion itself.
    """
    try:
        kind = _kind_of_file(path, ctx.limits)
        if kind == "rar":
            ctx.fail(
                display,
                "RAR archives are not supported and were not extracted",
                unsupported=True,
            )
            return
        if kind is None:
            if (
                not force_include
                and ctx.extensions is not None
                and not _has_allowed_suffix(
                    _without_duplicate_marker(chain[-1] if chain else path.name),
                    ctx.extensions,
                )
            ):
                return
            _append_file(ctx, path, display, chain)
            return
        if depth + 1 > ctx.limits.max_depth:
            ctx.fail(
                display,
                f"maximum archive depth {ctx.limits.max_depth} exceeded",
            )
            return
        if not chain:
            # A fresh budget per top-level archive: a directory of many
            # archives is not one expansion, while nested archives below
            # (chain non-empty) keep sharing this top-level budget.
            ctx.budget = _Budget(ctx.limits)
        if kind == "zip":
            _expand_zip(ctx, path, display, chain, depth)
        elif kind == "tar":
            _expand_tar(ctx, path, display, chain, depth)
        else:
            _expand_single(
                ctx, path, display, chain, depth, force_include=force_include
            )
    except ArchiveError as exc:
        ctx.fail(display, str(exc))


def _expand_zip(
    ctx: _ScanContext,
    path: Path,
    display: str,
    chain: tuple[str, ...],
    depth: int,
) -> None:
    prefix = _chain_prefix(chain, path)
    with _open_zip(path) as archive:
        extract_dir = ctx.new_extract_dir()
        count = 0
        for info in archive.infolist():
            member_display = f"{display}!{info.filename}"
            if info.is_dir():
                reason = _directory_reason(info.filename)
                if reason is not None:
                    ctx.fail(member_display, reason)
                continue
            reason = _zip_reject_reason(info)
            if reason is not None:
                ctx.fail(member_display, reason)
                continue
            if not _zip_member_included(ctx, archive, info):
                continue
            count += 1
            if count > ctx.limits.max_members:
                ctx.fail(
                    member_display,
                    f"maximum member count {ctx.limits.max_members} exceeded",
                )
                break
            try:
                ctx.budget.check_declared(info.file_size, info.compress_size)
            except ArchiveError as exc:
                ctx.fail(member_display, str(exc))
                continue
            dest = _unique_dest(_member_dest(extract_dir, info.filename))
            try:
                _extract_zip_member(ctx.budget, archive, info, dest)
            except ArchiveError as exc:
                _remove_file(dest)
                ctx.fail(member_display, str(exc))
                continue
            staged_name = dest.relative_to(extract_dir).as_posix()
            _process_file(ctx, dest, member_display, (*prefix, staged_name), depth + 1)


def _expand_tar(
    ctx: _ScanContext,
    path: Path,
    display: str,
    chain: tuple[str, ...],
    depth: int,
) -> None:
    prefix = _chain_prefix(chain, path)
    try:
        compressed_size = path.stat().st_size
    except OSError as exc:
        raise ArchiveError(f"cannot stat {path}: {exc}") from exc
    declared_total = 0
    scanned = 0
    with _open_tar_stream(path, ctx.limits) as archive:
        extract_dir = ctx.new_extract_dir()
        for member in archive:
            member_display = f"{display}!{member.name}"
            scanned += 1
            declared_total = _guard_tar_member(
                member, declared_total, compressed_size, ctx.limits
            )
            if scanned > ctx.limits.max_members:
                ctx.fail(
                    member_display,
                    f"maximum member count {ctx.limits.max_members} exceeded",
                )
                break
            skip, reason = _tar_skip_reason(member)
            if reason is not None:
                ctx.fail(member_display, reason)
            if skip:
                continue
            source = archive.extractfile(member)
            included, peeked = _tar_member_filter(ctx, source, member)
            if not included:
                _close_member_source(source)
                continue
            try:
                ctx.budget.check_declared(member.size)
            except ArchiveError as exc:
                ctx.fail(member_display, str(exc))
                _close_member_source(source)
                continue
            dest = _unique_dest(_member_dest(extract_dir, member.name))
            try:
                _extract_tar_member(ctx.budget, source, member, dest, peeked)
            except ArchiveError as exc:
                _remove_file(dest)
                ctx.fail(member_display, str(exc))
                _close_member_source(source)
                continue
            _close_member_source(source)
            staged_name = dest.relative_to(extract_dir).as_posix()
            _process_file(ctx, dest, member_display, (*prefix, staged_name), depth + 1)


def _expand_single(
    ctx: _ScanContext,
    path: Path,
    display: str,
    chain: tuple[str, ...],
    depth: int,
    *,
    force_include: bool = False,
) -> None:
    member = _derived_member_name(path.name)
    member_display = f"{display}!{member}"
    if (
        not force_include
        and ctx.extensions is not None
        and not _is_archive_name(member)
        and not _has_allowed_suffix(member, ctx.extensions)
        and not _single_member_is_archive(path, member)
    ):
        return
    if ctx.limits.max_members < 1:
        ctx.fail(
            member_display,
            f"maximum member count {ctx.limits.max_members} exceeded",
        )
        return
    extract_dir = ctx.new_extract_dir()
    dest = _member_dest(extract_dir, member)
    try:
        _extract_single_file(path, dest, ctx.budget)
    except ArchiveError as exc:
        dest.unlink(missing_ok=True)
        ctx.fail(member_display, str(exc))
        return
    prefix = _chain_prefix(chain, path)
    staged_name = dest.relative_to(extract_dir).as_posix()
    _process_file(
        ctx,
        dest,
        member_display,
        (*prefix, staged_name),
        depth + 1,
        force_include=force_include,
    )


def _stage_scanned_file(ctx: _ScanContext, entry: Path, display: str) -> None:
    """Stage one directory file, unless the extension filter drops it."""
    if _directory_candidate_included(ctx, entry):
        _process_file(ctx, entry, display, (), 0)


def _scan_dir(ctx: _ScanContext, directory: Path, base: Path, recursive: bool) -> None:
    """Walk a directory depth-first in sorted name order.

    Symlinked directories are never descended into (they would loop or
    duplicate a subtree); a symlink to a regular file is staged as that
    file.  ``recursive=False`` considers only the immediate children.
    """
    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        ctx.fail(str(directory), f"cannot read directory: {exc}")
        return
    entries.sort(key=lambda entry: entry.name)
    for entry in entries:
        display = entry.relative_to(base).as_posix()
        if entry.is_symlink():
            if entry.is_dir():
                continue
            if entry.is_file():
                _stage_scanned_file(ctx, entry, display)
            else:
                ctx.fail(display, "symlink does not point to a regular file")
            continue
        if entry.is_dir():
            if recursive:
                _scan_dir(ctx, entry, base, recursive)
            continue
        if entry.is_file():
            _stage_scanned_file(ctx, entry, display)
        else:
            ctx.fail(display, "special file is not a regular file")


def _scan_source(ctx: _ScanContext, source: Path, recursive: bool) -> None:
    if not source.exists() and not source.is_symlink():
        ctx.fail(str(source), "source does not exist")
        return
    if source.is_dir():
        _scan_dir(ctx, source, source, recursive)
        return
    if source.is_file():
        _process_file(ctx, source, source.name, (), 0, force_include=True)
        return
    ctx.fail(str(source), "source is neither a regular file nor a directory")


@contextmanager
def stage_import_source(
    source: str | Path,
    *,
    recursive: bool = True,
    limits: ArchiveLimits = ArchiveLimits(),  # noqa: B008
    extensions: Sequence[str] | None = None,
) -> Iterator[StagedImport]:
    """Stage a file or directory source for import, archives and all.

    Plain files are yielded by reference; archive members are extracted
    into a private temporary directory that is removed when the context
    exits.  Archive structure problems are reported in
    :attr:`StagedImport.issues`, never raised.

    ``extensions`` (default ``None``, no filtering) restricts directory
    scans and archive members to names carrying one of those suffixes,
    case-insensitively and with the leading dot optional.  Files and
    members detected as archives by suffix or magic are still expanded
    (their own members are filtered in turn), and an explicit single
    file source is always staged regardless of its suffix.
    """
    ctx = _ScanContext(limits, extensions=_normalize_extensions(extensions))
    try:
        _scan_source(ctx, Path(source), recursive)
        yield StagedImport(
            files=tuple(ctx.files), issues=tuple(ctx.issues), root=ctx.root
        )
    finally:
        ctx.cleanup()


# --- materialisation ---------------------------------------------------------


def _remove_file(dest: Path) -> None:
    """Remove a partially extracted member file, if one was made."""
    try:
        if dest.is_file() or dest.is_symlink():
            dest.unlink(missing_ok=True)
    except OSError:
        pass


def _virtual_unique_dest(dest: Path, claimed: set[Path]) -> Path:
    """Like :func:`_unique_dest`, but against names already claimed."""
    candidate = dest
    counter = 2
    while candidate in claimed:
        candidate = dest.with_name(f"{dest.name}~{counter}")
        counter += 1
    claimed.add(candidate)
    return candidate


def _materialize_zip(path: Path, dest_dir: Path, budget: _Budget, member: str) -> None:
    """Extract a ZIP: the requested ``member`` first, then its siblings.

    Staging may have filtered members by extension, so its member count
    and byte budget covered only the members it kept.  Materialisation
    does not know that filter, so the requested member is extracted
    first -- before unrelated members can use up the member or byte
    budget -- and the remaining members follow best effort (siblings
    other files are resolved against).  Every safety limit still applies
    to whatever is written.  ``~n`` duplicate names are assigned over
    all members, in archive order, so they match staging's.
    """
    target = _member_dest(dest_dir, member)
    for target_pass in (True, False):
        claimed: set[Path] = set()
        count = 1
        with _open_zip(path) as archive:
            for info in archive.infolist():
                if info.is_dir() or _zip_reject_reason(info) is not None:
                    continue
                dest = _virtual_unique_dest(
                    _member_dest(dest_dir, info.filename), claimed
                )
                if (dest == target) != target_pass:
                    continue
                if not target_pass:
                    count += 1
                    if count > budget.limits.max_members:
                        break
                try:
                    budget.check_declared(info.file_size, info.compress_size)
                    _extract_zip_member(budget, archive, info, dest)
                except ArchiveError:
                    _remove_file(dest)
                if target_pass:
                    break


def _materialize_tar(path: Path, dest_dir: Path, budget: _Budget, member: str) -> None:
    """Extract a tar: the requested ``member`` first, then its siblings."""
    try:
        compressed_size = path.stat().st_size
    except OSError as exc:
        raise ArchiveError(f"cannot stat {path}: {exc}") from exc
    target = _member_dest(dest_dir, member)
    for target_pass in (True, False):
        claimed: set[Path] = set()
        declared_total = 0
        scanned = 0
        with _open_tar_stream(path, budget.limits) as archive:
            for entry in archive:
                scanned += 1
                declared_total = _guard_tar_member(
                    entry, declared_total, compressed_size, budget.limits
                )
                if scanned > budget.limits.max_members:
                    break
                skip, _reason = _tar_skip_reason(entry)
                if skip:
                    continue
                dest = _virtual_unique_dest(_member_dest(dest_dir, entry.name), claimed)
                if (dest == target) != target_pass:
                    continue
                source = archive.extractfile(entry)
                try:
                    budget.check_declared(entry.size)
                    _extract_tar_member(budget, source, entry, dest)
                except ArchiveError:
                    _remove_file(dest)
                _close_member_source(source)
                if target_pass:
                    break


def _materialize_single(path: Path, dest_dir: Path, budget: _Budget) -> None:
    if budget.limits.max_members < 1:
        raise ArchiveError(f"maximum member count {budget.limits.max_members} exceeded")
    dest = _member_dest(dest_dir, _derived_member_name(path.name))
    _extract_single_file(path, dest, budget)


def _extract_archive_level(
    kind: str, path: Path, dest_dir: Path, budget: _Budget, member: str
) -> None:
    if kind == "zip":
        _materialize_zip(path, dest_dir, budget, member)
    elif kind == "tar":
        _materialize_tar(path, dest_dir, budget, member)
    else:
        _materialize_single(path, dest_dir, budget)


def _materialize_chain(
    archive: Path,
    chain: tuple[str, ...],
    limits: ArchiveLimits,
    root: Path,
) -> Path:
    """Extract every archive in a provenance chain, preserving layout."""
    if not chain:
        raise ArchiveError("archive provenance names no member")
    if len(chain) > limits.max_depth:
        raise ArchiveError(
            f"archive provenance depth {len(chain)} exceeds the "
            f"{limits.max_depth}-level limit"
        )
    budget = _Budget(limits)
    current = archive
    for level, member in enumerate(chain):
        kind = _kind_of_file(current, limits)
        if kind is None:
            raise ArchiveError(f"{current} is not an archive")
        if kind == "rar":
            raise ArchiveError("RAR archives are not supported")
        reason = _unsafe_reason(member)
        if reason is not None:
            raise ArchiveError(reason)
        level_dir = root / f"level-{level}"
        level_dir.mkdir(parents=True)
        _extract_archive_level(kind, current, level_dir, budget, member)
        extracted = _member_dest(level_dir, member)
        if not extracted.is_file():
            raise ArchiveError(f"member {member!r} not found in archive {current}")
        current = extracted
    return current


@contextmanager
def materialize_source(
    provenance: str,
    *,
    limits: ArchiveLimits = ArchiveLimits(),  # noqa: B008
) -> Iterator[Path]:
    """Yield a readable local path for a stored provenance string.

    A plain provenance yields that path itself, provided it is a
    readable regular file.  An archive provenance extracts the whole
    chain into a private temporary directory (removed on exit),
    preserving each archive's internal layout, and yields the member.
    Members staging would have skipped are skipped here too; a missing,
    unsafe, corrupt or over-limit member *in the chain* raises
    :class:`ArchiveError`.
    """
    text = str(provenance)
    decoded = decode_archive_provenance(text)
    if decoded is None:
        if text.startswith(_ARCHIVE_PREFIX):
            raise ArchiveError(f"malformed archive provenance: {text!r}")
        path = Path(text)
        if not path.is_file() or not os.access(path, os.R_OK):
            raise ArchiveError(f"source file is missing or unreadable: {text}")
        yield path
        return
    archive, chain = decoded
    with tempfile.TemporaryDirectory(prefix="kwsed-materialize-") as root:
        yield _materialize_chain(archive, chain, limits, Path(root))
