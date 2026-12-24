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

"""Offline ``db-*`` commands for the kwsed sysex library.

These read and annotate the stored library rows.  They never open MIDI and
never touch a connected unit; every handler takes ``(device, args)`` but
ignores the device (it is ``None`` when the CLI dispatches an offline
command).
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from typing import Any, Callable, Dict, List

from kws import syxdb
from vinsynlib import render
from vinsynlib.syxdb import SyxRecord

__all__ = ["HANDLERS", "add_parsers"]


def _db_path(args: argparse.Namespace) -> str:
    return getattr(args, "db", None) or syxdb.default_path()


def _open(args: argparse.Namespace) -> syxdb.SyxLibrary:
    return syxdb.SyxLibrary(_db_path(args))


def _lookup(library: syxdb.SyxLibrary, record_id: int) -> syxdb.SyxRecord:
    row = library.get(record_id)
    if row is None:
        raise ValueError(f"no library row with id {record_id}")
    return row


def _rating_text(rating: int) -> str:
    return str(rating) if rating else "-"


def _fav_text(favourite: bool) -> str:
    return "*" if favourite else ""


def _row_line(row: syxdb.SyxRecord) -> List[str]:
    return [
        str(row.id),
        row.kind,
        row.name,
        _rating_text(row.rating),
        _fav_text(row.favourite),
        row.tags,
        row.note,
    ]


def _print_rows(rows: List[syxdb.SyxRecord]) -> None:
    if not rows:
        print("no rows")
        return
    table = render.table(
        ["id", "kind", "name", "rating", "fav", "tags", "note"],
        [_row_line(row) for row in rows],
    )
    print(table)
    count = len(rows)
    print(f"\n{count} row{'s' if count != 1 else ''}")


def _cmd_db_list(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        rows = library.list_records(
            kind=getattr(args, "kind", None),
            search=getattr(args, "search", None),
            favourites=True if getattr(args, "favourites", False) else None,
            rating_at_least=getattr(args, "rating_at_least", None),
            order=getattr(args, "order", "id"),
        )
    _print_rows(rows)
    return 0


def _cmd_db_show(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        row = _lookup(library, args.id)
    fields = [
        ("id", str(row.id)),
        ("name", row.name),
        ("kind", row.kind),
        ("rating", str(row.rating)),
        ("favourite", "yes" if row.favourite else "no"),
        ("tags", row.tags),
        ("note", row.note),
        ("active", "yes" if row.active else "no"),
        ("source_kind", row.source_kind),
        ("source_path", row.source_path),
        ("source_label", row.source_label),
        ("sound_digest", row.sound_digest[:16]),
        ("full_digest", row.full_digest[:16]),
    ]
    width = max(len(label) for label, _ in fields)
    for label, value in fields:
        print(f"{label:<{width}}  {value}")
    return 0


def _cmd_db_fav(_device: Any, args: argparse.Namespace) -> int:
    favourite = not bool(getattr(args, "off", False))
    with _open(args) as library:
        _lookup(library, args.id)
        library.set_favourite(args.id, favourite)
        row = _lookup(library, args.id)
    state = "favourite" if row.favourite else "not favourite"
    print(f"id {row.id}: {state}")
    return 0


def _cmd_db_rate(_device: Any, args: argparse.Namespace) -> int:
    stars = args.stars
    if not 0 <= stars <= 5:
        raise ValueError(f"rating must be 0..5, got {stars}")
    with _open(args) as library:
        _lookup(library, args.id)
        library.set_rating(args.id, stars)
        row = _lookup(library, args.id)
    print(f"id {row.id}: rating {row.rating}")
    return 0


def _cmd_db_tag(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        _lookup(library, args.id)
        library.set_tags(args.id, args.tags)
        row = _lookup(library, args.id)
    print(f"id {row.id}: tags={row.tags!r}")
    return 0


def _cmd_db_note(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        _lookup(library, args.id)
        library.set_note(args.id, args.note)
        row = _lookup(library, args.id)
    print(f"id {row.id}: note={row.note!r}")
    return 0


def _cmd_db_hide(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        _lookup(library, args.id)
        library.hide(args.id)
        row = library.get(args.id)
    if row is None:
        raise RuntimeError(f"library row {args.id} disappeared")
    print(f"id {row.id}: hidden")
    return 0


def _cmd_db_restore(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        # get() returns inactive rows too; lookup requires existence.
        row = library.get(args.id)
        if row is None:
            raise ValueError(f"no library row with id {args.id}")
        library.restore(args.id)
        row = library.get(args.id)
    if row is None:
        raise RuntimeError(f"library row {args.id} disappeared")
    print(f"id {row.id}: active")
    return 0


def _cmd_db_hidden(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        rows = library.list_hidden(kind=getattr(args, "kind", None))
    _print_rows(rows)
    return 0


def _cmd_db_dedupe(_device: Any, args: argparse.Namespace) -> int:
    dry_run = bool(getattr(args, "dry_run", False))
    kind = getattr(args, "kind", None)
    with _open(args) as library:
        groups = library.duplicate_groups(kind=kind)
        if not groups:
            print("no duplicate groups")
            return 0
        # Build a stable plan first so dry-run and real runs report the same work.
        plan = []
        for group in groups:
            others = list(group.others)
            if others:
                plan.append((group, others))
        removed = sum(len(others) for _, others in plan)
        for group, others in plan:
            names = ", ".join(str(row.id) for row in others)
            verb = "keep" if dry_run else "kept"
            drop = "drop" if dry_run else "removed"
            print(
                f"group {group.kind} {group.digest[:12]}: "
                f"{verb} {group.best.id} ({group.best.name!r}), {drop} {names}"
            )
        if not dry_run:
            with library.transaction():
                for group, others in plan:
                    for other in others:
                        library.discard(other.id, merge_into=group.best.id)
        if dry_run:
            print(
                f"\ndry run: {len(plan)} group{'s' if len(plan) != 1 else ''}, "
                f"{removed} row{'s' if removed != 1 else ''} would be removed"
            )
        else:
            print(
                f"\n{len(plan)} group{'s' if len(plan) != 1 else ''}, "
                f"{removed} row{'s' if removed != 1 else ''} removed"
            )
    return 0


def _cmd_db_reindex(_device: Any, args: argparse.Namespace) -> int:
    with _open(args) as library:
        count = library.reindex()
    print(f"reindexed {count} row{'s' if count != 1 else ''}")
    return 0


def _cmd_db_import(_device: Any, args: argparse.Namespace) -> int:
    path = args.path
    if not os.path.exists(path):
        print(f"error: {path!r} does not exist", file=sys.stderr)
        return 2

    from kwsed.libraryingest import import_path
    from vinsynlib.syxdb import DuplicatePolicy

    if getattr(args, "no_dupe_check", False):
        policy = DuplicatePolicy.BYPASS
    elif getattr(args, "keep_fx_variants", False):
        policy = DuplicatePolicy.DISCARD_FULL
    else:
        policy = DuplicatePolicy.DISCARD_SOUND

    try:
        library = _open(args)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        summary = import_path(
            path,
            library,
            recursive=not bool(getattr(args, "no_recursive", False)),
            policy=policy,
        )
    finally:
        library.close()

    for issue in summary.issues:
        print(f"issue: {issue}", file=sys.stderr)

    parts = [
        f"scanned {summary.scanned}",
        f"imported {summary.imported}",
        f"skipped {summary.skipped}",
        f"hidden_skipped {summary.hidden_skipped}",
        f"files_failed {summary.files_failed}",
    ]
    if summary.cancelled:
        parts.append("cancelled")
    print(", ".join(parts))

    if summary.files_failed > 0 or summary.cancelled:
        return 1
    return 0


def _cmd_db_similar(_device: Any, args: argparse.Namespace) -> int:
    from kws.similarity import find_similar

    try:
        library = _open(args)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        rows: list[SyxRecord] = library.list_records(
            kind=getattr(args, "kind", None), order="id"
        )
        report = find_similar(
            rows,
            min_score=float(getattr(args, "min_score", 75.0)),
            limit=int(getattr(args, "limit", 500)),
        )
    finally:
        library.close()

    for pair in report.pairs:
        print(
            f"{pair.score:5.1f}  {pair.a.id:>4} {pair.a.name}  ~  "
            f"{pair.b.id:>4} {pair.b.name}  | {pair.reason}"
        )
    print(
        f"scanned {report.scanned}, unverified {report.unverified}, "
        f"truncated {report.truncated}, pairs {len(report.pairs)}"
    )
    return 0


def _add_db_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        default=None,
        help="path to the sysex library (default: the per-platform data dir)",
    )


def _add_kind_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--kind",
        choices=["patch", "performance"],
        default=None,
        help="limit to one record kind",
    )


def add_parsers(sub: Any) -> None:
    """Register the ``db-*`` subparsers on an argparse subparsers object."""
    sp = sub.add_parser("db-list", help="list rows in the sysex library (offline)")
    _add_db_arg(sp)
    _add_kind_arg(sp)
    sp.add_argument(
        "--search", default=None, help="regular expression matched against the name"
    )
    sp.add_argument(
        "--favourites", action="store_true", help="show favourite rows only"
    )
    sp.add_argument(
        "--rating-at-least",
        type=int,
        default=None,
        metavar="N",
        help="show rows rated at least N stars",
    )
    sp.add_argument(
        "--order",
        choices=["id", "name", "rating", "added"],
        default="id",
        help="sort order (default: id)",
    )

    sp = sub.add_parser("db-show", help="show one library row's metadata (offline)")
    sp.add_argument("id", type=int, help="row id")
    _add_db_arg(sp)

    sp = sub.add_parser("db-fav", help="mark a library row as favourite (offline)")
    sp.add_argument("id", type=int, help="row id")
    sp.add_argument("--off", action="store_true", help="clear the favourite mark")
    _add_db_arg(sp)

    sp = sub.add_parser("db-rate", help="set a library row's rating (offline)")
    sp.add_argument("id", type=int, help="row id")
    sp.add_argument("stars", type=int, help="rating, 0..5")
    _add_db_arg(sp)

    sp = sub.add_parser("db-tag", help="set a library row's tags (offline)")
    sp.add_argument("id", type=int, help="row id")
    sp.add_argument("tags", help="tags string (empty string clears)")
    _add_db_arg(sp)

    sp = sub.add_parser("db-note", help="set a library row's note (offline)")
    sp.add_argument("id", type=int, help="row id")
    sp.add_argument("note", help="note string (empty string clears)")
    _add_db_arg(sp)

    sp = sub.add_parser(
        "db-hide", help="hide a library row from normal views (offline)"
    )
    sp.add_argument("id", type=int, help="row id")
    _add_db_arg(sp)

    sp = sub.add_parser("db-restore", help="restore a hidden library row (offline)")
    sp.add_argument("id", type=int, help="row id")
    _add_db_arg(sp)

    sp = sub.add_parser("db-hidden", help="list hidden library rows (offline)")
    _add_db_arg(sp)
    _add_kind_arg(sp)

    sp = sub.add_parser("db-dedupe", help="remove duplicate library rows (offline)")
    _add_db_arg(sp)
    _add_kind_arg(sp)
    sp.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be removed without changing the library",
    )

    sp = sub.add_parser("db-reindex", help="recompute library digests (offline)")
    _add_db_arg(sp)

    sp = sub.add_parser(
        "db-import",
        help="import a file, directory or archive into the sysex library (offline)",
    )
    sp.add_argument("path", help="file, directory, or archive to import")
    _add_db_arg(sp)
    sp.add_argument(
        "--no-recursive",
        action="store_true",
        help="do not descend into directories",
    )
    group = sp.add_mutually_exclusive_group()
    group.add_argument(
        "--no-dupe-check",
        action="store_true",
        help="bypass duplicate checks and insert every row",
    )
    group.add_argument(
        "--keep-fx-variants",
        action="store_true",
        help="keep same-sound rows that differ only outside the sound fingerprint",
    )

    sp = sub.add_parser(
        "db-similar",
        help="list near-duplicate library rows for review (offline)",
    )
    _add_db_arg(sp)
    _add_kind_arg(sp)
    sp.add_argument(
        "--min-score",
        type=float,
        default=75.0,
        help="minimum similarity score to report (default: 75.0)",
    )
    sp.add_argument(
        "--limit",
        type=int,
        default=500,
        help="maximum number of pairs to report (default: 500)",
    )


HANDLERS: Dict[str, Callable[[Any, argparse.Namespace], Any]] = {
    "db-list": _cmd_db_list,
    "db-show": _cmd_db_show,
    "db-fav": _cmd_db_fav,
    "db-rate": _cmd_db_rate,
    "db-tag": _cmd_db_tag,
    "db-note": _cmd_db_note,
    "db-hide": _cmd_db_hide,
    "db-restore": _cmd_db_restore,
    "db-hidden": _cmd_db_hidden,
    "db-dedupe": _cmd_db_dedupe,
    "db-reindex": _cmd_db_reindex,
    "db-import": _cmd_db_import,
    "db-similar": _cmd_db_similar,
}
