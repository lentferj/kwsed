<!--
SPDX-License-Identifier: GPL-2.0-or-later
SPDX-FileCopyrightText: Copyright (C) 2026  kwsed contributors
-->

# TODO

*What* is open. *How* to resolve it, and where every transcribed number came
from, is in [docs/RESOLUTION_NOTES.md](docs/RESOLUTION_NOTES.md).

---

## 1. Which bank a Bank Select actually reaches — RESOLVED

**Status:** resolved from Korg's documentation (Player's Guide §4.8 and
Reference Appendix 3 §1.3). `select` is no longer a best effort.

The SR's twelve banks are six MIDI banks addressed by CC32 (LSB) 0-5; CC0
(MSB) is always 0; each MIDI bank holds two internal banks of 50, so
Program Change 0-49 selects the first and 50-99 the second:

- RAM1  -> CC32=0, PC base 0
- RAM2  -> CC32=0, PC base 50
- RAM3  -> CC32=2, PC base 0
- ROM4  -> CC32=2, PC base 50
- ROM5  -> CC32=3, PC base 0
- ROM6  -> CC32=3, PC base 50
- ROM7  -> CC32=4, PC base 0
- ROM8  -> CC32=4, PC base 50
- ROM9  -> CC32=5, PC base 0
- ROM10 -> CC32=5, PC base 50
- ROM11 -> CC32=1, PC base 0
- CARD  -> CC32=1, PC base 50

The SR has no patch mode: a Program Change always selects a Performance (or
a Multiset in Multi mode), never a patch, so `select()` refuses a patch
slot. The SR's "Bank Select" MIDI-receive parameter must be ON for this to
work; kwsed cannot read it.

---

## 2. The record interiors: references done, parameters not

**Status:** the parts that matter for building banks are **done**; the rest
is open.

**Decoded and verified** (see docs/BANK_BUILDER.md and
docs/RESOLUTION_NOTES.md section 9): a performance's 8 parts and the patch
each points at; a patch's 4 oscillators and the wave or wave sequence each
names; the wave sequence bank's 32 headers, shared pool of 501 steps, and
names. `kws/records.py` reads and rewrites exactly those fields.

**Still open:** everything else. A performance's 21 effect bytes, a patch's
74 settings bytes and the bulk of each 84-byte oscillator, and most of a
wave sequence step. kwsed copies them verbatim and does not interpret them,
which is enough to build banks and not enough to edit sounds.

**Blocked on:** nothing but effort. The method that worked is in the
resolution notes: derive a candidate structurally from many records, then
check it field by field against Edisyn, which reads the same records. Do not
guess offsets from plausible-looking values -- a byte that happens to fall
in 0-127 proves nothing, and an early reading here was wrong in exactly that
way.

---

## 3. The unit decides whether a bank request returns performances or patches

**Status:** understood, handled, not fully explained.

One request code asks for a bank; the unit answers with an all-performance
dump or an all-patch dump. kwsed reads the kind from the reply, so this is
not a bug — but **what** decides it is unknown. Most likely the unit's
current mode.

**Blocked on:** the same desk session as item 1. Switch the unit between
Performance and Patch mode and repeat one bank request each way.

---

## 3b. Multi mode — the request code is 0x06, SOLVED 2026-09-12

**Status:** resolved from Korg's own documentation.

The Multi Mode Setup Dump Request is **`0x06`** and takes no argument. One
request draws three replies -- `0x55` Multi Mode Setup, `0x5E` Expanded and
`0x62` SR Expanded -- which appendix 4 says always travel together. Only the
last carries all 32 Multisets. `WavestationBridge.read_multi` sends it and
returns that one.

Verified on the unit: 7563 bytes, 3777 decoded, and Multiset 1 reads as
channels 1-16 pointing at RAM 1 performances 0-15 at full level.

The earlier guess of `0x32` was wrong, and wrong for an instructive reason:
it came from the convention that a request sits 0x30 below its dump, which
holds for four of the five pairs that were visible and does not hold here.
The documented requests are 0x06, 0x07, 0x08, 0x0C, 0x0E, 0x0F, 0x10, 0x19,
0x1C and 0x1D -- all in the 0x0x and 0x1x range, with no arithmetic relation
to their dumps at all.

---

## 3c. Single-object reads: slow, and still not explained

**Status:** open. It blocks single-patch *writes*, and nothing else.

A whole-bank read works every time. A single patch read (`0x10` request,
`0x40` reply) does not, and measurement has narrowed it without settling it.

**What is established:**

* The unit answers a single patch request after about **9.9 seconds** --
  consistently, to two decimal places, for 861 bytes that take a third of a
  second on the wire. Five requests in a row, all answered, all at 9.89s.
* `SINGLE_OBJECT_TIMEOUT` is therefore 15 seconds. The old value was 2, so
  every reply was cut off and then arrived during the *next* request, which
  is how a read of Card 12 came back holding the patch from Card 3 and why
  the whole thing looked erratic rather than merely slow.
* The replies are correct when they come: the bank and number bytes name the
  slot that was asked for, and the data decodes.
* The timeout is now configurable (`kws.config.load_single_object_timeout`,
  default 15 s, commit `bde82e9`). That removes the tuning problem, not the
  unexplained read, so this item stays open.

**What is not:** the same slot answers five times running in one session and
not at all in the next, with the same request, the same gap and a 14-second
window. It is not per-slot, it is not the gap between requests, and it is
not the timeout. Something about the unit's state decides it and that
something has not been found.

**Blocked on:** an explanation. Worth trying at the desk: whether the unit's
current mode or edit level decides it, since a single patch dump is
documented to land in the edit buffer and the Edit Patch level is where a
patch is selected. Do **not** work around it by accepting any patch dump
that arrives -- an answer to an abandoned request is indistinguishable from
the right one, which is the mistake that produced the wrong-slot reads.

**Not blocked:** whole-bank reads and writes, which are verified and work.

---

## 4. The single-performance dump has never been requested from the unit

**Status:** open (code path exists, hardware-unverified).

`dumps.parse_performance()` decodes function `0x49` correctly from a file.
`WavestationBridge.read_performance()` now sends the request and waits for a
matching reply, but it has not been exercised against a real unit, so the
request/reply form is still unconfirmed on hardware.

**Blocked on:** hardware time. Low value while item 2 stands — a performance
whose interior is undecoded is 181 bytes and a name, which the bank dump
already gives.

---

## 5. `SEND_GAP` is a guess

**Status:** open, low priority.

`kws/bridge.py` sets `SEND_GAP = 0.010`, inherited from the sibling
projects, where it is also a guess. It is labelled as such at the point of
use. `DUMP_TIMEOUT = 20.0` is *not* arbitrary — a patch bank is nearly 30 kB
on the wire, about eight seconds at 31250 baud before the unit's own delay —
but it has not been measured either.

**Blocked on:** nothing but the wish to measure rather than assume.

---

## 5b. The bank write — DONE 2026-09-12

**Status:** resolved against the hardware.

A built patch bank was written to the Card and read back identical: 14910
decoded bytes, no differences, all eight patches present. python-rtmidi
cannot send a message that size on ALSA, so `kws/alsa.py` does it in
256-byte sequencer events paced to the wire.

The first attempt is the part worth remembering. It reported success and
stored a stream with 672 bytes missing from the middle -- every patch after
the sixth shifted earlier by 336 bytes, the tail lost -- because the whole
29828 bytes went out in 0.00 seconds and the interface dropped what it could
not hold. Nothing errored. The read-back comparison caught it, which is the
only reason it was noticed at all.

**Still to do:** the performance and wave-sequence banks have not been
written, only patches. Same path, same fence.

---

## 6. Writing: one operation, fenced

**Status:** done for whole banks; deliberately limited.

kwsed writes in exactly one place, `WavestationBridge.write_bank`, and it
replaces a whole bank. Four banks accept it -- RAM 1-3 and the Card -- which
kwsed's own table and Edisyn's `getWriteableBanks()` independently agree on;
the eight ROM banks are refused before anything is read or sent.

The fence, which is the rule for any destructive feature added later:

1. A modal **arm-then-fire** screen (`SendScreen`) or, on the command line,
   `--yes`. Opening sends nothing; arming sends nothing; firing is a
   *different* key and works only while armed.
2. **Never one keystroke from the browser.**
3. **Back up first, unconditionally.** The destination is read in full and
   written to a file before a byte goes out; if that read fails, nothing is
   written. Backups use the family envelope, and each block is the exact
   System Exclusive message a `.syx` file holds, so they can be restored by
   any tool including the instrument's own front panel.
4. **Say what is about to be destroyed, by name.** "Card" means nothing; the
   names it is about to replace mean everything.
5. **Verify by reading back and comparing**, and report a mismatch rather
   than claiming success -- a bulk dump is unacknowledged.

`kwscli backup save` reads a bank into an envelope and `kwscli backup
restore` writes it back through the same fence; both are behind `--yes`.

**Still not done:** writing a single performance or patch rather than a
whole bank. It is not a dict to widen: it is a new destination and gets the
same fence.

---

## 7. The catalog cannot tell a stale name from a changed one — FIXED

**Status:** **fixed 2026-11-06.** `kws/catalog.py` keeps one wording for
each meaning (`disagreement_words`), picked by `Bank.writable`, with the
same strings x5ded uses: "saved over the factory preset" against RAM 1-3
and the Card, "the printed list is wrong; the unit is right" against the
eight ROM banks.

**What actually changes on screen.** The browser's detail line now says
which it is whenever the slot it shows differs, instead of reaching
"read only" and stopping there; the status after `r` or a scan names the
meaning beside the count ("3 differ: saved over the factory preset");
`kwscli dump` and `kwscli list` print a `*` and, when any is shown, a
line under the table saying what it means for that bank; the Device
report and the help carry the same two sentences. Live names (T4) feed
the unit side and the scan (T8) reads bank by bank through the same
`_adopt`, so both land on the correct bank kind automatically.

A name read from the unit that disagrees with the catalog gets a `*`. In a
**ROM** bank that means the catalog is wrong. In **RAM or the Card** it
means somebody saved their own work, which is not an error at all. kwsed
marks both the same way.

---

## 8. A built bank dropped the sequences its sequences quote — FIXED

**Status:** **fixed 2026-09-20.** Was the most severe thing on this list:
the bank builder produced a file that played wrong and reported success.

A wave sequence's step carries a `wave` field. Below `rec.ROM_WAVE_BASE`
(32) it does not name a wave -- it names *another wave sequence in the
same bank*, which the step plays in place of a sample.
`deps.walk_sequence` already collected those into `quotes`, documented as
"must travel with it", and **nothing read the field**. So the builder
neither pulled a quoted sequence into the plan nor renumbered the
reference when it copied the step, though it renumbered the same kind of
reference in a patch.

**How common, measured.** Across the 828 `.syx` files under
`~/Dokumente/SYNTHS/WavestationSR`: 657 wave-sequence banks, 15679
non-empty sequences, **1752 of them (11.2%) quoting another**, in 453 of
the 828 files. Ordinary practice, not an edge case -- quoting is how a
long sequence is assembled from short ones.

**What it cost.** Building from six patches of one such file gave a bank
holding 36 step references to slots the build had zeroed (silence) and 21
to slots holding an unrelated sequence (the wrong sound). Every one is a
silent failure: the file is well-formed, the checksum is right, and the
read-back after a write compares equal, because the bytes that went out
are the bytes that came back. It is the content that was wrong, which is
the one failure the write fence cannot catch.

### What the fix is

* `walk_sequence` takes the `bank_id` it is walking, so a quote is a real
  `SequenceId` instead of `(None, n)` -- the other half of what was item
  12.
* `deps.quoted_closure` expands a set of wanted sequences to include
  everything they quote, transitively, with a `seen` set because quoting
  can be circular. `closure` and `plan` both go through it, so a quoted
  sequence costs a slot and its steps count against the budget.
* `build` renumbers each copied step's `wave` through `sequence_map` when
  it is below `ROM_WAVE_BASE`, exactly as the patch loop renumbers an
  oscillator's reference, and raises rather than writing a stale number if
  the plan somehow did not carry it.

### And one thing the fix exposed

Relocation was keyed `(source bank, step)`. Two *wave banks* reached
through one source share that key, resolve to the single wave sequence
bank a `Source` holds, and so walked identical steps -- which meant one
physical step in the destination shared by two sequences that need
*different* quote targets. Whichever was written second took the other's.
The key is now `(source bank, wave bank, step)`, and `plan`'s step budget
counts in the same units so it cannot disagree with what the build shares.

Invisible before this item: with the quote never renumbered at all, both
sequences were equally wrong, so sharing the step cost nothing.

### Verified

Across the whole library: 347 source banks with quoting built, **7634
quoting steps in the built output, all 7634 landing on the sequence they
quoted**, none on a zeroed slot. `tests/test_bankbuild.py` carries
`TestASequenceThatQuotesAnother`; each of the four fixes was reverted in
turn to confirm a test fails without it.

---

## 8b. `walk_sequence` raised on a link past the end of the pool — FIXED

**Status:** fixed 2026-09-20, found while verifying item 8.

Three files of the 828 -- `Soft1.syx` and `PacificWinds.SYX` -- end a
chain with a forward link of `0x0700` rather than 0, in wave sequence
banks that are otherwise perfectly well formed: 8784 bytes, all 32 headers
in range. `walk_sequence` stopped on a link of 0, on a step already seen
and at the size of the pool, but not on a link past the end, so it raised
out of `records.step` and took the bank builder with it.

It now stops, as it does for the other three cases. Whatever wrote those
files, the instrument evidently stops there too.

---

---

*Items 9 onward came from a code review by MiMo V2.5 Free on 2026-09-19.
Each has been checked against the code; the verdict line says what that
check found. Three did not survive it.*

---

## 9. `dumps.read_syx_file` does not close the file it opens

**Status:** closed 2026-11-06 — uses `with open(...)` now. **Verified.**

`raw = open(path, "rb").read()` at `kws/dumps.py:187`. Called per `.syx`
by `extract_catalog`, `build_bank`, `deps.load_syx` and `cli._cmd_send`.

The review says a glob of 50 files leaks 50 handles; on CPython it does
not -- the handle is refcounted shut as the expression ends, which is why
this has never been felt. It is still wrong: it relies on a detail of one
implementation, and it raises `ResourceWarning` under `-W error`, which is
how the test suite should be run.

**Blocked on:** nothing. `with open(path, "rb") as handle: raw = handle.read()`.

---

## 10. `identity_reply_fields` does not range-check the manufacturer byte

**Status:** **rejected as stated.** The case cannot occur; a different one
can.

The review asks for a check that `data[5] < 0x80`. A byte of 0x80 or above
cannot appear inside a SysEx message: 0xF7 ends it and any other status
byte aborts it, so rtmidi never hands one over, and the function has
already required `data[0] == F0` and `data[-1] == F7`. The check would
never fire.

The real gap in that function is a different one the review did not
reach: an MMA *extended* manufacturer ID is three bytes beginning `00`, so
for such a device `data[6]` and `data[7]` are not family bytes and the
`family` field is meaningless. It costs nothing here -- every caller
branches on `is_korg`, which a leading `00` fails -- so this is a note
rather than a fix.

**Blocked on:** nothing; nothing to do. Kept so the next reader does not
re-raise it.

---

## 11. `config._update` escapes only `\` and `"` for TOML

**Status:** closed 2026-11-06 — config module is now a vinsynlib shim; escaping lives in the library.

`kws/config.py:82`. TOML basic strings also interpret `\n`, `\t`, `\r`,
`\b`, `\f` and `\uXXXX`, so a value containing one would not survive a
round-trip. The only strings written are MIDI port names and bank ids;
ALSA will not produce a port name containing a control character.

Worth fixing because it is three lines and the failure would be baffling,
not because it is going to happen.

**Blocked on:** nothing.

---

## 12. `walk_sequence` did not know which bank it is walking — FIXED

**Status:** **fixed 2026-09-20**, with item 8, whose root it was.

`deps.walk_sequence` returns `SequenceChain(bank_id="", ...)` at
`kws/deps.py:108` and, four lines above, appends `(None, info["wave"])` to
`quotes`, whose declared type is `SequenceId = Tuple[str, int]`. Both are
the same omission: the function is handed a bare `Sequence[int]` and has
no way to say which bank it came from, so it fills in a placeholder twice.

The review calls this cosmetic because the callers set the bank from their
own context. They do for `bank_id`. Nobody sets it for `quotes`, because
nobody reads `quotes` at all -- which is item 8.

`walk_sequence` now takes `bank_id`, defaulting to the empty string for
callers that want only the step list, and fills in both the chain's bank
and its quotes from it.

---

## 13. `Function.SINGLE_PERFORMANCE_REQUEST` is defined but never sent — RESOLVED

**Status:** resolved. `WavestationBridge.read_performance()` in
`kws/bridge.py` sends `single_performance_request()` (`0x19`) and waits for
the matching `PERFORMANCE_DUMP`. The earlier "no caller" note is stale.

**Blocked on:** nothing. (Hardware verification of the single-object read
behaviour remains tracked under TODO 4 / 3c.)

---

## 14. `patch_dependencies` annotated a 3-tuple list as `List[SequenceId]` — FIXED

**Status:** **fixed 2026-09-20**, but **not the way the review proposed.**

The review has the symptom right and the remedy backwards. It suggests
`SequenceId` was never updated to match the 3-tuple. It should not be:
`SequenceId = Tuple[str, int]` is correct for `SequenceChain.quotes` and
for `walk_sequence`'s local, which are genuinely `(bank, sequence)`.
Widening it to three elements would mis-type both.

The actual defect is narrower -- one local annotation, `out: List[SequenceId]`
at `kws/deps.py:122`, inside a function whose signature correctly says
`List[Tuple[str, int, int]]` and which appends
`(bank_id, wave.bank, wave.wave)`. The annotation is simply wrong about
its own variable.

Fixed by correcting that one local annotation. `SequenceId` is unchanged,
and the three-element key now has a name of its own, `deps.SequenceKey`,
because item 8 made the distinction load-bearing rather than decorative.

---

## 15. `deps.WAVESEQ_DUMP` duplicates `Function.ALL_WAVESEQ_DUMP`

**Status:** **rejected.** The premise is false.

The review states that `deps.py` "already imports `messages as m`". It
does not -- `kws/deps.py` imports `records as rec` and nothing else from
the package. The local `WAVESEQ_DUMP = 0x54` exists precisely so that the
dependency walker does not depend on the message layer, which is a
sensible direction for the dependency to run.

There is a smaller oddity the review did not catch: the constant is
defined at line 216, *after* its use at line 207. That is legal, since the
use is inside a function body, but it reads as a mistake. Move it up.

**Blocked on:** nothing; move the constant, keep it.

---

## 16. `data_dir()` is implemented twice

**Status:** open, cosmetic — closes with the backup-envelope binding (T5): `data_dir()` will be unified when `kws/backup.py` becomes a shim over `vinsynlib.backup`. **Verified** -- `kws/favorites.py:79` and
`kws/backup.py:71`, same platform rules, independently written.

They do agree today. The reason to merge them is that the next change to
the rules will be made in one of the two.

**Blocked on:** nothing.

---

## 17. The `Unit` test double answers patch requests only

**Status:** FIXED (T6).

`tests/test_write.py` intercepts `BULK_REQUEST` and always replied with
`ALL_PATCH_DUMP`, so `write_bank` was exercised for one kind of three while
the kinds differ in dump function, record size and count -- and the bug
fixed in `5cdaa21` was precisely a kind that defaulted to patch when it
should not have.

The double now answers `ALL_PATCH_DUMP` (`0x4C`), `ALL_PERFORMANCE_DUMP`
(`0x4D`) and `ALL_WAVESEQ_DUMP` (`0x54`), stores what it is sent per
`(wire bank byte, dump function)`, and can refuse a dump function (Data
Load Error) or go silent, so the read-back and abort paths are exercised
for all three kinds.

---

## 18. `from_nibbles` drops a trailing odd byte without saying so

**Status:** open, by design, agreed. **Verified** -- `range(0, len - 1, 2)`
at `kws/messages.py:248`. The instrument always sends an even count, so
this only fires on a truncated file, where it silently shortens the last
record rather than reporting the truncation.

The strict per-nibble range check immediately below raises on bad data; an
odd *length* is bad data of the same kind and is the one case that passes
quietly. Raising there would be more consistent than the docstring note
the review suggests.

**Blocked on:** a decision on which way -- raise, or warn.

---

## 19. Test coverage gaps noted by the review

**Status:** open, minor.

* `walk_sequence` with a self-loop (step 0's forward link at step 0).
* `from_nibbles` with a nibble of exactly `0x0F`, the upper boundary of
  the strict check.
* `write_bank` for performance and wave-sequence kinds (covered now — see
  item 17).

The fourth the review lists, `identity_reply_fields` with a manufacturer
byte at or above `0x80`, is not worth a test: item 10 explains why the
input cannot occur. A test for a state the transport cannot produce
asserts only that the test double can produce it.

**Blocked on:** nothing but writing them.

## 20. `tests/test_bankbuild.py` sets `first = step` and never uses it — FIXED

**Status:** resolved 2026-10-03. The fixture now returns the start step and
asserts on it; see `TestTheHeaderSaysWhereAChainStarts` in
tests/test_bankbuild.py. The F841 suppression is gone.

```python
first = step  # in make_waveseq
for k, wave in enumerate(waves):
    at = r.STEP_BASE + step * r.STEP_SIZE
```

`step` is the running counter the loop below advances, and `first`
snapshots it once before the first iteration — so it holds the step a
chain *starts* at, which is exactly the thing a wave-sequence fixture
ought to be checking. Nothing reads it. Ruff reports it (`F841`), and the
`per-file-ignores` entry for the file is there to say so.

It was kept rather than deleted, because a dead local that looks like the
remains of an assertion is evidence, and deleting the line would remove the
evidence without answering the question. Two ways out, and the second is
the better one:

* delete it, if the fixture genuinely has nothing to say about where a
  chain starts; or
* **assert on it** — that a sequence's header links to the first step its
  chain occupies. That is a real property of the format, and it is already
  what `plan()` and `build()` assume. `test_relocated_sequences_keep_their_steps`
  walks the chain but never checks the header that starts it.

This is the only suppression in the tree that records a question about a
test rather than a choice about the linter, which is why it is written
down here instead of being resolved by deleting a line.

**Blocked on:** nothing but deciding, and then writing the assertion.

## 21. `messages.object_request` is never called — FIXED

**Status:** resolved 2026-10-03. Deleted, along with the `OBJECT_REQUEST`
alias it existed to justify. `single_patch_request` says what it is.

`object_request(bank, number, channel)` has no call site outside
`kws/messages.py`, and it does exactly what `single_patch_request` does --
`OBJECT_REQUEST` is `0x10` and `SINGLE_PATCH_REQUEST` is `0x10`, the same
code under two names. So it is a second spelling of a request the project
already has a correctly named builder for.

vulture does not flag it, because vulture reports unused *module-level
definitions* only at a confidence this file sits below; a public function
in a library module reads as an API rather than as litter.

Two ways out:

* delete `object_request`, and with it the `OBJECT_REQUEST` alias, since
  `single_patch_request` says what it is and nothing calls the other; or
* keep it, if a generic per-object request is expected to be used once a
  single-performance request is implemented -- see item 4, which is still
  open and would need `SINGLE_PERFORMANCE_REQUEST` (0x19) rather than
  this.

Deleting it is the tidier of the two, and the alias it drags out with it
is the thing most likely to be read as meaning something else later.

**Blocked on:** nothing but the decision.

## 22. The MidiQuest `.sqs` format — RESOLVED (shared reader adopted)

**Status:** resolved. `kws/soundquest.py` now parses the IFF container via
the shared `vinsynlib.sysex` `.sqs` reader (both banked and listed dialects)
and keeps only the Korg Wavestation SysEx filter (`kws/importer_sqs.py`
remains a thin wrapper). MidiQuest-native bodies that carry no Korg SysEx are
still reported as unsupported, but the container decoding is no longer
kwsed-specific.

**Blocked on:** nothing.

## 23. The HCard card-name: not in the `0x51` dump — read path closed, writing parked

**Status:** resolved negatively on hardware (2026-11-12); the dead read path
has been removed. Write path designed, not built.

The card name is **not readable** over MIDI, and that is now established
rather than suspected:

- The System Setup dump (`0x51`) is exactly the 34-field `system` structure
  of Reference Appendix 4 §5.8 and has no name field.
- The bench probe (2026-11-12, SR, global channel 5) read the `0x51` dump
  and confirmed it: 34 bytes of small parameter values, not ASCII. Sending a
  Parameter Change to set the card name did not change the dump either.
- The accompanying expanded dumps (`0x5C`, `0x61`) are 20 and 9 bytes
  (§5.9, §5.10) and have none either.
- The dump-request list (§1.1) has **no parameter-read request**.
- `CARD_NAME` exists only as **parameter #1** in the parameter table
  (§5.15), and Parameter Change (`0x41`) is a *set* message. Appendix 3
  lists no parameter-change transmission, so the SR never reports it.

`CARD_NAME_OFFSET`, `CARD_NAME_LEN`, `read_card_name()` and
`tools/probe_card_name.py` were therefore dead code and have been removed
(commit `6c91ecb`).
The archive identifies a bank by **content digest** plus first-slot
fingerprints (item 25), with a local label (`cards.json` `label`) for
anything the user wants to name.

**Writing** it is documented: Appendix 4 §2.1.17 — function `0x41`,
parameter #1, the value as 7-bit ASCII with `0x7F` = space and a NUL
terminator, up to 15 characters. `frame(0x41, [1, 0, *ascii, 0])` is the
whole message. Before shipping, two things need a real unit: whether a
Parameter Change commits the name to the card (the NAME page auto-saves on
exit; a parameter change never "enters" the page), and that there is **no
read-back and no backup** — the old name cannot be read, so the operation is
not automatically reversible. The HCard's Dynamic Update may also rewrite
the name on a bank switch.

**Blocked on:** a separate write-verification session. Writing the card name
is a card write, outside the read-only HCard session.

## 24. HCard write protection is invisible to the synth

**Status:** documented, deliberately not implemented here.

An HCard bank can be write-protected on the card itself, and the
Wavestation cannot see that flag. A write to a protected bank fails its
read-back comparison, so `write_bank` reports a mismatch rather than
success. The browser should eventually say "the card may have this bank
write-protected" when that happens, instead of only the generic mismatch.

This is about writing *to* an HCard bank, which is the same `CARD` fence
kwsed already has. No part of the read-only HCard support changes it.

**Blocked on:** a separate write-verification session, deliberately outside
this one.

## 25. Which HCard bank is active cannot be read — identify by content

**Status:** implemented — fec2c49 (content digest and digest resolution in
`kws/cards.py`), 9f97d16 + 550eafd (verification, active-bank marker and
switch prompt in the app), and the `kwscli cards` output this item
describes. The original design text is kept below.

Neither the SR nor kwsed can see which of the forty banks is in front of the
synth: the card name is unreadable (item 23), the SR's `CURRENT_BANK` /
`CURRENT_PROG` parameters are write-only in the documented SysEx, and the
HCard itself has no MIDI. The active bank is a property of the card's front
panel. The workable mechanism is therefore **evidence plus assertion**:

1. **Content digest.** At capture, hash the decoded performance and patch
   dumps (e.g. SHA-256 over both payloads) and store the digest with the
   bank in `cards.json`. A fresh read can then be matched against every
   captured bank without trusting the (unreadable) name.
2. **Verification against the asserted bank.** `C` on a card sub-bank row
   passes the row number as the expected bank, as the sweep already does.
   Compare the digest with that bank's stored digest:
   - match -> confirmed;
   - matches a *different* captured bank -> the card is on that bank (or
     the two are identical); say so and file accordingly;
   - no match -> new or changed content; file under the asserted number and
     mark it **unverified**.
3. **Active-bank marker.** Remember the last confirmed/asserted bank and
   mark it in the pane. A later read whose digest no longer matches the
   stored digest means the bank changed since capture (or a different bank
   is active); say which, rather than silently trusting the row.
4. **"Switch on the HCard" prompt.** When the user acts on a card row that
   is not the known-active bank, say so and ask them to select that bank on
   the HCard first — it cannot be switched remotely. The sweep already
   works this way; this generalises it to single actions.

**Only open point:** the recorded limit — two banks captured with identical
content are indistinguishable by digest and `resolve_by_digest` returns
`None` for them rather than guessing (docs/HCARD.md §6, "Limits"). A bank
never captured cannot be identified and a bank edited on the unit no longer
matches its stored digest are inherent to the evidence scheme and are stated
in the UI, not open work.

**Blocked on:** nothing. It is read-only and covered by the existing
doubles in `tests/`.

## 26. Multiset selection and the browser view — hardware check pending

**Status:** implemented; the mode switch is sent, the select frame itself
still awaits a unit check.

The 32 Multisets are now browser rows (keys `m` / `e`): `m` reads the SR
Expanded Multi Mode Setup (`0x06` → `0x55`, `0x5E`, `0x62`) and jumps to
them, `⏎` makes one current, and `e` edits it as a 16-channel table whose
write goes through the existing fenced `write_multi` (backup + read-back).

A Program Change selects a Performance only in Performance mode; in MULTI
mode it selects a Multiset. Selecting a Multiset therefore first sets the
MIDI mode to MULTI, and selecting a Performance first sets it to POLY,
using a Parameter Change for global parameter 4 (Reference Appendix 4
§2.1.14/§5.12; the value travels as ASCII, so mode 2 is `04 00 2B 32 00`,
the same bytes Ardour's Wavestation SR MIDI name document carries). No
memory is written.

The **select** message itself is documented (Reference Appendix 4
§2.1.20/§2.1.21: `0x5B` for 0-15, `0x63` for 16-31) and still wants a
confirmation on the unit: select a Multiset from the browser and see it
become current.

Also confirm the editor's write round trip on hardware when the separate
write session happens: the `0x62` dump is sent by `write_multi`, which
already backs up and verifies.

## 27. Import formats: SoundDiver wave sequences and multisets

**Status:** open; wave sequences decode, multisets remain. The reader has
been split into format-specific modules (`importer_syx/midi/sqs/lib/container`,
commit `b24f7d2`); this item is about missing formats, not file layout.

`kws/importers.py` reads whole banks and single objects from raw SysEx,
Standard MIDI files, SoundQuest `.sqs` (embedded Korg SysEx) and Edisyn bank
dumps. `kwscli import` files a bank in the cache and
`kwscli copy-perf --from-file` imports one performance with its dependent
patches, compacted and remapped.

* **SoundDiver `.LIB`** (`kws/sounddiver.py`) walks the `MROF`/`BLSS` chunks
  and the `LENT` blocks. Patch entries are `74 + 84*n` bytes for 1, 2 or 4
  oscillators (158/242/410); the common section is split around a two-byte
  piece and the stored oscillator blocks use the adaptation's byte order.
  A 2-oscillator patch stores raw oscillators 0 and 2. Performance entries
  are `37 + 16*n` bytes (53..165): a 21-byte common in a fixed order, the
  `n` used parts as full 18-byte records, then two-byte placeholders for
  the rest. `RAM1-NN` comments select the slot; duplicate slots keep the
  last entry.
* A recursive cross-check against the 409 `.syx` files under
  `WavestationSR` validated the layout: of the `AllBanksSoundDiver.LIB`'s
  55 four-oscillator patches, 42 bodies match a source patch exactly; 46
  of 55 one-oscillator and 98 of 99 two-oscillator commons match; 276 of
  288 performance entries have their used parts match a source performance
  (141 also have an identical common). The rest are edited versions, so
  the LIB is a favourites/merge library, not a byte-identical bank dump.
* **Wave sequences** (the `16 + 16*n` LIB entries) are now assembled
  into the bank's wave-sequence bank: the last entry per `RAM1-NN` slot
  wins, relative step links are rewritten into the shared 501-step pool,
  loop bytes and names are copied. `copy-perf` therefore works for
  performances whose sequences are in the LIB's RAM1 bank; references to
  another sequence bank still need that bank supplied.
* **Multisets** are not present in the example libraries and are not
  converted; if a LIB with multiset entries appears, a sample is needed
  before decoding them.
* **All Data dumps** (`0x50`) are decoded into the two RAM banks the
  documented structure carries. The six bank blocks are fixed size, so
  the prefix is derived from the payload length and checked (the example's
  is 1813 bytes). A payload with a different shape is refused.
* **MidiQuest-native `.sqs` bodies** are skipped; bodies that carry Korg
  SysEx are read.



* **FAT12 disk images (`.img`) and `.zip` archives** are now supported
  as import sources: their contained `.syx`/`.mid`/`.bnk` banks are
  imported with disk/file/bank labels. KryoFlux `.7z` flux archives are
  not decoded; the `.img` files in the same download are the decoded form.

## 28. Whole-bank copy — RESOLVED

**Status:** implemented; the two hardware questions are resolved. The
unit's move is remotely drivable, and kwsed still does its own copy.
Implemented across `4db379e` (messages), `66a927a` (bridge), `60b6e7c`
(app) and `1ab5129` (CLI); the panel measurement is `4736d9b`.

`remap_performance_banks` in `kws/records.py` rewrites every performance
part that names the source bank to the destination, both halves of the
split `bankNum`/`partMode` field, and leaves ROM, Card and third-bank
references untouched. `WavestationBridge.copy_bank` and
`DemoDevice.copy_bank` read the source's three kinds with length checks,
remap, and write once through `write_bank_bundle` — one destination backup
envelope, waveseq → patches → performances, per-kind read-back verify —
returning the bytes written. `kwscli copy-bank SRC DST` requires `--yes`
like every other destructive write; the browser's `B` opens
`BankCopyScreen`, which sends nothing until `w` fires while armed.

A verified Card write is adopted automatically: the active card's archive
record keeps its identity (number, name, label, capture time) while its
names, digest and `verified` flag describe the new content, saved to
`cards.json` or `physical-cards.json` by mode. The destination's cache
entry is replaced with the written bytes, and one undo record restores all
three kinds from the single envelope, Card included.

The panel question is settled by measurement (bench SR, 2026-11-12,
reproduced by `tools/probe_bank_copy.py move`). The page is **BANK MOVE**,
prompt **"MOVE BANK DATA?"**, and it is four documented parameter changes:
`COPY_MACRO_SOURCE_BANK` (213), `BANK_COPY_TYPE` (346),
`GLOBAL_UTIL_DEST_BANK` (379), `EXECUTE_BANK_MOVE` (472, `+1` executes).
Captured from the unit's own panel action and replayed with no panel
action. It remaps symmetrically — RAM 2 → RAM 3 and Card (HCard 39) →
RAM 3, type 3 both moved all three kinds, rewrote the performance's part 0
to the destination, left part 1 (ROM 4) alone, and left the source
byte-identical. Types are 0 performances, 1 patches, 2 wave sequences, 3
all three. MIDI OUT during the panel action showed only the parameter
echoes and Active Sensing, no bulk dumps, so there is no "kind order" to
match; kwsed's order is its own protocol. The panel function has no
backup and no verify, and on this unit it did not clear the source —
measured behaviour, not a guarantee.

A future fast path is possible and deliberately not implemented: back up
the destination, send the four changes, read back to verify. It would be
faster, but it would still depend on the move not clearing the source, and
the current read/remap/write path is the one the fence, the undo envelope
and the Card adoption already cover.
## 29. Sysex library backend (this branch) — DONE

**Status:** done on this branch (CLI/offline backend; no TUI wiring yet).

Landed:
- `kws/libcodec.py`: canonical, self-contained library rows.
  `Patch` rows are fixed 4+426+8784 = 9214 bytes (4-byte header: version,
  flags `FLAG_INCOMPLETE`/`FLAG_NEEDS_PCM`, 0, 0; 426-byte patch; 8784-byte
  private wave-sequence bank holding the patch's relocated closure for
  writable display banks 0,1,2 RAM1-3 and 11 Card). Bank 0 inside a canonical
  patch row is the private-bank sentinel, not RAM 1. ROM sequence refs stay
  symbolic; an unresolved/overflow closure (>32 sequences or >500 real steps)
  is flagged incomplete and not guessed. `Performance` rows are 4+181+8*34 =
  457 bytes (header, performance, 8 part refs: unused / 32-byte canonical patch
  sound digest / ROM symbolic / missing). Writable-part pointers inside the
  stored performance are zeroed so the row is relocation-invariant.
- `WavestationCodec(RecordCodec)`: kinds `patch`/`performance`; sound mask
  hides header+name+part-pointer bytes and the performance 21-byte FX block so
  vinsynlib tiers full/fx-only work; `fx_bytes` returns the FX block for
  performances, `None` for patches; sound digest is relocation-invariant.
  `build_library_rows(source)` builds patch rows then performance rows.
- `kws/syxdb.py`: store binding `APP_NAME="kwsed"`, default path beside the
  favourites DB, digest-scheme marker `library_meta` key
  `kwsed_digest_scheme` = `canonical-1` triggering reindex on open; wraps
  `vinsynlib.syxdb.SyxLibrary` explicitly. Module helpers `sound_digest` /
  `full_digest` / `masked_sound`; `DuplicateGroup.with_tiers` default codec;
  hidden rows (`hide`/`restore`/`list_hidden`); `display_names` adds a `#n`
  suffix at render time only.
- Archive/directory staging is vinsynlib's (`vinsynlib.staging`, 0.7.0):
  zip/tar/gz/xz, nested archives, `ArchiveLimits`, `archive-v1:` provenance
  (see TODO 32); kwsed's own `kws/staging.py` is gone.
- `kws/soundquest.py`: uses the shared `vinsynlib.sysex` `.sqs` reader (banked
  and listed dialects), keeping only the Korg filter (TODO 22).
- `kwsed/ingest_sources.py`: groups staged files by directory + normalised
  stem, merges companion components (performances/patches/waveseq), collapses
  byte-identical duplicates, reports per-file issues.
- `kwsed/libraryingest.py`: `import_path(path, library, *, recursive=True,
  policy=DISCARD_SOUND, ...) -> IngestSummary(scanned, imported, skipped,
  files_failed, issues, cancelled, hidden_skipped)`; hidden-sound skip;
  per-hit policy needs `on_ask` (default skip); per-row `ValueError` recorded
  as issue; cancel keeps inserted rows.
- `kws/similarity.py`: review-only similarity on canonical rows; byte-region
  scoring (`CHANGE_FLOOR 0.35`; patch settings weight 1.0/byte, osc blocks 2.0;
  performance FX 2.0, parts 1.0; part pointer bytes masked); bucketing by wave
  identity (PCM wave, sequence-content hash, ROM sequence, canonical private
  bank content) for patches and ref key for performances; exact duplicates
  (same `sound_digest`) left to dedupe; incomplete patches unverified;
  `min_score 75.0`, `limit 500`; `find_similar`/`compare_patches`/
  `compare_performances`.
- `kwsed/dbcli.py` wired into `kwsed/cli.py` as offline commands (no device):
  `db-list`, `db-show`, `db-fav`, `db-rate`, `db-tag`, `db-note`, `db-hide`,
  `db-restore`, `db-hidden`, `db-dedupe`, `db-reindex`,
  `db-import PATH [--no-recursive] [--no-dupe-check | --keep-fx-variants]`
  (exit 0/1 partial/2 source or open error), `db-similar [--kind]
  [--min-score] [--limit]`. All take `--db PATH` defaulting to the library
  beside the favourites DB.
- Shell modules (not yet wired into `kwsed/app.py`): busy and help are
  vinsynlib's (`vinsynlib.ui.busy`, `vinsynlib.ui.help`); `kwsed/statusline.py`
  and `kwsed/file_picker.py` are thin bindings over vinsynlib.ui.status/picker
  (`ctrl+d` answers the current folder).
  `kwsed/libraryscreen.py` adds library-browser binding helpers (row note,
  `capture_items_from_source`, `RowCaptureSource`, `source_bank_from_rows`,
  `build_library_screen`); not yet wired to a key.

**Blocked on:** nothing (landed).

## 30. Library TUI wiring and app split

**Status:** partially resolved (library entry wired).

`L` (Library) opens the shared offline `LibraryScreen` from the real app and
`ctrl+l` keeps label-card; the owned store is lazy, memory-default for
demo/tests, and released on dismissal/failure/unmount. The screen is offline
only (no preview/send/capture/import). Still open: wire vinsynlib's busy popup
and help modal (`vinsynlib.ui.busy`, `vinsynlib.ui.help`) and `kwsed.statusline`
where appropriate, split the ~14.5k-line app into `kwsed/screens/`, and add
library ingest/capture plus fenced library-to-unit integration (any unit write
must use the existing fenced write/backup/undo path; TODO 31 remains open).

**Blocked on:** app structure work; fenced library-to-unit integration design;
hardware probes (TODO 31).

## 31. Preview ladder L0-L3 and hardware probes H1-H4

**Status:** open.

Preview/audition ladder L0-L3 and hardware probes H1-H4 remain to be
designed and measured on a real unit. No preview path may send MIDI unless the
operator explicitly requests it, and any future write-capable preview must
reuse the fenced write path.

**Blocked on:** hardware time; TUI wiring (TODO 30) for UI integration.

## 32. vinsynlib 0.7 upstreaming of generic modules

**Status:** closed — kwsed adopted vinsynlib 0.7.0. Staging, the ingest
commit, the hidden-sound index, the digest-scheme re-index, the similarity
engine, the busy popup, the help modal, the status palette and the file
picker are vinsynlib's; kwsed keeps its codec, companion grouping, byte-region
comparison, status phrases and import suffixes. See docs/RESOLUTION_NOTES.md
§25 "vinsynlib 0.7.0 adoption".

The generic parts staged locally in this branch (staging/archive import,
library ingest helpers, busy/help/statusline shell patterns where generic)
should be upstreamed into vinsynlib 0.7 so sibling projects share one
implementation. Keep kwsed's binding thin.

**Blocked on:** nothing (done).

## 33. Similarity v2 per-parameter weights

**Status:** open.

Similarity v1 (`kws/similarity.py`) scores documented byte regions with fixed
weights and is review-only. Once patch/performance interiors are decoded beyond
the current name/pointer/FX regions (TODO 2), replace the coarse byte-region
weights with per-parameter weights so "sounds alike" tracks audible parameters
instead of raw byte distance.

**Blocked on:** deeper parameter decode (TODO 2); a corpus to calibrate weights.
