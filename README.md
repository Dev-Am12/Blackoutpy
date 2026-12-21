<p align="center">
  <img src="assets/cover.svg" width="100%"
       alt="Blackoutpy cover: a timeline of create, write and rename is cut by a power-cut line, and the possible
            disk states fan out to old file, new file, and a zero-byte file marked FAIL.">
</p>

<p align="center">
  <a href="#run-it">Run it</a> ·
  <a href="#check-your-own-save-function">Your own code</a> ·
  <a href="#three-things-worth-trying">Three things worth trying</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#why-trust-it">Why trust it</a> ·
  <a href="#what-it-does-not-do">Limits</a> ·
  <a href="#documentation">Docs</a>
</p>

Code that saves a file usually passes its tests and still loses data when the power fails at the wrong moment.
Blackoutpy runs your `save()` on a pretend disk and cuts the power after every call. At each cut it lists every disk
state that its written model allows, runs your own `load()` on each one, and judges two properties: the file is
never half-written, and a save that reported success survives. For every failure it prints the smallest timeline that
causes it, the likely cause and fix, and a token that replays the failure exactly.

Python 3.11 or newer, standard library only, nothing to install. Precision lane, Code Olympics Winter 2026, solo entry
by Ashutosh Mishra.

<!-- BEGIN contrast-table -->
| saver | atomicity | durability |
| --- | --- | --- |
| `S1` naive overwrite (truncate, write, close) | UNSAFE | UNSAFE |
| `S3` temp file plus rename, no fsync | DEPENDS ON FILESYSTEM | UNSAFE |
| `S5` temp file, fsync file, rename, fsync directory | SAFE | SAFE |
<!-- END contrast-table -->

Read it as: overwriting in place is unsafe, a temp file plus rename is only safe on some filesystems and does not
survive a power cut, and the fully ordered version (fsync the file, rename, fsync the directory) is safe in both models.

## Run it

![Terminal recording: the demo table, then s4_save shown durability-UNSAFE with its failing timeline](assets/demo.gif)

Separate demo video (a full walkthrough run as a judge would play it):
[https://youtu.be/y7gmtuPwgKg](https://youtu.be/y7gmtuPwgKg)

Run the built-in gallery demonstration (requires Python 3.11 or newer, nothing to install):

```text
$ python -m blackoutpy demo   # exit 0
```

You will see a five-row summary table followed by the full failing timeline for `S1`:

```text
Blackoutpy demo: five ways to save a settings file, power cut at every moment

  saver                                           atomicity              durability
  S1 naive overwrite                              UNSAFE                 UNSAFE
  S2 overwrite plus flush                         UNSAFE                 UNSAFE
  S3 temp file plus rename, no fsync              DEPENDS ON FILESYSTEM  UNSAFE
  S4 temp file, fsync file, rename, no dir fsync  SAFE                   UNSAFE
  S5 temp file, fsync file, rename, fsync dir     SAFE                   SAFE
```

### One failure in full

The temp-file-plus-rename saver (`S3`) is the pattern most programs use. Here is what Blackoutpy reports for it
(abridged; run the command for the complete report):

```text
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a": 1}' --new '{"a": 2}'   # exit 1
```

```text
ATOMICITY   DEPENDS ON FILESYSTEM
DURABILITY  UNSAFE

ATOMICITY failure: smallest failing timeline (model: relaxed)
   1. create data/state.json.tmp
   2. write 8 bytes at offset 0 of data/state.json.tmp
   3. rename data/state.json.tmp -> data/state.json
   ---------- POWER CUT HERE ----------
   lost:      step 1 (create ...), step 2 (write 8 bytes at offset 0 of data/state.json.tmp)
   recovered: load() raised JSONDecodeError: Expecting value: line 1 column 1 (char 0)
   cause:     the rename reached the disk before the new file's contents did, so the new name points at a file with missing data. Fix: fsync the file before renaming it.
replay token: bp1.eyJrIjozLCJsb2ciOiIyODk5ZWM1MWEyODU2MmUyIiwibW9kZWwiOiJyZWxheGVkIiwic2VlZCI6MCwidG9ybiI6Zm...
```

## Tests

One command runs the whole suite (`unittest`, no plugins):

```text
$ python -m unittest discover -s tests   # exit 0
```

`python tools/claim_check.py` goes one step further: it re-runs every command shown in this README and in
[JUDGES.md](JUDGES.md), checks that every path named in the main documents exists, and checks the numbers in the tables
below against the committed evidence files.

## Check your own save function

Write a `save` and a `load`, then pass the old and the new value as JSON. `my_saver.py` stands for your own file:

**Blackoutpy is a correctness-testing tool, not a security sandbox. Only run trusted saver and loader code. It does not
safely isolate arbitrary untrusted Python programs.**

```python
import json

def save(path, value):          # your code, unchanged
    with open(path, "w") as f:
        json.dump(value, f)

def load(path):                 # how your program reads the file back
    with open(path) as f:
        return json.load(f)
```

```sh
python -m blackoutpy check my_saver.py:save load --old '{"a": 1}' --new '{"a": 2}'
```

A saver that updates an existing file in place (`r+b`, or renaming the old file to `.bak` first) works too. When
`save(old)` finds no file on the empty disk, Blackoutpy starts again from an empty `data/state.json`, runs `save(old)`
twice, and says so on a `setup:` line. If it needs real earlier content, pass `--setup-file NAME=PATH` (repeatable).

The same call on a gallery saver, which you can run right now:

```text
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}'   # exit 1
```

On Windows PowerShell 5.1, escape the inner double quotes, or pass UTF-8 JSON files to avoid shell quoting:

```text
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{\"a\": 1}' --new '{\"a\": 2}'   # exit 1
```

File form (works identically on every shell once `old.json` and `new.json` exist):

```text
python -m blackoutpy check examples/gallery.py:s1_save load --old-file old.json --new-file new.json
```

Replay any printed `bp1.` token against the same saver and inputs (exit `1` when reproduced, `2` if stale or damaged):

```text
python -m blackoutpy replay <token> examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}'
```

Exit codes: `0` exhaustive pass with no failing world; `1` failing world found (`DEPENDS ON FILESYSTEM` counts as `1`);
`2` tool, workload, or usage error (no traceback for user mistakes); `3` inconclusive (sampled search found no failure,
not a proof); `130` interrupted with Ctrl-C. Text that comes from your code, such as an exception message, is escaped to
printable ASCII, so it cannot imitate a verdict line.

For CI, add `--json` to `check` or `replay` for one sorted-key ASCII JSON object on stdout (errors also go to stderr):

```text
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}' --json   # exit 1
```

To turn a failing check into a regression test, pass `--emit-test PATH`. It writes a standalone `unittest` file that
uses blackoutpy, with no timestamps or absolute paths, that fails until the saver passes and writes nothing when no
world fails. Setup files are embedded in it. Run it where `blackoutpy` can be imported, for example with `PYTHONPATH`
set to this repository:

```text
python -m blackoutpy check examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}' --emit-test test_regression.py
```

## What it checks

Two properties, on every crash point:

- **ATOMICITY**: after any crash point, `load()` returns a value equal to either `old` or `new`.
- **DURABILITY**: after the saver has acknowledged success, `load()` returns a value equal to `new`.

Two persistence models run by default, and an optional third dimension:

- **strict**: pending operations persist as a prefix in program order, and every operation up to the last successful
  barrier persists. It represents an optimistic ordered-journal filesystem.
- **relaxed**: every forced operation persists, plus any subset of the remaining unforced operations in emission
  order (atomic rename groups stay whole). It represents a pessimistic filesystem where data, size, and directory
  updates can reorder independently.
- **torn** (`--torn`, off by default): writes that span several 512-byte sectors may persist only in part.

Verdicts:

- `SAFE`: passed both models in an exhaustive search.
- `DEPENDS ON FILESYSTEM`: passed `strict`, failed `relaxed`.
- `UNSAFE`: failed `strict` (and therefore also fails `relaxed`).
- `NO FAILURE FOUND in N sampled worlds (not a proof)`: sampled search exceeded 16,384 worlds at one or more crash
  points and found no failure; it is never labelled `SAFE`.

## Three things worth trying

### 1. A failed fsync (`--fsync-fail`)

A flush that reports `EIO` may have dropped the data, and retrying it can report success. `--fsync-fail N|each`
injects `OSError(EIO)` into file sync calls and records the failure in the model. `examples/swallow_eio.py` is a
textbook-correct saver that ignores that error. On a healthy disk it passes; with one injected failure it does not:

```text
$ python -m blackoutpy check examples/swallow_eio.py:save load --old '{"a": 1}' --new '{"a": 2}'   # exit 0
$ python -m blackoutpy check examples/swallow_eio.py:save load --old '{"a": 1}' --new '{"a": 2}' --fsync-fail each   # exit 1
```

```text
fsync-fail:  each of 1 file fsync calls fails once, in turn
  call 1 (data/state.json.tmp): ATOMICITY UNSAFE, DURABILITY UNSAFE
```

Directory `fsync` calls and errors other than `EIO` are not injected. A saver that lets `EIO` escape ends the run
without an acknowledgement, and can be `SAFE` with a note saying so. `--fsync-fail` on a saver with no file fsync
call exits 2 with `the run has only 0 file fsync calls; --fsync-fail each never fires`.

### 2. Which fsync calls matter (`--barriers`)

Removes each recorded `fsync`, `fdatasync` and directory `fsync` in turn, without running `save()` again, and reports
whether the verdict changes. Pairs that matter only together are found too (up to 10 pairs). It cannot be combined
with `--fsync-fail`.

```text
$ python -m blackoutpy check examples/redundant_fsync.py:save load --old '{"a": 1}' --new '{"a": 2}' --barriers   # exit 0
```

```text
barriers:   each fsync, fdatasync and directory fsync call is removed in turn
  REDUNDANT ALONE   fsync redundant_fsync.py:14 save  (0 of 1 calls load-bearing)
  LOAD-BEARING      fsync redundant_fsync.py:19 save  (1 of 1 calls load-bearing)
  LOAD-BEARING      fsyncdir redundant_fsync.py:23 save  (1 of 1 calls load-bearing)
```

### 3. Torn writes and the failing disk itself (`--torn`, `--materialize`)

`--torn` tests partial sector-aligned writes. `--materialize DIR` writes each failing property's full persisted tree
and a `TIMELINE.txt` into an empty or new folder `DIR`, so you can open the broken state with your own tools. It leaves
`DIR` uncreated when nothing fails. It also works with `--fsync-fail`.

```text
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a": 1}' --new '{"a": 2}' --torn   # exit 1
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a": 1}' --new '{"a": 2}' --materialize out   # exit 1
```

## How it works

<p align="center">
  <img src="assets/pipeline.svg" width="100%"
       alt="Six stages: record, translate, enumerate, check, shrink, report.">
</p>

1. **Record.** `save()` runs on a virtual disk. Every call is logged; a call that is not modelled is refused by name.
2. **Translate.** Calls become writes, size changes, name links and name unlinks. `fsync` marks what it covers.
3. **Enumerate.** For every crash point, every disk state the model allows (strict, relaxed, optional torn).
4. **Check.** The disk is rebuilt for each state and your `load()` runs on it.
5. **Shrink.** A failing state is reduced to the fewest operations that still fail.
6. **Report.** Timeline, cause and fix, a replay token, and optionally the failing disk as real files.

The rules are written down in [docs/MODEL.md](docs/MODEL.md) before any code existed. Module by module, see
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Why trust it

<p align="center">
  <img src="assets/evidence.svg" width="100%"
       alt="Six layers of evidence: written model, second enumerator, pretend disk vs real OS, real process kill,
            controls that must fail, documentation checked by a tool.">
</p>

<!-- BEGIN stats-block -->
| measure | value | source |
| --- | --- | --- |
| Test methods | 388 | `tests/` |
| Hostile and edge-case inputs | 63 | `hostile/` |
| Golden savers with hand-checked verdicts | 9 | `tests/golden_verdicts.json` |
| Random logs compared with the second enumerator | 5000 | `evidence/ref_diff_full.json` |
| Crash points compared | 123808 | `evidence/ref_diff_full.json` |
| Differences between the two enumerators | 0 | `evidence/ref_diff_full.json` |
| Random programs run on the real OS, per platform | 5000 | `evidence/conformance_full_nt.json` |
| CI cells (3 operating systems, Python 3.11 to 3.14) | 8 | `.github/workflows/ci.yml` |
<!-- END stats-block -->

Each layer, and what it does and does not show, is described in [docs/VERIFICATION.md](docs/VERIFICATION.md).

## Blind sets

Independent savers written by AI sessions that never saw this repository (`set1`, `set2_chatgpt`, `set2_gemini`; details
and limits in [blindsets/README.md](blindsets/README.md)), checked and refereed against `tools/ref_enumerator.py` on
a real temporary directory:

<!-- BEGIN blind-sets-table -->
Across 28 blind savers: 28 verdicts, 0 refused, 0 disagreements.
Referee agreed on 28 of 28 (torn off) and 27 of 28 (torn on, 1 not refereed due to world count).

| set | savers | verdicts | refused | referee agrees | referee agrees (torn) | believed safe, not SAFE/SAFE |
| --- | --- | --- | --- | --- | --- | --- |
| `set1` | 8 | 8 | 0 | 8 | 8 | n/a |
| `set2_chatgpt` | 10 | 10 | 0 | 10 | 10 | 5 of 8 |
| `set2_gemini` | 10 | 10 | 0 | 10 | 9 | 4 of 8 |
| **total** | 28 | 28 | 0 | 28 | 27 | 9 of 16 |
<!-- END blind-sets-table -->

## Verification

| claim | command | evidence file |
| --- | --- | --- |
| Second enumerator agrees | `python tools/diff_reference.py --full` | `evidence/ref_diff_full.json` |
| Real-OS match on `nt` | `python tools/conformance.py --programs 5000` | `evidence/conformance_full_nt.json` |
| Real-OS match on `posix` | `python tools/conformance.py --programs 5000` | `evidence/conformance_full_posix.json` |
| Golden savers (S1 to S9) | `python -m blackoutpy corpus` | `tests/golden_verdicts.json` |
| Real SIGKILL cross-check | `python tools/kill_crosscheck.py` | none (POSIX CI only) |
| Docs checked by a tool | `python tools/claim_check.py` | none (runs live) |

```text
$ python -m blackoutpy corpus   # exit 0
$ python tools/diff_reference.py --quick   # exit 0
```

Real-OS conformance, from the committed evidence (a known divergence is a named, tested difference between the
simulator and one operating system; an unexpected one would be a bug):

<!-- BEGIN conformance-table -->
| platform | programs | outcomes compared | known divergences | unexpected |
| --- | --- | --- | --- | --- |
| `nt` | 5000 | 98271 | 188 | 0 |
| `posix` | 5000 | 100030 | 0 | 0 |
<!-- END conformance-table -->

The gallery below is generated from `tests/golden_verdicts.json`. `A` is atomicity, `D` is durability:

<!-- BEGIN gallery-table -->
| id | saver | A | D | A (torn) | D (torn) |
| --- | --- | --- | --- | --- | --- |
| `S1` | naive overwrite (truncate, write, close) | UNSAFE | UNSAFE | UNSAFE | UNSAFE |
| `S2` | overwrite plus flush, no fsync | UNSAFE | UNSAFE | UNSAFE | UNSAFE |
| `S3` | temp file plus rename, no fsync | DEPENDS ON FILESYSTEM | UNSAFE | DEPENDS ON FILESYSTEM | UNSAFE |
| `S4` | temp file, fsync file, rename, no directory fsync | SAFE | UNSAFE | SAFE | UNSAFE |
| `S5` | temp file, fsync file, rename, fsync directory | SAFE | SAFE | SAFE | SAFE |
| `S6` | append log: length prefix, no checksum, reader re... | SAFE | SAFE | DEPENDS ON FILESYSTEM | SAFE |
| `S7` | append log: length plus CRC32 over length and pay... | SAFE | SAFE | SAFE | SAFE |
| `S8` | S7 with the acknowledgement before the fsync | SAFE | UNSAFE | SAFE | UNSAFE |
| `S9` | retry fsync after EIO, rename, fsync directory, t... | UNSAFE | UNSAFE | UNSAFE | UNSAFE |
<!-- END gallery-table -->

## Edge cases tested

Every case in `hostile/` is a small program that is run through the command line with its expected exit code and its
exact message. Empty input, malformed input, refused calls, wrong argument order, huge payloads, endless loops and
swallowed errors are all in there. The table is generated; `python tools/gen_readme_tables.py --check` fails if it is
stale.

<details>
<summary>Show every case</summary>

<!-- BEGIN hostile-table -->
| case | what it shows | exit | message |
| --- | --- | --- | --- |
| `accepted_chmod_utime.py` | chmod and utime run as counted no-ops | 0 | `accepted:` |
| `accepted_plain_twin.py` | plain safe save twin without chmod/utime | 0 | `ATOMICITY   SAFE` |
| `accepted_umask.py` | os.umask runs as counted session no-op | 0 | `accepted:` |
| `ack_after_last_op.py` | ack after final directory fsync | 0 | `ATOMICITY   SAFE` |
| `ack_twice_same_token.py` | ack called twice with same token | 0 | `ATOMICITY   SAFE` |
| `alias_import_save.py` | from os import fsync, replace | 0 | `ATOMICITY   SAFE` |
| `attr_import_save.py` | attribute-style os.fsync/os.replace twin | 0 | `ATOMICITY   SAFE` |
| `det_time_twin.py` | time.time_ns temp filename is deterministic by seed | 0 | `ATOMICITY   SAFE` |
| `det_uuid4_twin.py` | uuid.uuid4 temp filename is deterministic by seed | 0 | `ATOMICITY   SAFE` |
| `dotdot_escape.py` | .. escape past virtual root | 2 | `outside the virtual root` |
| `double_close.py` | double close caught as OSError | 0 | `ATOMICITY   SAFE` |
| `endless_loop_load.py` | endless loop in load stopped by watchdog | 2 | `ran longer than` |
| `endless_loop_save.py` | endless loop in save stopped by watchdog | 2 | `ran longer than` |
| `fallback_load.py` | fallback .bak expands observes | 1 | `observation: expanded to include data/state.json.bak` |
| `forged_verdict_text.py` | a loader message cannot forge a verdict line | 1 | `x\x1b[2J\nATOMICITY   SAFE` |
| `fsync_fail_bad_arg.py` | non-integer --fsync-fail rejected | 2 | `invalid value for --fsync-fail: 'x'` |
| `fsync_fail_zero.py` | zero --fsync-fail rejected | 2 | `invalid value for --fsync-fail: '0'` |
| `in_place_needs_content.py` | saver that needs real prior content | 2 | `then retries with an empty data/state.json` |
| `in_place_rplus.py` | in-place r+b saver gets its old state | 0 | `save(old) needs an existing file` |
| `lazy_sqlite.py` | sqlite3 imported inside save is refused | 2 | `sqlite3.connect` |
| `lazy_subprocess.py` | subprocess imported inside save is refused | 2 | `subprocess.Popen` |
| `listdir_load.py` | os.listdir in load does not expand observation set | 0 | `ATOMICITY   SAFE` |
| `long_filename.py` | 180-character filename in safe save | 0 | `ATOMICITY   SAFE` |
| `mod_asyncio.py` | asyncio.run refused by name | 2 | `asyncio.run` |
| `mod_mmap.py` | mmap.mmap refused by name | 2 | `mmap.mmap` |
| `mod_sqlite3.py` | sqlite3.connect refused by name | 2 | `sqlite3.connect` |
| `mod_subprocess.py` | subprocess.Popen refused via run | 2 | `subprocess.Popen` |
| `mod_sync_twin.py` | synchronous single-thread safe save twin | 0 | `ATOMICITY   SAFE` |
| `mod_threading.py` | threading.Thread.start refused by name | 2 | `threading.Thread.start` |
| `no_file_ops.py` | workload making no file change | 2 | `made no file change` |
| `nondet_datetime.py` | datetime.now causes nondeterminism error with hint | 2 | `datetime` |
| `os_error_exclusive_exists.py` | mode x on existing file caught | 0 | `ATOMICITY   SAFE` |
| `os_error_missing_file.py` | missing file open caught | 0 | `ATOMICITY   SAFE` |
| `os_error_open_dir.py` | open directory for write caught | 0 | `ATOMICITY   SAFE` |
| `read_outside_root_allowed.py` | read-only access outside root allowed | 0 | `ATOMICITY   SAFE` |
| `refused_copytree.py` | shutil.copytree refused by name | 2 | `shutil.copytree` |
| `refused_hardlink.py` | os.link refused by name | 2 | `os.link` |
| `refused_os_sync.py` | os.sync refused by name (POSIX) | 2 | `os.sync` |
| `refused_rmtree.py` | shutil.rmtree refused by name | 2 | `shutil.rmtree` |
| `refused_symlink.py` | os.symlink refused by name | 2 | `os.symlink` |
| `refused_uuid1.py` | uuid.uuid1 refused by name even on lazy import | 2 | `uuid.uuid1` |
| `relative_path_outside.py` | relative write outside virtual root | 2 | `outside the virtual root` |
| `relative_path_write.py` | relative write explains path arg | 2 | `relative path 'rel_state.tmp' resolves against` |
| `replay_bad_base64.py` | replay rejects damaged base64 token | 2 | `replay token is damaged:` |
| `replay_bad_prefix.py` | bad replay prefix | 2 | `not a replay token: expected text that starts with bp1.` |
| `replay_bad_version.py` | bad replay version | 2 | `replay token has version 2; this Blackoutpy reads version 1` |
| `replay_missing_key.py` | replay rejects token missing required keys | 2 | `replay token is damaged:` |
| `replay_too_large.py` | replay caps torn-write combinations | 2 | `too many torn-write combinations` |
| `slow_load.py` | load sleeping past checks timeout | 2 | `ran longer than` |
| `swallowed_timeout.py` | a swallowed timeout still fails | 2 | `ran longer than` |
| `ten_thousand_one_byte_writes.py` | ten thousand 1-byte buffered writes | 0 | `ATOMICITY   SAFE` |
| `text_mode_newline_twin.py` | text-mode write with newline twin | 0 | `ATOMICITY   SAFE` |
| `tripwire_real_open.py` | pre-captured open stopped by tripwire | 2 | `a real file operation escaped the simulation` |
| `twin_scandir_walk.py` | os.scandir and os.walk allowed twin | 0 | `ATOMICITY   SAFE` |
| `twin_shutil_copy.py` | shutil.copy backup then overwrite | 1 | `ATOMICITY   UNSAFE` |
| `twin_shutil_move.py` | same-directory shutil.move safe twin | 0 | `ATOMICITY   SAFE` |
| `unclosed_file.py` | unclosed file after flush and fsync | 0 | `ATOMICITY   SAFE` |
| `unicode_filename.py` | non-ASCII Unicode temp filename | 0 | `ATOMICITY   SAFE` |
| `use_after_close.py` | write after close caught as OSError | 0 | `ATOMICITY   SAFE` |
| `workload_raises.py` | uncaught exception from save | 2 | `RuntimeError: hostile boom` |
| `write_outside_root.py` | write outside virtual root refused | 2 | `outside the virtual root` |
| `wrong_drive_windows.py` | wrong drive letter path (Windows) | 2 | `outside the virtual root` |
| `zero_byte_writes.py` | zero-byte writes emit no log entries | 0 | `ATOMICITY   SAFE` |
<!-- END hostile-table -->

</details>

## What it does not do

The honest list, short version. The full list with reasons is in [docs/LIMITS.md](docs/LIMITS.md).

- Both enumerators were derived from the same specification, so agreement shows the code matches the specification,
  not that the specification matches real disks.
- Strict is the optimistic ordered-journal model and relaxed the pessimistic one; real filesystems lie between them.
- Power loss itself is never tested. On POSIX, `python tools/kill_crosscheck.py` compares process-crash worlds with
  real `SIGKILL` runs, which validates the call boundaries only.
- Directory durability is a statement about the POSIX model. Windows has no documented way to flush a directory, so a
  saver that skips the flush on Windows is checked without it there.
- Threads, signals, `mmap`, subprocesses, `sqlite3`, links, directory renames and disk-full errors are not modelled.
  A call outside the supported set is refused with a message that names it; it is never approximated silently. The
  exception is code that goes around Python, such as `ctypes` or another C extension, which is not intercepted.
- A buffered write is split the way the running interpreter splits it, which changed in Python 3.13 for a write of
  exactly the buffer size, so a verdict is about your code on the interpreter that ran it. Every report prints it.
- The cause text for a failure is generic: it does not yet tell a missing fsync from a failed one.

## Comparison

The Rust crate powercut 0.1.1 derives the durable set from the fsync calls it observed, offers a process-crash tier
and a power-cut tier, and lists block-layer fault injection as a non-goal (it points to LazyFS). pytest-powercut
(read on 12 Dec 2026, not re-checked since) models unsynced directory changes as one strict prefix, in one directory.
LazyFS, outagefs, ALICE, CrashMonkey and pyfakefs sit at another layer or in another language.

Among the Python-level tools we checked, others observe or derive a single durable state. Blackoutpy enumerates every
state its model permits, shrinks a failure to its smallest explanation, and checks its own pretend disk against the
real operating system. It is not the first tool in this space.

What we did not verify: the internals of simloom, outagefs and the commercial tools we did not inspect.

## Use of AI

Claude Sonnet 5.5 (Anthropic) was used as the planner and partner reviewer. The code was written by two coding
agents, Gemini Helium and GPT 6 Luna; Claude also wrote some late fixes, tests and documentation edits. The author
chose the project and the lane, made every product decision, ran every verification command, and checked each
step's code against the specification. The specification was written before the code. An independent second
enumerator, written from the specification alone in a separate agent session, is compared with the production one
on thousands of random logs. The judgment calls are in [DECISIONS.md](DECISIONS.md).

## Documentation

| file | what is in it |
| --- | --- |
| [JUDGES.md](JUDGES.md) | A five-minute path and a map from each scoring criterion to evidence |
| [docs/MODEL.md](docs/MODEL.md) | The specification: operations, barriers, worlds, verdicts |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Module map and the invariants that hold the design together |
| [docs/VERIFICATION.md](docs/VERIFICATION.md) | Every layer of evidence, what it shows and what it does not |
| [docs/LIMITS.md](docs/LIMITS.md) | What is modelled, accepted, refused or out of scope |
| [DECISIONS.md](DECISIONS.md) | Index of every judgment call, with the alternatives rejected |
| [evidence/README.md](evidence/README.md) | How each committed evidence file is produced |

Repository layout: `blackoutpy/` is the package, `examples/` holds the gallery savers `S1` to `S9`, `swallow_eio.py`
and `redundant_fsync.py`, `hostile/` the edge-case inputs, `tests/` the suite, `tools/` the reference enumerator and
the checkers, `assets/` the images used here, `.github/` the CI workflow (eight cells).

