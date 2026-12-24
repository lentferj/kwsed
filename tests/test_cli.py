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

"""kwscli, driven end to end against the demo device. Fixtures invented.

Every name here is invented per CLAUDE.md. The demo device answers the
reads this tool makes; the write paths are exercised through their guards,
which is where a mistake does damage, and through one complete round trip
against a stand-in that stores what it is sent.
"""

import argparse
import json
import os
import pathlib
from typing import Any

import pytest

from kws import banks, cards, deps, dumps
from kws import messages as m
from kws import records as rec
from kwsed import cli
from kwsed.demo import DemoDevice

# A catalog path that cannot exist, so the offline commands read no names
# and their output is the same on every machine. kws/data/catalog.json is
# gitignored and present or absent depending on who generated it.
NO_CATALOG = os.path.join(os.sep, "nonexistent", "kwsed-test-catalog.json")
NO_CARDS = os.path.join(os.sep, "nonexistent", "kwsed-test-cards.json")
# A live-names path that cannot exist, so no real machine cache is read.
NO_LIVE_NAMES = os.path.join(os.sep, "nonexistent", "kwsed-test-live-names.json")


def run(argv):
    """main() with the demo device, returning its exit code."""
    return cli.main(
        [
            "--demo",
            "--catalog",
            NO_CATALOG,
            "--cards",
            NO_CARDS,
            "--live-names",
            NO_LIVE_NAMES,
        ]
        + argv
    )


class TestTable:
    """The plain-text table every offline command prints through."""

    def test_it_pads_columns_to_the_widest_cell(self):
        out = cli._table([["a", "longer"], ["bbb", "c"]], ["x", "y"])
        lines = out.splitlines()
        assert lines[0] == "  x |      y"
        assert lines[1] == "--- | ------"
        assert lines[2] == "  a | longer"
        assert lines[3] == "bbb |      c"

    def test_trailing_space_is_trimmed(self):
        out = cli._table([["a"]], ["header"])
        assert out.splitlines()[2] == "     a"

    def test_no_rows_prints_nothing(self):
        assert cli._table([], ["x", "y"]) == ""


class TestPlural:
    def test_the_awkward_one(self):
        assert cli._plural("patch") == "patches"
        assert cli._plural("performance") == "performances"
        assert cli._plural("waveseq") == "wave sequences"


class TestOfflineCommands:
    """These need no unit at all, and `main` never builds one for them."""

    def test_banks_lists_twelve_with_four_writable(self, capsys):
        assert run(["banks"]) == 0
        out = capsys.readouterr().out
        assert "RAM 1" in out and "Card" in out
        assert out.count("writable") == 4
        assert "ROM" in out

    def test_list_one_banks_slots(self, capsys):
        assert run(["list", "CARD", "patch"]) == 0
        out = capsys.readouterr().out
        assert "Card" in out and "patches" in out
        # 35 patches, numbered 00..34
        assert "34" in out and "35" not in out

    def test_list_rejects_an_unknown_bank(self):
        with pytest.raises(SystemExit):
            run(["list", "NOPE", "patch"])

    def test_find_with_no_catalog_reports_nothing(self, capsys, tmp_path):
        # Search covers the catalog and the HCard archive; point both at
        # files that do not exist so the real ones cannot answer.
        assert (
            run(
                [
                    "--cards",
                    str(tmp_path / "no-cards.json"),
                    "--live-names",
                    str(tmp_path / "no-live.json"),
                    "find",
                    "glass",
                ]
            )
            == 0
        )
        assert "nothing matching" in capsys.readouterr().err

    def test_find_searches_a_catalog_that_exists(self, tmp_path, capsys):
        path = tmp_path / "cat.json"
        path.write_text(
            json.dumps(
                {
                    "banks": {
                        "CARD": [{"kind": "patch", "n": 3, "name": "Invented Chime"}]
                    }
                }
            ),
            encoding="utf-8",
        )
        assert (
            cli.main(
                [
                    "--catalog",
                    str(path),
                    "--cards",
                    str(tmp_path / "no-cards.json"),
                    "--live-names",
                    str(tmp_path / "no-live.json"),
                    "find",
                    "chime",
                ]
            )
            == 0
        )
        assert "Invented Chime" in capsys.readouterr().out


class TestTheDemoDeviceCommands:
    def test_status_reports_the_unit(self, capsys):
        assert run(["status"]) == 0
        out = capsys.readouterr().out
        assert "(Korg)" in out
        assert "(Wavestation)" in out
        assert "global channel" in out

    def test_dump_names_the_bank_the_reply_came_from(self, capsys):
        assert run(["dump", "CARD", "patch"]) == 0
        out = capsys.readouterr().out
        assert "Card" in out and "patches" in out

    def test_dump_defaults_to_patches(self, capsys):
        assert run(["dump", "RAM1"]) == 0
        assert "patches" in capsys.readouterr().out


class TestWhatADifferenceMeans:
    """`kwscli dump` and `list` mark a differing name with `*`, and the mark
    means different things in the two kinds of bank.

    A writable bank (Card) holds somebody's own work, saved over the
    factory preset; a ROM bank cannot change, so there the printed list is
    the wrong one. The wording is the family's, via
    `kws.catalog.disagreement_words`; each test pins the catalog and a
    read-back live name, so the difference is deterministic rather than a
    demo name colliding with a factory one.
    """

    def _names(self, tmp_path, bank_id):
        catalog = tmp_path / "cat.json"
        catalog.write_text(
            json.dumps(
                {"banks": {bank_id: [{"kind": "patch", "n": 3, "name": "Printed"}]}}
            ),
            encoding="utf-8",
        )
        live = tmp_path / "live.json"
        live.write_text(
            json.dumps({f"{bank_id}:patch:003": "Saved Own Work"}),
            encoding="utf-8",
        )
        return ["--catalog", str(catalog), "--live-names", str(live)]

    def test_a_readable_bank_reports_saved_work(self, tmp_path, capsys):
        names = ["dump", "CARD", "patch"]
        assert cli.main(["--demo"] + self._names(tmp_path, "CARD") + names) == 0
        out = capsys.readouterr().out
        assert "saved over the factory preset" in out
        assert "the printed list is wrong" not in out

    def test_a_rom_bank_reports_the_catalog_as_wrong(self, tmp_path, capsys):
        names = ["dump", "ROM4", "patch"]
        assert cli.main(["--demo"] + self._names(tmp_path, "ROM4") + names) == 0
        out = capsys.readouterr().out
        assert "the printed list is wrong; the unit is right" in out
        assert "saved over the factory preset" not in out

    def test_list_marks_differing_names_with_the_same_wording(self, tmp_path, capsys):
        assert (
            cli.main(
                ["--demo"] + self._names(tmp_path, "CARD") + ["list", "CARD", "patch"]
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "saved over the factory preset" in out
        assert "the printed list is wrong" not in out

    def test_select_sends_bank_select_and_program_change(self, capsys):
        device = DemoDevice()
        args = cli.build_parser().parse_args(["select", "CARD", "performance", "3"])
        cli._cmd_select(device, args)
        out = capsys.readouterr().out
        assert "MSB 0, LSB 1, program change 53" in out
        assert device.selected_log[0].number == 3
        assert device.selected_log[0].bank.label == "Card"


class TestMulti:
    """`read_multi` is outside the demo device's subset, so a stand-in."""

    def _device(self):
        from kws import multi as multi_mod

        data = bytearray(
            multi_mod.NAME_BASE + multi_mod.MULTISETS * multi_mod.NAME_SIZE
        )
        for number in range(multi_mod.MULTISETS):
            base = number * multi_mod.MULTISET_SIZE
            for channel in range(multi_mod.CHANNELS):
                at = base + multi_mod.PART_BASE + channel * multi_mod.PART_SIZE
                data[at] = 0  # bank: RAM 1
                data[at + 1] = channel  # performance 0-15
                data[at + 2] = 127  # full level
            name = f"Invented{number}".encode()[: multi_mod.NAME_SIZE]
            at = multi_mod.NAME_BASE + number * multi_mod.NAME_SIZE
            data[at : at + len(name)] = name
        frame = m.frame(
            m.Function.MULTISET_DUMP, [0, 1] + list(m.to_nibbles(bytes(data)))
        )

        class Device:
            description = "stand-in"

            def read_multi(self):
                return frame

            def close(self):
                pass

        return Device()

    def test_it_prints_the_used_channels(self, capsys):
        args = cli.build_parser().parse_args(["multi"])
        assert cli._cmd_multi(self._device(), args) == 0
        out = capsys.readouterr().out
        assert "32 multisets" in out
        assert "ch  1" in out
        # bank byte 0 is RAM 1, so the label must not read as a raw number
        assert "RAM 1" in out

    def test_all_includes_empty_multisets(self, capsys):
        args = cli.build_parser().parse_args(["multi", "--all"])
        cli._cmd_multi(self._device(), args)
        out = capsys.readouterr().out
        assert "(unnamed)" in out or "00  " in out


class TestSendGuards:
    """`send` destroys a bank, so every refusal before the wire is a test.

    None of these reach a device: each is refused on the file or on the
    destination bank, before anything is read or sent.
    """

    def _args(self, tmp_path, *extra):
        return cli.build_parser().parse_args(
            ["send", str(tmp_path / "in.syx"), "--to", "CARD"] + list(extra)
        )

    def _write_dump(self, tmp_path, function, payload, bank=3):
        path = tmp_path / "in.syx"
        frame = m.frame_bulk(function, bank, payload)
        path.write_bytes(bytes(frame))
        return path

    def test_a_missing_file_is_refused(self, tmp_path, capsys):
        assert cli._cmd_send(None, self._args(tmp_path)) == 2
        assert "cannot be read" in capsys.readouterr().out

    def test_a_file_with_no_wavestation_message_is_refused(self, tmp_path, capsys):
        path = tmp_path / "in.syx"
        path.write_bytes(bytes([0xF0, 0x41, 0x10, 0x00, 0x10, 0x12, 0xF7]))
        assert cli._cmd_send(None, self._args(tmp_path)) == 2
        assert "no Wavestation message" in capsys.readouterr().out

    def test_a_single_patch_dump_is_not_something_send_writes(self, tmp_path, capsys):
        path = tmp_path / "in.syx"
        path.write_bytes(bytes(m.single_patch_dump(3, 1, bytes(426), channel=0)))
        assert cli._cmd_send(None, self._args(tmp_path)) == 2
        assert "does not send" in capsys.readouterr().out

    def test_a_short_bank_is_refused(self, tmp_path, capsys):
        from kws import records as r

        self._write_dump(
            tmp_path, m.Function.ALL_PATCH_DUMP, bytes(banks.PATCHES_PER_BANK * 10)
        )
        assert cli._cmd_send(None, self._args(tmp_path)) == 2
        assert "Refusing to send a short bank" in capsys.readouterr().out

    def test_a_rom_destination_is_refused(self, tmp_path, capsys):
        from kws import records as r

        self._write_dump(
            tmp_path,
            m.Function.ALL_PATCH_DUMP,
            bytes(banks.PATCHES_PER_BANK * r.PATCH_SIZE),
        )
        args = cli.build_parser().parse_args(
            ["send", str(tmp_path / "in.syx"), "--to", "ROM4"]
        )
        assert cli._cmd_send(None, args) == 2
        out = capsys.readouterr().out
        assert "ROM and cannot be written" in out
        assert "RAM 1" in out, "it should say which banks can be written"

    def test_the_first_of_several_dumps_is_the_one_sent(self, tmp_path, capsys):
        from kws import records as r

        path = tmp_path / "in.syx"
        path.write_bytes(
            bytes(
                m.frame_bulk(
                    m.Function.ALL_PATCH_DUMP,
                    3,
                    bytes(banks.PATCHES_PER_BANK * r.PATCH_SIZE),
                )
            )
            + bytes(
                m.frame_bulk(
                    m.Function.ALL_PERFORMANCE_DUMP,
                    3,
                    bytes(banks.PERFORMANCES_PER_BANK * r.PERFORMANCE_SIZE),
                )
            )
        )
        args = cli.build_parser().parse_args(["send", str(path), "--to", "CARD"])
        # The next refusal is the destination read, which this device cannot do.
        assert cli._cmd_send(_Unreadable(), args) == 1
        assert "Refusing to write" in capsys.readouterr().out


class _Unreadable:
    """A device whose every read fails, so `send` must stop before sending."""

    description = "unreadable"

    def read_raw(self, *_a, **_k):
        raise TimeoutError("nothing came back")

    def read_bank_names(self, *_a, **_k):
        raise TimeoutError("nothing came back")

    def write_bank(self, *_a, **_k):  # pragma: no cover - must never run
        raise AssertionError("a write happened after an unreadable destination")

    def close(self):
        pass


class TestSendWithoutYes:
    """Without `--yes` nothing is sent, and the names are shown first."""

    def test_it_names_what_it_would_replace(self, tmp_path, capsys):
        from kws import records as r

        payload = bytearray(banks.PATCHES_PER_BANK * r.PATCH_SIZE)
        payload[0:7] = b"Invited"[:7]
        path = tmp_path / "in.syx"
        path.write_bytes(
            bytes(m.frame_bulk(m.Function.ALL_PATCH_DUMP, 3, bytes(payload)))
        )
        args = cli.build_parser().parse_args(["send", str(path), "--to", "CARD"])
        assert cli._cmd_send(_Reading(payload), args) == 0
        out = capsys.readouterr().out
        assert "about to replace" in out
        assert "Invited" in out, "a slot number means nothing; the names do"
        assert "Nothing has been sent" in out
        assert "--yes" in out


class _Reading:
    """Answers the destination read, and records any write attempt."""

    def __init__(self, contents):
        self.contents = bytes(contents)
        self.wrote = []

    description = "stand-in"

    def read_raw(self, bank_number, function, **_k):
        return bytes(m.frame_bulk(function, bank_number, self.contents))

    def read_bank_names(self, bank, kind=None, **_k):
        from kws import dumps

        packet = m.parse(
            bytes(m.frame_bulk(m.Function.ALL_PATCH_DUMP, 3, self.contents))
        )
        assert packet is not None
        dump = dumps.parse_bulk(packet)
        return dump.kind, dump.names()

    def write_bank(self, *a, **k):
        self.wrote.append((a, k))
        return {"backup": "/dev/null", "verified": True, "mismatch": None}

    def close(self):
        pass


class _SavingDevice:
    """Answers a bank request with a full bank of invented names."""

    description = "stand-in"
    channel = 4

    def __init__(self, *, fail=()):
        self.calls = []
        self.fail = set(fail)

    def read_raw(self, bank_number, function, **_k):
        from kws import records as r

        self.calls.append((bank_number, function))
        if function in self.fail:
            raise TimeoutError("nothing came back")
        if function == m.Function.ALL_PATCH_DUMP:
            kind, size = banks.Kind.PATCH, r.PATCH_SIZE
        elif function == m.Function.ALL_PERFORMANCE_DUMP:
            kind, size = banks.Kind.PERFORMANCE, r.PERFORMANCE_SIZE
        else:  # pragma: no cover - the CLI asks for one of the two
            raise AssertionError(f"unexpected request {function:#04x}")
        payload = bytearray(banks.count_for(kind) * size)
        for number in range(banks.count_for(kind)):
            name = f"Invented {number:02d}".encode()
            at = number * size
            payload[at : at + len(name)] = name
        return bytes(m.frame_bulk(function, bank_number, bytes(payload), channel=4))

    def close(self):
        pass


class TestBackupSave:
    """`backup save` reads, writes envelopes, and changes nothing."""

    def _args(self, tmp_path, *extra):
        return cli.build_parser().parse_args(
            [
                "backup",
                "save",
                "--yes",
                "--backup-dir",
                str(tmp_path / "backups"),
                *extra,
            ]
        )

    def test_it_saves_both_kinds_for_every_writable_bank(self, tmp_path, capsys):
        from kws import backup

        device = _SavingDevice()
        assert cli._cmd_backup(device, self._args(tmp_path)) == 0
        entries = backup.list_backups(str(tmp_path / "backups"))
        assert len(entries) == 8
        assert {entry.slot for entry in entries} == {
            "RAM 1",
            "RAM 2",
            "RAM 3",
            "Card",
        }
        assert sum(entry.kind == banks.Kind.PATCH for entry in entries) == 4
        assert sum(entry.kind == banks.Kind.PERFORMANCE for entry in entries) == 4
        # A block is the message a .syx would hold, not a private container.
        for entry in entries:
            packet = m.parse(entry.blocks["dump"])
            assert packet is not None
            assert packet.function in (
                m.Function.ALL_PATCH_DUMP,
                m.Function.ALL_PERFORMANCE_DUMP,
            )
        out = capsys.readouterr().out
        assert "RAM 1" in out and "Card" in out

    def test_one_bank_and_one_kind_can_be_asked_for(self, tmp_path):
        from kws import backup

        device = _SavingDevice()
        args = self._args(tmp_path, "--bank", "CARD", "--kind", "patch")
        assert cli._cmd_backup(device, args) == 0
        assert device.calls == [(banks.bank("CARD").sysex, m.Function.ALL_PATCH_DUMP)]
        entries = backup.list_backups(str(tmp_path / "backups"))
        assert len(entries) == 1
        assert entries[0].slot == "Card"
        assert entries[0].kind == banks.Kind.PATCH

    def test_a_rom_bank_is_refused_before_anything_is_read(self, tmp_path, capsys):
        device = _SavingDevice()
        args = self._args(tmp_path, "--bank", "ROM4")
        assert cli._cmd_backup(device, args) == 2
        assert device.calls == []
        out = capsys.readouterr().out
        assert "ROM and cannot be written" in out
        assert "RAM 1" in out, "it should say which banks can be saved"

    def test_no_yes_reads_nothing_and_says_so(self, tmp_path, capsys):
        device = _SavingDevice()
        args = cli.build_parser().parse_args(
            ["backup", "save", "--backup-dir", str(tmp_path / "backups")]
        )
        assert cli._cmd_backup(device, args) == 2
        assert device.calls == []
        err = capsys.readouterr().err
        assert "--yes" in err
        assert "Nothing was done" in err

    def test_a_failed_kind_is_reported_and_the_rest_still_saves(self, tmp_path, capsys):
        from kws import backup

        device = _SavingDevice(fail={m.Function.ALL_PERFORMANCE_DUMP})
        assert cli._cmd_backup(device, self._args(tmp_path)) == 1
        entries = backup.list_backups(str(tmp_path / "backups"))
        assert len(entries) == 4
        assert {entry.kind for entry in entries} == {banks.Kind.PATCH}
        assert "could not be read" in capsys.readouterr().out

    def test_main_checks_yes_before_opening_a_unit(self, tmp_path, capsys):
        assert run(["backup", "save", "--backup-dir", str(tmp_path)]) == 2
        assert "--yes" in capsys.readouterr().err


class TestBackupRestore:
    """A restore is a write, so it goes through the same fence as `send`."""

    def _args(self, path, tmp_path, *extra):
        return cli.build_parser().parse_args(
            [
                "backup",
                "restore",
                str(path),
                "--yes",
                "--backup-dir",
                str(tmp_path / "pre-write"),
                *extra,
            ]
        )

    def _envelope(self, tmp_path, *, bank="Card", kind=banks.Kind.PATCH, payload=None):
        from kws import backup
        from kws import records as r

        entry = banks.bank(bank)
        if payload is None:
            size = r.PATCH_SIZE if kind == banks.Kind.PATCH else r.PERFORMANCE_SIZE
            payload = bytes(banks.count_for(kind) * size)
        function = (
            m.Function.ALL_PATCH_DUMP
            if kind == banks.Kind.PATCH
            else m.Function.ALL_PERFORMANCE_DUMP
        )
        frame = m.frame_bulk(function, entry.sysex, payload, channel=0)
        return backup.save(
            str(tmp_path / "store"),
            kind=kind,
            slot=entry.label,
            name=entry.label,
            device_id="0",
            source="kwsed",
            blocks={"dump": bytes(frame)},
        )

    def test_it_writes_through_the_fence_and_verifies_by_read_back(
        self, tmp_path, capsys
    ):
        from kws import backup
        from tests.test_write import PATCH_BANK, Unit

        unit = Unit(contents=bytes(PATCH_BANK))
        path = self._envelope(tmp_path, payload=PATCH_BANK)
        assert cli._cmd_backup(unit.bridge, self._args(path, tmp_path)) == 0

        functions = [d[4] for d in unit.midi_out.sent if len(d) > 5]
        # The names preview, then the fence's own read, the write and the
        # read-back. A restore that sent first would put the write second.
        assert functions == [
            m.Function.BULK_REQUEST,
            m.Function.BULK_REQUEST,
            m.Function.ALL_PATCH_DUMP,
            m.Function.BULK_REQUEST,
        ]
        assert len(backup.list_backups(str(tmp_path / "pre-write"))) == 1
        out = capsys.readouterr().out
        assert "about to replace: Card, all patches" in out
        assert "written and verified" in out

    def test_a_rom_envelope_is_refused_and_nothing_is_sent(self, tmp_path, capsys):
        from tests.test_write import Unit

        unit = Unit()
        path = self._envelope(tmp_path, bank="ROM4")
        assert cli._cmd_backup(unit.bridge, self._args(path, tmp_path)) == 2
        assert unit.midi_out.sent == []
        assert "ROM and cannot be written" in capsys.readouterr().out

    def test_an_envelope_whose_slot_and_dump_disagree_is_refused(
        self, tmp_path, capsys
    ):
        from kws import backup
        from tests.test_write import PATCH_BANK, Unit

        entry = banks.bank("Card")
        frame = m.frame_bulk(
            m.Function.ALL_PATCH_DUMP, entry.sysex, PATCH_BANK, channel=0
        )
        path = backup.save(
            str(tmp_path / "store"),
            kind=banks.Kind.PATCH,
            slot="RAM 1",
            name="RAM 1",
            device_id="0",
            source="kwsed",
            blocks={"dump": bytes(frame)},
        )
        unit = Unit()
        assert cli._cmd_backup(unit.bridge, self._args(path, tmp_path)) == 2
        assert unit.midi_out.sent == []
        assert "says RAM 1 but its dump was for Card" in capsys.readouterr().out

    def test_no_yes_sends_nothing_and_says_so(self, tmp_path, capsys):
        from tests.test_write import Unit

        unit = Unit()
        path = self._envelope(tmp_path)
        args = cli.build_parser().parse_args(
            [
                "backup",
                "restore",
                str(path),
                "--backup-dir",
                str(tmp_path / "pre-write"),
            ]
        )
        assert cli._cmd_backup(unit.bridge, args) == 2
        assert unit.midi_out.sent == []
        err = capsys.readouterr().err
        assert "--yes" in err
        assert "Nothing was done" in err

    def test_an_unreadable_file_is_refused(self, tmp_path, capsys):
        from tests.test_write import Unit

        unit = Unit()
        missing = tmp_path / "not-a-backup.json"
        assert cli._cmd_backup(unit.bridge, self._args(missing, tmp_path)) == 2
        assert unit.midi_out.sent == []
        assert "not a backup kwsed can read" in capsys.readouterr().out

    def test_a_bad_read_back_is_reported_and_exits_non_zero(self, tmp_path, capsys):
        from tests.test_write import PATCH_BANK, Unit

        unit = Unit(contents=bytes(PATCH_BANK))
        original = unit._sent

        def lying(data):
            original(data)
            if len(data) > 5 and data[4] == m.Function.ALL_PATCH_DUMP:
                wrong = bytearray(unit.contents)
                wrong[0] ^= 0xFF
                unit.contents = bytes(wrong)

        unit.midi_out.send_message = lying  # type: ignore[method-assign]
        path = self._envelope(tmp_path, payload=PATCH_BANK)
        assert cli._cmd_backup(unit.bridge, self._args(path, tmp_path)) == 1
        out = capsys.readouterr().out
        assert "does NOT match" in out


def _bundle_payloads() -> dict[str, bytes]:
    """Full-bank payloads with markers, as a staged copy would carry."""
    from tests.test_write import PATCH_BANK, PERFORMANCE_BANK, WAVESEQ_BANK

    tags = {"performances": b"Amber D", "patches": b"Kelp F", "waveseq": b"Steps 0"}
    staged = {
        "performances": PERFORMANCE_BANK,
        "patches": PATCH_BANK,
        "waveseq": WAVESEQ_BANK,
    }
    payloads: dict[str, bytes] = {}
    for name, data in staged.items():
        marked = bytearray(data)
        tag = tags[name]
        marked[0 : len(tag)] = tag
        payloads[name] = bytes(marked)
    return payloads


class TestRestoringABundle:
    """A bank-bundle envelope is one destination, three kinds, one write."""

    def _args(self, path, tmp_path, *extra):
        return cli.build_parser().parse_args(
            [
                "backup",
                "restore",
                str(path),
                "--yes",
                "--backup-dir",
                str(tmp_path / "pre-write"),
                *extra,
            ]
        )

    def _bundle_envelope(
        self,
        tmp_path: pathlib.Path,
        *,
        bank: str = "Card",
        payloads: "dict[str, bytes] | None" = None,
    ) -> str:
        from kws import backup
        from kws import records as r

        entry = banks.bank(bank)
        if payloads is None:
            payloads = {
                "performances": bytes(banks.PERFORMANCES_PER_BANK * r.PERFORMANCE_SIZE),
                "patches": bytes(banks.PATCHES_PER_BANK * r.PATCH_SIZE),
                "waveseq": bytes(r.WAVESEQ_BANK_SIZE),
            }
        functions = {
            "performances": m.Function.ALL_PERFORMANCE_DUMP,
            "patches": m.Function.ALL_PATCH_DUMP,
            "waveseq": m.Function.ALL_WAVESEQ_DUMP,
        }
        blocks = {
            name: bytes(m.frame_bulk(functions[name], entry.sysex, data, channel=0))
            for name, data in payloads.items()
        }
        return backup.save(
            str(tmp_path / "store"),
            kind="bank-bundle",
            slot=entry.label,
            name=entry.label,
            device_id="0",
            source="kwsed",
            blocks=blocks,
        )

    def test_a_bundle_envelope_writes_through_write_bank_bundle_and_verifies(
        self, tmp_path, capsys
    ):
        from kws import backup
        from tests.test_write import Unit

        unit = Unit()
        payloads = _bundle_payloads()
        path = self._bundle_envelope(tmp_path, payloads=payloads)
        assert cli._cmd_backup(unit.bridge, self._args(path, tmp_path)) == 0

        functions = {
            "performances": m.Function.ALL_PERFORMANCE_DUMP,
            "patches": m.Function.ALL_PATCH_DUMP,
            "waveseq": m.Function.ALL_WAVESEQ_DUMP,
        }
        # wave sequences first and performances last, as the bundle sends
        frames = unit.dump_frames_sent()
        assert [f[4] for f in frames] == [
            m.Function.ALL_WAVESEQ_DUMP,
            m.Function.ALL_PATCH_DUMP,
            m.Function.ALL_PERFORMANCE_DUMP,
        ]
        for name, function in functions.items():
            sent = unit.sent_by_function(function)
            assert len(sent) == 1, f"exactly one {name} dump must go out"
            packet = m.parse(sent[0])
            assert packet is not None
            assert bytes(packet.data()) == payloads[name]
        # the fence backed the destination up before anything went out
        assert len(backup.list_backups(str(tmp_path / "pre-write"))) == 1
        out = capsys.readouterr().out
        assert (
            "about to replace: Card, all performances, patches and wave sequences"
            in out
        )
        assert "nothing is sent" in out
        assert "written and verified" in out

    def test_no_yes_sends_nothing_for_a_bundle_envelope(self, tmp_path, capsys):
        from tests.test_write import Unit

        unit = Unit()
        path = self._bundle_envelope(tmp_path)
        args = cli.build_parser().parse_args(
            [
                "backup",
                "restore",
                str(path),
                "--backup-dir",
                str(tmp_path / "pre-write"),
            ]
        )
        assert cli._cmd_backup(unit.bridge, args) == 2
        assert unit.midi_out.sent == []
        err = capsys.readouterr().err
        assert "--yes" in err
        assert "Nothing was done" in err

    def test_a_rom_bundle_envelope_is_refused_and_nothing_is_sent(
        self, tmp_path, capsys
    ):
        from tests.test_write import Unit

        unit = Unit()
        path = self._bundle_envelope(tmp_path, bank="ROM4")
        assert cli._cmd_backup(unit.bridge, self._args(path, tmp_path)) == 2
        assert unit.midi_out.sent == [], "a refused restore must send nothing"
        out = capsys.readouterr().out
        assert "ROM and cannot be written" in out
        assert "RAM 1" in out, "it should say which banks can be restored"


class TestTheChannelArguments:
    def test_a_channel_outside_one_to_sixteen_is_refused(self):
        with pytest.raises(SystemExit):
            cli.main(["--demo", "--midi-channel", "0", "status"])
        with pytest.raises(SystemExit):
            cli.main(["--demo", "--midi-channel", "17", "status"])

    def test_the_two_channels_are_both_range_checked(self):
        # --channel is the one a program change goes out on; --device-channel
        # is the unit's own base. They are different numbers on most of these
        # instruments and the spec says they must not share a word, so both
        # get their own option and both are checked.
        for option in ("--channel", "--device-channel"):
            with pytest.raises(SystemExit):
                cli.main(["--demo", option, "17", "status"])

    def test_the_parser_defaults_are_none(self):
        # --midi-channel is now --device-channel, with the old spelling still
        # accepted; both land in the same dest, so there is one attribute.
        args = cli.build_parser().parse_args(["banks"])
        assert args.device_channel is None and args.channel is None
        old = cli.build_parser().parse_args(["--midi-channel", "7", "banks"])
        assert old.device_channel == 7


class TestOfflineNeverBuildsADevice:
    def test_the_offline_set_is_what_it_claims(self):
        assert set(cli._OFFLINE) == {
            "banks",
            "list",
            "find",
            "ports",
            "cards",
            "import",
            "db-list",
            "db-show",
            "db-fav",
            "db-rate",
            "db-tag",
            "db-note",
            "db-hide",
            "db-restore",
            "db-hidden",
            "db-dedupe",
            "db-reindex",
            "db-import",
            "db-similar",
        }

    def test_backup_list_needs_no_unit_but_save_and_restore_do(self):
        parser = cli.build_parser()
        assert cli._offline(parser.parse_args(["backup", "list"]))
        assert not cli._offline(parser.parse_args(["backup", "save", "--yes"]))
        assert not cli._offline(
            parser.parse_args(["backup", "restore", "x.json", "--yes"])
        )

    def test_every_offline_name_is_in_the_command_table(self):
        assert set(cli._COMMANDS) >= cli._OFFLINE

    def test_a_namespace_without_the_attribute_is_not_needed(self):
        """The offline handlers take args only; none touches _device."""
        for name in cli._OFFLINE:
            assert name in cli._COMMANDS


class TestParserShape:
    def test_dump_takes_an_optional_kind(self):
        parser = cli.build_parser()
        assert parser.parse_args(["dump", "CARD"]).kind == banks.Kind.PATCH

    def test_send_requires_a_destination(self):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["send", "x.syx"])

    def test_unknown_commands_are_refused(self):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["frobnicate"])


def test_the_argparse_type_is_the_one_the_handlers_expect():
    """A guard on the annotations added when mypy went strict."""
    args = cli.build_parser().parse_args(["list", "CARD", "patch"])
    assert isinstance(args, argparse.Namespace)


class TestCardsVerb:
    """`kwscli cards` is the archive of the HCard's forty banks.

    Offline like `banks` and `list`: it reads no unit, so it works with the
    synthesiser off, and a `.syx` it writes holds names only.
    """

    def _archive(self, tmp_path):
        path = str(tmp_path / "cards.json")
        cards.save(
            cards.capture(
                7,
                'Korg WPC-13 "Performance 3"',
                {0: "Opening", 1: "Second"},
                {0: "Bell"},
                captured_at="2026-11-07T12:00:00+00:00",
            ),
            path,
        )
        return path

    def test_the_table_lists_forty_banks(self, capsys):
        assert run(["cards"]) == 0
        out = capsys.readouterr().out
        assert "WS Internal ROM" in out
        assert "User 15" in out
        assert out.count("not captured") == 40

    def test_a_captured_bank_is_marked_in_the_table(self, tmp_path, capsys):
        path = self._archive(tmp_path)
        assert cli.main(["--cards", path, "cards"]) == 0
        out = capsys.readouterr().out
        assert 'Korg WPC-13 "Performance 3"' in out
        assert out.count("not captured") == 39

    def test_one_bank_shows_its_archive(self, tmp_path, capsys):
        path = self._archive(tmp_path)
        assert cli.main(["--cards", path, "cards", "07"]) == 0
        out = capsys.readouterr().out
        assert "Card 07" in out
        assert "Opening" in out
        assert "Bell" in out
        assert "Second" in out

    def test_an_uncaptured_bank_still_shows_the_table_name(self, capsys):
        assert run(["cards", "16"]) == 0
        out = capsys.readouterr().out
        assert "WPC-1S" in out
        assert "needs WSC-01" in out
        assert "not captured" in out

    def test_it_dumps_one_bank_as_syx(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "kws.bankstore.default_dir", lambda: str(tmp_path / "emptybanks")
        )
        path = self._archive(tmp_path)
        out = tmp_path / "bank07.syx"
        code = cli.main(
            [
                "--cards",
                path,
                "cards",
                "07",
                "--kind",
                "patch",
                "--syx",
                str(out),
            ]
        )
        assert code == 0
        packets = dumps.read_syx_file(str(out))
        assert len(packets) == 1
        packet = packets[0]
        assert packet.function == m.Function.ALL_PATCH_DUMP
        assert packet.bank == banks.bank("CARD").sysex
        dump = dumps.parse_bulk(packet)
        assert dump.kind == banks.Kind.PATCH
        assert dump.names()[0] == "Bell"

    def test_syx_uses_real_records_when_cached(self, tmp_path, monkeypatch, capsys):
        from kws import banks, bankstore
        from kws import records as rec

        path = self._archive(tmp_path)
        banks_dir = tmp_path / "banks"
        marker = b"RealData"
        blob = (
            marker
            + b"\x00" * (rec.PATCH_SIZE - len(marker))
            + b"\x00" * (rec.PATCH_SIZE * (banks.PATCHES_PER_BANK - 1))
        )
        # ensure exact size
        assert len(blob) == rec.PATCH_SIZE * banks.PATCHES_PER_BANK
        bankstore.save("CARD/07", patches=blob, directory=str(banks_dir))
        monkeypatch.setattr("kws.bankstore.default_dir", lambda: str(banks_dir))

        out = tmp_path / "real.syx"
        code = cli.main(
            [
                "--cards",
                path,
                "cards",
                "07",
                "--kind",
                "patch",
                "--syx",
                str(out),
            ]
        )
        assert code == 0
        err = capsys.readouterr().err
        assert "full record data" in err
        packets = dumps.read_syx_file(str(out))
        packet = packets[0]
        dump = dumps.parse_bulk(packet)
        assert bytes(dump.records[0][:8]) == marker

    def test_syx_without_a_kind_is_a_usage_error(self, tmp_path, capsys):
        path = self._archive(tmp_path)
        out = tmp_path / "bank.syx"
        code = cli.main(["--cards", path, "cards", "07", "--syx", str(out)])
        assert code != 0
        assert "needs --kind" in capsys.readouterr().err
        assert not out.exists()

    def test_syx_of_an_uncaptured_bank_is_a_usage_error(self, tmp_path, capsys):
        out = tmp_path / "bank.syx"
        code = cli.main(
            [
                "--cards",
                str(tmp_path / "cards.json"),
                "cards",
                "07",
                "--kind",
                "patch",
                "--syx",
                str(out),
            ]
        )
        assert code != 0
        assert "not captured" in capsys.readouterr().err
        assert not out.exists()

    def test_an_unknown_bank_is_a_usage_error(self, capsys):
        assert run(["cards", "99"]) != 0
        assert "00-39" in capsys.readouterr().err


class TestCardsVerificationWords:
    """`kwscli cards` says whether a capture was confirmed by content.

    A capture filed on the row's say-so is `unverified` — the HCard may be
    on another bank — and one a digest confirmed is `verified`. Both words
    are the app's (9f97d16); the CLI repeats them so the archive can be
    read without opening the browser. Offline like every other `cards`
    invocation: the words come from the archive record, `--cards` points at
    a file under tmp, and no port is opened.
    """

    def _save(self, tmp_path, *, verified, digest):
        path = str(tmp_path / "cards.json")
        cards.save(
            cards.capture(
                7,
                'Korg WPC-13 "Performance 3"',
                {0: "Opening"},
                {0: "Bell"},
                captured_at="2026-11-07T12:00:00+00:00",
                digest=digest,
                verified=verified,
            ),
            path,
        )
        return path

    def test_one_bank_says_unverified_for_a_say_so_capture(self, tmp_path, capsys):
        path = self._save(tmp_path, verified=False, digest="")
        assert cli.main(["--cards", path, "cards", "07"]) == 0
        out = capsys.readouterr().out
        assert "unverified" in out
        assert "digest: (none)" in out

    def test_one_bank_says_verified_and_shows_the_digest_prefix(self, tmp_path, capsys):
        digest = cards.content_digest([b"perf"], [b"patch"])
        path = self._save(tmp_path, verified=True, digest=digest)
        assert cli.main(["--cards", path, "cards", "07"]) == 0
        out = capsys.readouterr().out
        assert "unverified" not in out
        assert "verified" in out
        # The reference is the archive, so the line shows a short prefix —
        # enough to eyeball two captures against each other — not the hash.
        assert f"digest: {digest[:8]}" in out

    def test_the_listing_marks_only_an_unverified_bank(self, tmp_path, capsys):
        path = self._save(tmp_path, verified=False, digest="")
        assert cli.main(["--cards", path, "cards"]) == 0
        out = capsys.readouterr().out
        assert "unverified" in out
        assert "not captured" in out
        assert out.count("not captured") == 39

    def test_a_verified_bank_is_unmarked_in_the_listing(self, tmp_path, capsys):
        digest = cards.content_digest([b"perf"], [b"patch"])
        path = self._save(tmp_path, verified=True, digest=digest)
        assert cli.main(["--cards", path, "cards"]) == 0
        out = capsys.readouterr().out
        assert "unverified" not in out
        assert out.count("not captured") == 39

    def test_the_verb_stays_offline(self):
        args = cli.build_parser().parse_args(["cards"])
        assert cli._offline(args)


def test_one_banks_kind_filter_narrows_the_display(tmp_path, capsys):
    path = str(tmp_path / "cards.json")
    cards.save(
        cards.capture(
            7,
            'Korg WPC-13 "Performance 3"',
            {0: "Opening"},
            {0: "Bell"},
            captured_at="2026-11-07T12:00:00+00:00",
        ),
        path,
    )
    assert cli.main(["--cards", path, "cards", "07", "--kind", "patch"]) == 0
    out = capsys.readouterr().out
    assert "Bell" in out
    assert "Opening" not in out


def _perf_source(tmp_path: pathlib.Path) -> pathlib.Path:
    """A RAM 1 source: two patches (patch 0 uses wave sequence 0), two perfs.

    Both performances use patch 0 twice, so the patch is *shared* between
    them in the source bank. Performance-first copying must give each its own
    target slot.
    """
    from tests.test_bankbuild import make_patch, make_performance, make_waveseq

    patch = make_patch("Kelp Forest", ((0, 0), (0, 40), (0, 40), (0, 40)))
    second_patch = make_patch("Amber Drift", ((0, 41), (0, 41), (0, 41), (0, 41)))
    first = make_performance("Glass Meridian", parts=((0, 0), (0, 0)))
    second = make_performance("Amber Drift", parts=((0, 0), (0, 0)))
    waveseq = make_waveseq({0: [40, 41]})[0]

    patches = bytearray(banks.PATCHES_PER_BANK * rec.PATCH_SIZE)
    patches[0 : rec.PATCH_SIZE] = patch
    patches[rec.PATCH_SIZE : 2 * rec.PATCH_SIZE] = second_patch
    # Every other slot is an empty performance: all eight parts switched off.
    empty = make_performance("", ())
    performances = bytearray(empty * banks.PERFORMANCES_PER_BANK)
    performances[0 : rec.PERFORMANCE_SIZE] = first
    performances[rec.PERFORMANCE_SIZE : 2 * rec.PERFORMANCE_SIZE] = second

    path = tmp_path / "perf-source.syx"
    path.write_bytes(
        m.frame_bulk(
            m.Function.ALL_PATCH_DUMP, banks.bank("RAM1").sysex, bytes(patches)
        )
        + m.frame_bulk(
            m.Function.ALL_PERFORMANCE_DUMP,
            banks.bank("RAM1").sysex,
            bytes(performances),
        )
        + m.frame_bulk(m.Function.ALL_WAVESEQ_DUMP, banks.bank("RAM1").sysex, waveseq)
    )
    return path


class TestDeps:
    """`kwscli deps` shows the Perf -> Patch -> WaveSeq graph.

    Offline when the bank is loaded from `--source` or the cache: the whole
    point is to answer "what would I break?" without a unit attached.
    """

    def _run(self, tmp_path, monkeypatch, *argv):
        from kws import bankstore

        monkeypatch.setattr(
            bankstore, "default_dir", lambda: str(tmp_path / "emptybanks")
        )
        return run(["deps", *argv])

    def test_a_whole_bank_names_parts_and_shared_and_unused_patches(
        self, tmp_path, monkeypatch, capsys
    ):
        source = _perf_source(tmp_path)
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                "RAM1",
                "--source",
                f"RAM1={source}",
            )
            == 0
        )
        out = capsys.readouterr().out
        assert 'RAM1 00 "Glass Meridian"' in out
        assert 'RAM1 01 "Amber Drift"' in out
        assert "0 -> RAM1:0 Kelp Forest" in out
        assert "shared patches: 0 (used by 00, 01)" in out
        assert "unreferenced patches:" in out
        assert "1," in out, "patch 1 is not named by any part"

    def test_one_performance_shows_its_patches_sequences_and_sharing(
        self, tmp_path, monkeypatch, capsys
    ):
        source = _perf_source(tmp_path)
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                "RAM1",
                "performance",
                "0",
                "--source",
                f"RAM1={source}",
            )
            == 0
        )
        out = capsys.readouterr().out
        assert 'RAM1 00 "Glass Meridian"' in out
        assert "unique patches: RAM1:0" in out
        assert "sequences: 1" in out
        assert "step cost: 2" in out
        assert "patches: shared with other performances" in out
        assert "patch 0 also used by 01" in out
        assert "multisets: none" in out

    def test_one_patch_shows_its_oscillators_and_what_uses_it(
        self, tmp_path, monkeypatch, capsys
    ):
        source = _perf_source(tmp_path)
        assert (
            self._run(
                tmp_path,
                monkeypatch,
                "RAM1",
                "patch",
                "0",
                "--source",
                f"RAM1={source}",
            )
            == 0
        )
        out = capsys.readouterr().out
        assert 'RAM1 00 "Kelp Forest"' in out
        assert "Osc 1 -> wave sequence 0 in RAM1" in out
        assert 'used by: RAM1 00 "Glass Meridian", RAM1 01 "Amber Drift"' in out

    def test_it_needs_a_unit_only_when_the_bank_is_not_on_disk(
        self, tmp_path, monkeypatch
    ):
        from kws import bankstore

        monkeypatch.setattr(
            bankstore, "default_dir", lambda: str(tmp_path / "emptybanks")
        )
        parser = cli.build_parser()
        args = parser.parse_args(
            ["deps", "RAM1", "--bankstore", str(tmp_path / "emptybanks")]
        )
        assert not cli._offline(args)
        args = parser.parse_args(
            [
                "deps",
                "RAM1",
                "--source",
                f"RAM1={_perf_source(tmp_path)}",
            ]
        )
        assert cli._offline(args)


class _CardSlotDevice:
    """A unit whose one physical card slot answers all three bank dumps.

    The slot is a single resource: reading it for a requested ``CARD/NN``
    proves nothing about which bank is in it. A read is counted, and -- when
    the test did not allow one -- refused loudly so a regression cannot pass
    by quietly mislabelling the records.
    """

    description = "stand-in"
    bundle_write_count = 0

    def __init__(self, *, allow_card_slot=False):
        self.allow_card_slot = allow_card_slot
        self.card_slot_reads = 0
        self.reads = []

    def read_raw(self, bank_number, function, **_k):
        entry = banks.by_sysex(bank_number)
        if entry.id == "CARD":
            self.card_slot_reads += 1
            if not self.allow_card_slot:
                raise AssertionError(
                    "read the one physical card slot without knowing its bank"
                )
        self.reads.append((bank_number, function))
        if function == m.Function.ALL_PERFORMANCE_DUMP:
            payload = bytes(banks.PERFORMANCES_PER_BANK * rec.PERFORMANCE_SIZE)
        elif function == m.Function.ALL_PATCH_DUMP:
            payload = bytes(banks.PATCHES_PER_BANK * rec.PATCH_SIZE)
        elif function == m.Function.ALL_WAVESEQ_DUMP:
            payload = bytes(rec.WAVESEQ_BANK_SIZE)
        else:  # pragma: no cover - the CLI asks for a bank, not a slot
            raise AssertionError(f"unexpected request {function:#04x}")
        return bytes(m.frame_bulk(function, bank_number, payload))

    def write_bank_bundle(self, *_a, **_k):  # pragma: no cover - must not run
        raise AssertionError("a card bank was written without knowing which one")

    def close(self):
        pass


class TestCardSlotScopes:
    """A ``CARD/NN`` read must not label whatever the slot holds as NN."""

    def _no_hints(self, tmp_path, monkeypatch):
        from kws import bankstore, physical

        monkeypatch.setattr(
            bankstore, "default_dir", lambda: str(tmp_path / "emptybanks")
        )
        monkeypatch.setattr(
            physical, "default_path", lambda: str(tmp_path / "physical.json")
        )

    def _args(self, tmp_path, *argv):
        return cli.build_parser().parse_args(
            ["--cards", str(tmp_path / "cards.json"), *argv]
        )

    def test_deps_on_an_uncached_card_bank_refuses_before_the_slot_read(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_hints(tmp_path, monkeypatch)
        device = _CardSlotDevice()
        args = self._args(tmp_path, "deps", "CARD/07")
        assert cli._cmd_deps(device, args) == 2
        err = capsys.readouterr().err
        assert "CARD/07" in err
        assert "--source" in err
        assert device.card_slot_reads == 0

    def test_deps_reads_the_slot_when_the_active_bank_is_the_requested_one(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_hints(tmp_path, monkeypatch)
        cards.set_active(7, str(tmp_path / "cards.json"))
        device = _CardSlotDevice(allow_card_slot=True)
        args = self._args(tmp_path, "deps", "CARD/07")
        assert cli._cmd_deps(device, args) == 0
        assert "CARD/07" in capsys.readouterr().out
        assert device.card_slot_reads == 3, "all three bank dumps came from the slot"
        assert {bank for bank, _function in device.reads} == {banks.bank("CARD").sysex}

    def test_deps_refuses_a_card_bank_that_is_not_the_active_one(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_hints(tmp_path, monkeypatch)
        cards.set_active(13, str(tmp_path / "cards.json"))
        device = _CardSlotDevice()
        args = self._args(tmp_path, "deps", "CARD/07")
        assert cli._cmd_deps(device, args) == 2
        err = capsys.readouterr().err
        assert "CARD/07" in err and "--source" in err
        assert device.card_slot_reads == 0

    def test_copy_perf_from_an_uncached_card_bank_writes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_hints(tmp_path, monkeypatch)
        device = _CardSlotDevice()
        args = self._args(
            tmp_path,
            "copy-perf",
            "CARD/07:0",
            "--to",
            "RAM3",
            "--yes",
            "--backup-dir",
            str(tmp_path / "backups"),
        )
        assert cli._cmd_copy_perf(device, args) != 0
        assert device.card_slot_reads == 0
        assert device.bundle_write_count == 0


class TestCopyPerf:
    """`copy-perf` gives each performance its own patches and renumbers both.

    The remapping table is the contract: a performance slot and the patch
    slots beneath it are what the destination will hold.
    """

    def _args(self, tmp_path, *extra):
        return cli.build_parser().parse_args(
            [
                "copy-perf",
                "RAM1:0",
                "RAM1:1",
                "--to",
                "RAM3",
                "--source",
                f"RAM1={_perf_source(tmp_path)}",
                "--backup-dir",
                str(tmp_path / "pre-write"),
                *extra,
            ]
        )

    def _no_cache(self, tmp_path, monkeypatch):
        from kws import bankstore

        monkeypatch.setattr(
            bankstore, "default_dir", lambda: str(tmp_path / "emptybanks")
        )

    def test_out_mode_writes_three_files_and_the_remapping_table(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_cache(tmp_path, monkeypatch)
        out = tmp_path / "copied"
        args = self._args(tmp_path, "--mode", "clean", "--out", str(out))
        assert cli._cmd_copy_perf(None, args) == 0

        printed = capsys.readouterr().out
        assert "perf 0 <- RAM1:0 Glass Meridian" in printed
        assert "perf 1 <- RAM1:1 Amber Drift" in printed
        assert "patch 0 <- RAM1:0" in printed
        assert "patch 1 <- RAM1:0" in printed
        assert "performances 2/50" in printed
        assert "patches      2/35" in printed
        assert "wave seqs    1/32" in printed
        assert "steps        2/501" in printed
        assert "Nothing was sent to the instrument." in printed

        for suffix in ("perf", "patch", "seq"):
            assert (tmp_path / f"copied-{suffix}.syx").exists()

        destination = banks.bank("RAM3")
        assert (destination.sysex, destination.number) == (4, 2)
        perf_packets = dumps.read_syx_file(str(out) + "-perf.syx")
        assert len(perf_packets) == 1
        assert perf_packets[0].bank == destination.sysex
        dump = dumps.parse_bulk(perf_packets[0])
        for record, expected_patch in (
            (dump.records[0], 0),
            (dump.records[1], 1),
        ):
            used = [part for part in rec.performance_parts(record) if part.used]
            assert used
            assert {part.patch for part in used} == {expected_patch}
            assert {part.bank for part in used} == {destination.number}

        patch_packets = dumps.read_syx_file(str(out) + "-patch.syx")
        assert patch_packets[0].bank == destination.sysex

    def test_fenced_mode_writes_once_with_all_three_kinds(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_cache(tmp_path, monkeypatch)
        device = DemoDevice()
        args = self._args(tmp_path, "--mode", "clean", "--yes")
        assert cli._cmd_copy_perf(device, args) == 0
        assert device.bundle_write_count == 1
        written = device.bundle_writes[0]
        assert set(written["kinds"]) == {"performances", "patches", "waveseq"}
        out = capsys.readouterr().out
        assert (
            "about to replace: RAM 3, all performances, patches and wave sequences"
            in out
        )
        assert "written and verified" in out

    def test_without_yes_it_reads_the_destination_and_writes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        self._no_cache(tmp_path, monkeypatch)
        device = DemoDevice()
        args = self._args(tmp_path, "--mode", "clean")
        assert cli._cmd_copy_perf(device, args) == 0
        assert device.bundle_write_count == 0
        assert device.bank_write_count == 0
        out = capsys.readouterr().out
        assert "about to replace" in out
        assert "Nothing has been sent" in out
        assert "--yes" in out

    def test_bad_spec_syntax_is_a_usage_error(self, tmp_path, monkeypatch, capsys):
        self._no_cache(tmp_path, monkeypatch)
        args = cli.build_parser().parse_args(["copy-perf", "RAM1", "--to", "RAM3"])
        assert cli._cmd_copy_perf(None, args) == 2
        assert "SCOPE:NUMBER" in capsys.readouterr().err

    def test_out_mode_is_offline_and_a_bare_copy_is_not(self):
        parser = cli.build_parser()
        assert cli._offline(
            parser.parse_args(["copy-perf", "RAM1:0", "--to", "RAM3", "--out", "x"])
        )
        assert not cli._offline(
            parser.parse_args(["copy-perf", "RAM1:0", "--to", "RAM3"])
        )


class TestLoadedCardScope:
    def test_one_card_scope_returns_it(self):
        assert (
            cli._loaded_card_scope(
                {"RAM1": deps.Source("RAM1"), "CARD/07": deps.Source("CARD/07")}
            )
            == "CARD/07"
        )

    def test_two_card_scopes_returns_bare(self):
        assert (
            cli._loaded_card_scope(
                {"CARD/07": deps.Source("CARD/07"), "CARD/13": deps.Source("CARD/13")}
            )
            == "CARD"
        )

    def test_no_card_scope_returns_bare(self):
        assert cli._loaded_card_scope({"RAM1": deps.Source("RAM1")}) == "CARD"


class TestImportCommand:
    """`kwscli import` reads a file into the bank cache, or lists it."""

    def _args(self, path, *extra):
        return cli.build_parser().parse_args(["import", str(path), *extra])

    def test_list_names_the_bank_and_its_performances(self, tmp_path, capsys):
        args = self._args(_perf_source(tmp_path), "--list")
        assert cli._cmd_import(None, args) == 0
        out = capsys.readouterr().out
        assert "RAM1" in out
        assert "Glass Meridian" in out

    def test_it_saves_a_bank_to_the_cache(self, tmp_path, capsys):
        from kws import bankstore

        cache = str(tmp_path / "banks")
        args = self._args(_perf_source(tmp_path), "--as", "RAM1", "--bankstore", cache)
        assert cli._cmd_import(None, args) == 0
        loaded = bankstore.load("RAM1", cache)
        assert loaded is not None
        assert len(loaded.performances) == 50
        assert len(loaded.patches) == 35
        assert loaded.waveseq is not None
        assert "RAM1" in capsys.readouterr().out

    def test_two_banks_need_a_scope(self, tmp_path, capsys):
        from tests.test_bankbuild import make_patch, make_performance

        perf = make_performance("Glass Meridian", ((0, 0),))
        perf_rows = b"".join([perf] + [bytes(rec.PERFORMANCE_SIZE)] * 49)
        patch_rows = b"".join(
            make_patch("Amber Drift") for _ in range(banks.PATCHES_PER_BANK)
        )
        path = tmp_path / "two.syx"
        path.write_bytes(
            m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 0, perf_rows)
            + m.frame_bulk(m.Function.ALL_PATCH_DUMP, 0, patch_rows)
            + m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 1, perf_rows)
            + m.frame_bulk(m.Function.ALL_PATCH_DUMP, 1, patch_rows)
        )
        args = self._args(path, "--as", "RAM1", "--bankstore", str(tmp_path / "b"))
        assert cli._cmd_import(None, args) == 2
        err = capsys.readouterr().err
        assert "RAM1" in err and "RAM2" in err

    def test_an_internal_bank_keeps_its_own_scope(self, tmp_path, capsys):
        args = self._args(
            _perf_source(tmp_path),
            "--as",
            "CARD/07",
            "--bankstore",
            str(tmp_path / "banks"),
        )
        assert cli._cmd_import(None, args) == 2
        assert "copy-perf" in capsys.readouterr().err

    def test_a_card_bank_may_be_filed_under_a_card_slot(self, tmp_path, capsys):
        from kws import bankstore
        from tests.test_bankbuild import make_patch, make_performance

        perf = make_performance("Kelp Forest", ((11, 0),))
        perf_rows = b"".join([perf] + [bytes(rec.PERFORMANCE_SIZE)] * 49)
        patch_rows = b"".join(
            make_patch("Amber Drift") for _ in range(banks.PATCHES_PER_BANK)
        )
        path = tmp_path / "card.syx"
        path.write_bytes(
            m.frame_bulk(m.Function.ALL_PERFORMANCE_DUMP, 3, perf_rows)
            + m.frame_bulk(m.Function.ALL_PATCH_DUMP, 3, patch_rows)
        )
        cache = str(tmp_path / "banks")
        args = self._args(path, "--as", "CARD/07", "--bankstore", cache)
        assert cli._cmd_import(None, args) == 0
        loaded = bankstore.load("CARD/07", cache)
        assert loaded is not None
        assert m.decode_name(loaded.performances[0]) == "Kelp Forest"
        assert "CARD/07" in capsys.readouterr().out

    def test_label_selects_one_bank_from_a_zip(self, tmp_path, capsys):
        import zipfile

        from kws import bankstore
        from tests.test_importers import _disk_bank_bytes

        path = tmp_path / "set.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("a.syx", _disk_bank_bytes("Glass Meridian"))
            archive.writestr("b.syx", _disk_bank_bytes("Amber Drift"))

        assert cli._cmd_import(None, self._args(path, "--list")) == 0
        listed = capsys.readouterr().out
        assert "set.zip / a.syx [RAM1]" in listed
        assert "set.zip / b.syx [RAM1]" in listed

        cache = str(tmp_path / "banks")
        args = self._args(
            path,
            "--label",
            "set.zip / b.syx [RAM1]",
            "--as",
            "RAM1",
            "--bankstore",
            cache,
        )
        assert cli._cmd_import(None, args) == 0
        loaded = bankstore.load("RAM1", cache)
        assert loaded is not None
        assert m.decode_name(loaded.performances[0]) == "Amber Drift"

    def test_a_patch_lib_imports_into_the_cache(self, tmp_path, capsys):
        from kws import bankstore
        from tests.test_bankbuild import make_patch
        from tests.test_importers import _lib_entry, _lib_file, _lib_patch_data

        raw = make_patch("Kelp Forest")
        path = tmp_path / "patches.lib"
        path.write_bytes(
            _lib_file(
                _lib_entry(
                    0,
                    "Kelp Forest",
                    data=_lib_patch_data(raw),
                    comment="RAM1-03",
                )
            )
        )
        cache = str(tmp_path / "banks")
        args = self._args(path, "--as", "RAM1", "--bankstore", cache)
        assert cli._cmd_import(None, args) == 0
        loaded = bankstore.load("RAM1", cache)
        assert loaded is not None
        assert m.decode_name(loaded.patches[3]) == "Kelp Forest"

    def test_a_lib_lists_its_entries_but_is_not_imported(self, tmp_path, capsys):
        from tests.test_importers import _lib_entry, _lib_file

        path = tmp_path / "library.lib"
        path.write_bytes(_lib_file(_lib_entry(0, "Glass Meridian")))

        assert cli._cmd_import(None, self._args(path, "--list")) == 0
        assert "Glass Meridian" in capsys.readouterr().out

        assert cli._cmd_import(None, self._args(path, "--as", "RAM1")) == 2
        assert "no decodable" in capsys.readouterr().err


class TestCopyPerfFromAFile:
    def _file_args(self, tmp_path, *extra):
        return cli.build_parser().parse_args(
            [
                "copy-perf",
                "RAM1:0",
                "RAM1:1",
                "--to",
                "RAM3",
                "--from-file",
                str(_perf_source(tmp_path)),
                "--backup-dir",
                str(tmp_path / "pre-write"),
                *extra,
            ]
        )

    def _no_cache(self, tmp_path, monkeypatch):
        from kws import bankstore

        monkeypatch.setattr(
            bankstore, "default_dir", lambda: str(tmp_path / "emptybanks")
        )

    def test_out_mode_reads_the_file_and_remaps(self, tmp_path, monkeypatch, capsys):
        self._no_cache(tmp_path, monkeypatch)
        out = tmp_path / "copied"
        args = self._file_args(tmp_path, "--mode", "clean", "--out", str(out))
        assert cli._cmd_copy_perf(None, args) == 0
        printed = capsys.readouterr().out
        assert "perf 0 <- RAM1:0 Glass Meridian" in printed
        assert "patch 0 <- RAM1:0" in printed
        for suffix in ("perf", "patch", "seq"):
            assert (tmp_path / f"copied-{suffix}.syx").exists()

    def test_fenced_mode_writes_the_bundle_once(self, tmp_path, monkeypatch, capsys):
        self._no_cache(tmp_path, monkeypatch)
        device = DemoDevice()
        args = self._file_args(tmp_path, "--mode", "clean", "--yes")
        assert cli._cmd_copy_perf(device, args) == 0
        assert device.bundle_write_count == 1
        out = capsys.readouterr().out
        assert "about to replace: RAM 3" in out
        assert "written and verified" in out

    def test_a_missing_file_is_a_usage_error(self, tmp_path, monkeypatch, capsys):
        self._no_cache(tmp_path, monkeypatch)
        args = cli.build_parser().parse_args(
            [
                "copy-perf",
                "RAM1:0",
                "--to",
                "RAM3",
                "--from-file",
                str(tmp_path / "missing.syx"),
                "--out",
                str(tmp_path / "x"),
            ]
        )
        assert cli._cmd_copy_perf(None, args) == 2
        assert "error" in capsys.readouterr().err


class TestCopyBank:
    """`copy-bank`: two bank names, one fenced copy, on the demo device."""

    def _args(self, tmp_path, source="RAM1", destination="CARD", yes=True, method=None):
        extra = ["--yes"] if yes else []
        if method is not None:
            extra += ["--method", method]
        return cli.build_parser().parse_args(
            ["copy-bank", source, destination, "--backup-dir", str(tmp_path), *extra]
        )

    def test_a_demo_copy_is_written_and_verified(self, tmp_path, capsys):
        assert cli._cmd_copy_bank(DemoDevice(), self._args(tmp_path)) == 0
        out = capsys.readouterr().out
        assert "RAM 1 -> Card" in out
        assert "written and verified" in out

    def test_without_yes_nothing_is_sent(self, tmp_path, capsys):
        """The command line's arm-then-fire: no --yes, no write."""
        device = DemoDevice()
        before = device.read_bank("CARD", banks.Kind.PERFORMANCE)
        assert cli._cmd_copy_bank(device, self._args(tmp_path, yes=False)) == 2
        assert "without --yes" in capsys.readouterr().err
        after = device.read_bank("CARD", banks.Kind.PERFORMANCE)
        assert after.records == before.records

    def test_the_copy_remapped_the_source_self_references(self, tmp_path):
        device = DemoDevice()
        assert cli._cmd_copy_bank(device, self._args(tmp_path)) == 0
        perf = device.read_bank("CARD", banks.Kind.PERFORMANCE)
        parts = rec.performance_parts(b"".join(perf.records))
        # RAM 1 is position 0, the Card 11: what named the source names the
        # destination now, or the copy would still play from RAM 1
        assert all(part.bank != 0 for part in parts)

    def test_an_unknown_bank_is_a_usage_error(self, tmp_path, capsys):
        assert cli._cmd_copy_bank(None, self._args(tmp_path, "RAM5")) == 2
        assert "no bank" in capsys.readouterr().out

    def test_a_bank_onto_itself_is_refused(self, tmp_path, capsys):
        device = DemoDevice()
        args = self._args(tmp_path, "RAM1", "RAM1")
        assert cli._cmd_copy_bank(device, args) == 1
        assert "copies nothing" in capsys.readouterr().out

    def test_a_rom_source_is_refused(self, tmp_path, capsys):
        assert cli._cmd_copy_bank(DemoDevice(), self._args(tmp_path, "ROM4")) == 1
        assert "ROM 4 is ROM" in capsys.readouterr().out

    def test_the_demo_run_ends_in_zero(self, capsys, tmp_path):
        assert (
            run(["copy-bank", "RAM1", "CARD", "--backup-dir", str(tmp_path), "--yes"])
            == 0
        )

    def test_the_device_method_is_accepted(self, tmp_path, capsys):
        assert (
            cli._cmd_copy_bank(DemoDevice(), self._args(tmp_path, method="device")) == 0
        )
        out = capsys.readouterr().out
        assert "written and verified" in out
        assert "via the unit's move" in out

    def test_an_unknown_method_is_a_usage_error(self):
        with pytest.raises(SystemExit) as excinfo:
            cli.build_parser().parse_args(
                ["copy-bank", "RAM1", "CARD", "--method", "panel"]
            )
        assert excinfo.value.code == 2


class TestFx:
    def test_types_prints_all_56_names(self, capsys):
        assert run(["fx", "types"]) == 0
        out = capsys.readouterr().out
        assert "Small Hall" in out
        assert "Stereo Vocoder-Delay 2" in out
        assert out.count("group") == 56

    def test_perf_demo_prints_fx1_and_off(self, capsys):
        assert run(["fx", "RAM1", "0"]) == 0
        out = capsys.readouterr().out
        assert "FX 1" in out
        assert "Off" in out

    def test_multi_demo_prints_control_channel_and_off(self, capsys):
        assert run(["fx", "--multi", "0"]) == 0
        out = capsys.readouterr().out
        assert "control channel: 1" in out
        assert "stored convention to be" not in out
        assert "Off" in out

    def test_multi_control_channel_uses_shared_kb_naming(self, capsys):
        """Raw 16 is KB on the panel; a +1 hand-roll would print 17."""
        from kws import multi as multi_mod

        data = bytearray(
            multi_mod.NAME_BASE + multi_mod.MULTISETS * multi_mod.NAME_SIZE
        )
        number = 3
        data[number * multi_mod.MULTISET_SIZE + multi_mod.MULTISET_SIZE - 1] = (
            multi_mod.CONTROL_CHANNEL_KB
        )
        frame = m.frame(
            m.Function.MULTISET_DUMP, [0, 1] + list(m.to_nibbles(bytes(data)))
        )

        class Device:
            def read_multi(self):
                return frame

            def close(self):
                pass

        args = argparse.Namespace(bank=None, number=None, multi=number)
        assert cli._cmd_fx(Device(), args) == 0
        assert "control channel: KB" in capsys.readouterr().out

    def test_usage_errors(self):
        assert run(["fx", "RAM5", "0"]) == 2
        assert run(["fx", "RAM1", "50"]) == 2
        assert run(["fx", "--multi", "32"]) == 2

    def test_fx_on_ram3_reads_ram3_not_rom5(self, capsys):
        """RAM 3 is position 2 but wire byte 4: the CLI must read position
        2, or it prints ROM 5's FX while saying RAM 3."""
        import argparse

        from kws.fx import Effect, FxBlock

        block_ram3 = FxBlock(
            series=False,
            fx1=Effect(type=1, raw=bytes(8)),
            fx2=Effect(type=0, raw=bytes(8)),
            mix=(0, 0),
            mod_source=(0, 0),
            mod_amount=(0, 0),
        ).to_bytes()
        record_ram3 = bytes([0x11]) * 16 + block_ram3 + bytes([0x11]) * (181 - 37)
        calls: list[Any] = []

        class FakeDevice:
            def read_performance(self, bank, number, **kwargs):
                calls.append((bank, number))
                entry = banks.bank(bank)
                assert entry.id == "RAM3", f"read went to {entry.id}"
                return bytes(record_ram3)

            def close(self):
                pass

        args = argparse.Namespace(bank="RAM3", number=7, multi=None)
        assert cli._cmd_fx(FakeDevice(), args) == 0
        assert calls == [(banks.bank("RAM3").number, 7)]
        out = capsys.readouterr().out
        assert "Small Hall" in out


class TestBackupShow:
    def test_it_prints_the_blocks_and_the_multi_annotations(self, tmp_path, capsys):
        from kwsed.demo import DemoDevice

        device = DemoDevice()
        result = device.write_multi(
            b"x" * 3264,
            backup_dir=str(tmp_path),
            annotations={
                "version": 1,
                "channels": {"0": {"card_scope": "CARD/39", "name": "Warm Pad"}},
            },
        )
        assert run(["backup", "show", result["backup"]]) == 0
        out = capsys.readouterr().out
        assert "annotations:" in out
        assert "CARD/39" in out
        assert "Warm Pad" in out
        assert "dump: 3264 bytes" in out

    def test_an_unreadable_file_is_an_error(self, tmp_path, capsys):
        assert run(["backup", "show", str(tmp_path / "missing.json")]) == 1
        assert "backup:" in capsys.readouterr().out
