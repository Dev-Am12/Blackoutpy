# Verification

What stands behind a verdict, layer by layer: what each layer checks, what it cannot check, how to run it, and where
the committed result is. Numbers are not typed here; they are in the generated tables of the
[README](../README.md#verification) and in `evidence/`.

## Contents

- [The layers](#the-layers)
- [1. The written model](#1-the-written-model)
- [2. A second enumerator](#2-a-second-enumerator)
- [3. The pretend disk against the real operating system](#3-the-pretend-disk-against-the-real-operating-system)
- [4. A real process kill](#4-a-real-process-kill)
- [5. Controls that must fail](#5-controls-that-must-fail)
- [6. Documentation checked by a tool](#6-documentation-checked-by-a-tool)
- [Reproduce everything](#reproduce-everything)
- [What none of this shows](#what-none-of-this-shows)

## The layers

![Six layers of evidence](../assets/evidence.svg)

| # | Layer | Question | Command | Result |
| --- | --- | --- | --- | --- |
| 1 | Written model | What may the disk look like after a cut? | `python -m blackoutpy corpus` | `tests/golden_verdicts.json` |
| 2 | Second enumerator | Does a program written from the spec agree? | `python tools/diff_reference.py --full` | `evidence/ref_diff_full.json` |
| 3 | Real-OS conformance | Does the pretend disk behave like the real one? | `python tools/conformance.py` | `evidence/conformance_full_*.json` |
| 4 | Real kill | Do process-crash worlds match a real `SIGKILL`? | `python tools/kill_crosscheck.py` | CI log (POSIX) |
| 5 | Controls | Can each check fail? | `python -m unittest discover -s tests` | the test run |
| 6 | Documentation | Is each claim backed by a command or file? | `python tools/claim_check.py` | exit code |

## 1. The written model

`docs/MODEL.md` was written before any production code ([D-03](decisions/01-spec-and-model.md#d-03-write-the-specification-before-code-treat-the-throwaway-cross-check-as-non-independent)). Its rules carry ids (`M3.4`, `M7.3`) that tests and
the reference enumerator cite. Nine gallery savers (`S1` to `S9`) have verdicts that were walked by hand against the
rules and stored in `tests/golden_verdicts.json`; the same file feeds the README tables. A separate set of
hand-computed scenarios checks the enumerator world by world.

Cannot show: that the rules match a real disk. That is layers 3 and 4, and even they stop at the process boundary.

## 2. A second enumerator

`tools/ref_enumerator.py` is a second implementation of the model, written from `docs/MODEL.md` alone in a separate
agent session and kept free of the production code. `tools/diff_reference.py` generates seeded random operation logs and
compares the two enumerators, image by image, at every crash point, for strict, relaxed and torn variants. The full run
writes `evidence/ref_diff_full.json`, which records the seed and the Python version.

Cannot show: that the specification is right. Both were derived from the same text.

## 3. The pretend disk against the real operating system

`tools/conformance.py` generates seeded random programs (open, read, write, seek and truncate through file objects and
through `os` descriptors, positional reads and writes, rename, replace, unlink, mkdir, rmdir, scandir and walk) and
runs each one twice: on a real temporary directory and on the
simulator. It compares every step's outcome (a value, or the error type and errno) and the final tree. Windows-only
steps that the CRT defines differently are named in a short table of known divergences rather than hidden. The runs
committed in `evidence/` were measured on Windows with Python 3.12.5 and on Linux with Python 3.14.6.

Known divergences on `nt` (each has a test that shows it still exists on that platform): `win_os_fsync_on_rdonly`, `win_os_ftruncate_same_size_on_rdonly`, `win_os_read_zero_on_wronly`, `win_os_write_empty_on_rdonly`, `win_rename_file_onto_dir`, `win_replace_file_onto_dir`, `win_scandir_cached_stat_size`.
On `posix` there are none. An unexpected divergence fails the run and is shrunk to a minimal program ([D-30](decisions/03-front-door-and-conformance.md#d-30-differential-conformance-compares-per-step-outcomes-and-final-trees-with-platform-aware-exclusions), [D-31](decisions/03-front-door-and-conformance.md#d-31-record-three-windows-crt-quirks-as-platform-scoped-known_divergences)).

Cannot show: behaviour of calls the generator does not produce, and nothing about power loss.

## 4. A real process kill

`tools/kill_crosscheck.py` (POSIX only; runs in the Linux and macOS CI cells) starts a real child process that runs a
saver, kills it with `SIGKILL` at each call boundary, reads the real directory, and compares it with the simulator's
all-persisted world for that boundary ([D-57](decisions/05-limits-shrinking-replay-observation.md#d-57-posix-real-sigkill-cross-check-tool-using-a-rawiobase-wrapper-and-unbuffered-pipe-handshake)). A control that drops one operation must make the comparison fail.

Cannot show: power-loss behaviour. A killed process leaves the page cache intact.

## 5. Controls that must fail

A check that cannot fail is not evidence, so each check has a known-bad twin and each refusal an allowed twin.

- **Mutation controls** (`tests/test_mutation_controls.py`): a no-op `fsync` is killed by `S4`, `S5` and `S7`; ignoring all
  barriers by `S5`; ignoring directory barriers by `S5`; a non-atomic rename by a source-and-destination check; ignoring
  the failed-fsync rule by `S9`. A no-op patch must produce zero mismatches, which shows the harness can report one.
- **Pruner mutants**: a pruner that drops everything, or ignores taint, breaks the pruned-versus-unpruned comparison.
- **Conformance controls** (`tests/test_conformance_quick.py`): a simulator with a planted bug (append at the cursor,
  `exists` always true, `ftruncate` ignoring length, rename over a directory, and others) must diverge within a bounded
  number of programs and shrink to a few steps.
- **Hostile suite** (`hostile/`, `tests/test_hostile.py`): every file declares its exit code and message and is run
  through the command line; one case per exit code runs in a real subprocess.
- **Classification tests**: every public callable of `os`, `io` and `fcntl` has exactly one class; injecting a fake
  callable is refused by default.
- **Coverage guards**: the quick conformance and enumerator comparisons fail if a generator stops producing a kind of
  step or call, so "no differences" cannot come from testing nothing.
- **Shape tests**: no function in `saver.py`, `barriers.py`, `materialize.py`, `patch.py`, `patch_stubs.py`, `cli.py`,
  `cli_args.py`, `report.py` or `tempdir.py` exceeds 60 lines; only the standard library is imported anywhere in
  `blackoutpy/`, `tools/` and `tests/`.

## 6. Documentation checked by a tool

`python tools/claim_check.py` runs six checks and exits 1 if any fails: (a) every `$ ... # exit N` command in the
README and `JUDGES.md` is run and its exit code compared; (b) every backticked repository path in the main documents
exists; (c) the numbers in the verification and conformance tables equal those in the evidence JSON; (d) `corpus`
reports all golden verdicts; (e) the hostile table names every file in `hostile/`; (f) no tracked file refers to a
private planning file. `python tools/gen_readme_tables.py --check` fails if a generated table is stale.

## Reproduce everything

```sh
python -m unittest discover -s tests
python tools/check_stdlib_only.py
python tools/claim_check.py
python tools/diff_reference.py --full --seed 20261219
python tools/conformance.py --programs 5000 --out evidence/conformance_full_$(python -c "import os;print(os.name)").json
python tools/kill_crosscheck.py          # Linux or macOS only
```

CI runs the suite on eight cells (Linux 3.11 to 3.14, macOS 3.11 and 3.14, Windows 3.11 and 3.14), the stdlib-only check,
a shorter conformance run, the kill cross-check on POSIX, and `claim_check` on one Linux cell.

## What none of this shows

Agreement between layers 1 and 2 is agreement with one specification. Layers 3 and 4 compare the simulator with the
operating system the tests ran on, for the calls the generators produce. No layer tests an actual power loss, and none
can say how a particular disk orders its writes. The strict and relaxed models bracket that behaviour; they do not
measure it. See [LIMITS.md](LIMITS.md).
