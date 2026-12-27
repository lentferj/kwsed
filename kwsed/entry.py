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

"""Console-script entry points, which check the shared library is installed.

``kwsed`` and its sibling tools share one library, ``vinsynlib``. It is an
ordinary installation dependency, and the ordinary way for a dependency to
be missing is that somebody pulled the source without reinstalling.

Without this module the failure is a bare ``ModuleNotFoundError`` raised
from inside a module-level ``import`` -- a traceback naming a package the
user never asked for, with no hint of what to do about it. Worse on Windows,
where a console script exits before the traceback can be read.

This is the one place that can say something useful, because it runs before
any module that imports the library. It is deliberately tiny, and it must
keep importing nothing but the standard library.
"""

from __future__ import annotations

import sys

#: The minimum that has the API this project was written against.
#:
#: ``0.8.0`` is the version this project is developed against because it
#: adds the LibraryScreen extension seams, online backup, and DedupeScreen
#: that the wired UI imports. It carries the 0.7.1 additions: the shared
#: staging, ingest, similarity and UI kit (``ui.busy``, ``ui.help``,
#: ``ui.status``, ``ui.picker``) this project imports; and the 0.6.0/0.4.2
#: additions: ``backup`` (the family envelope for pre-write snapshots),
#: ``livenames`` (live names persisted beside the favourites DB), ``catalog``'s
#: ``make_key``/``split_key`` and ``UNNAMED`` discipline, ``ui.report``
#: (ReportScreen frame), ``ui.work`` (BusyGate, close_when_idle,
#: QUIET_BRIDGE_ERRORS), ``render`` (headless tables/progress), ``spec`` (flag
#: tiers, exit codes), and ``build`` (build_of, version/help line) — plus the
#: sysex-db modules.
MINIMUM = (0, 8, 0)

#: Where to get it; on PyPI since 0.4.2.
SOURCE = "vinsynlib[ui]>=0.8.0"


def _release_parts(version: str, width: int) -> tuple[int, ...] | None:
    """The leading numeric components of ``version``, or ``None``.

    A component must begin with a digit; anything after the digits is a
    pre-release or build marker and is ignored, so ``"0.2rc1"`` compares as
    ``0.2``. A component that does not begin with a digit at all
    (``"0.1.x"``) makes the whole string unusable rather than being guessed
    at. Standard library only, on purpose -- see the module docstring.
    """
    parts: list[int] = []
    for piece in version.split(".")[:width]:
        digits = ""
        for char in piece:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            return None
        parts.append(int(digits))
    if not parts:
        return None
    return tuple(parts + [0] * (width - len(parts)))


def _diagnose(command: str) -> str | None:
    """``None`` if the shared library is usable, else what to tell the user."""
    try:
        import vinsynlib
    except ModuleNotFoundError as exc:
        if exc.name and not exc.name.startswith("vinsynlib"):
            raise
        return _missing(command)
    version = getattr(vinsynlib, "__version__", None)
    if not isinstance(version, str):
        return _missing(command)
    parts = _release_parts(version, len(MINIMUM))
    if parts is None or parts < MINIMUM:
        return _too_old(command, version)
    return None


def _how_to_install() -> str:
    return (
        "Install it:\n"
        "\n"
        f'    pip install "{SOURCE}"\n'
        "\n"
        "Installing this project itself brings it in too, which is the usual\n"
        "way in from a clone:\n"
        "\n"
        "    pip install -e .        # or: uv sync\n"
    )


def _missing(command: str) -> str:
    return (
        f"error: {command} cannot start: the shared library "
        '"vinsynlib" is not installed.\n'
        "\n"
        f"{command} is one of the sibling tools that share this library for\n"
        "the settings cache, the keymap, the command line and the port\n"
        "listing, so it cannot run without it.\n"
        "\n" + _how_to_install()
    )


def _too_old(command: str, found: str) -> str:
    wanted = ".".join(str(part) for part in MINIMUM)
    return (
        f"error: {command} needs vinsynlib {wanted} or newer, and {found} is "
        "installed.\n"
        "\n"
        "Something installed an older copy, most likely as a dependency of\n"
        "an older release of one of the sibling tools. Upgrade it:\n"
        "\n"
        f'    pip install --upgrade "{SOURCE}"\n'
    )


def _run(command: str, target: str) -> int:
    """Check the library, then hand over to the real entry point."""
    problem = _diagnose(command)
    if problem is not None:
        sys.stderr.write(problem)
        return 1

    from importlib import import_module

    module, _, attribute = target.partition(":")
    entry = getattr(import_module(module), attribute)
    return int(entry() or 0)


def app() -> int:
    return _run("kwsed", "kwsed.app:main")


def cli() -> int:
    return _run("kwscli", "kwsed.cli:main")
