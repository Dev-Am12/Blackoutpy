# Architecture

How Blackoutpy is built and why it is built that way. For the rules themselves see [MODEL.md](MODEL.md); for what was
decided and what was rejected see the [decision index](../DECISIONS.md).

## Contents

- [The idea in one paragraph](#the-idea-in-one-paragraph)
- [The pipeline](#the-pipeline)
- [Module map](#module-map)
- [Invariants](#invariants)
- [One call, end to end](#one-call-end-to-end)
- [Adding a modelled call](#adding-a-modelled-call)
- [Tools outside the package](#tools-outside-the-package)

## The idea in one paragraph

A save function does a handful of file operations. Between any two of them the power can fail, and a real disk may
have made some of the earlier operations durable and others not. Blackoutpy records the operations (the operation
log), turns them into a small set of micro-operations, and writes down every combination the model allows at every
cut. It runs the user's `load()` on each combination and reports the failures, each shrunk to a minimum.

## The pipeline

![From save() to a verdict: record, translate, enumerate, check, shrink, report](../assets/pipeline.svg)

Text version: (1) `session`, `patch` and `vfs` record the calls on a virtual disk; (2) `model` and `worlds` translate
them into micro-operations and barriers; (3) `enumerate` and `observe` produce the disk states per crash point;
(4) `explore` and `checks` run `load()` on each state; (5) `shrink` reduces a failing state; (6) `report`, `replay`
and `materialize` present it.

## Module map

All modules are in `blackoutpy/` and use only the standard library ([D-01](decisions/01-spec-and-model.md#d-01-standard-library-only)).

| Layer | Module | Role |
| --- | --- | --- |
| Front door | `cli.py`, `cli_args.py` | `check`, `replay`, `demo` and `corpus` commands; argument parsers; exit codes 0, 1, 2 |
| | `saver.py` | `check_saver()`: runs old and new saves, argument-order detection, sanity checks |
| | `explore.py`, `checks.py` | Property exploration with pruning; built-in check factories |
| | `report.py`, `replay.py`, `jsonout.py`, `emit.py` | Deterministic reports and `bp1.` tokens; replay; `--json`; `--emit-test` |
| | `barriers.py`, `faults.py`, `materialize.py` | `--barriers`, `--fsync-fail`, `--materialize` |
| | `shrink.py`, `verdicts.py`, `errors.py` | Minimal failing world; verdict records; error classes |
| Model core | `model.py`, `worlds.py` | Log validation and micro-operations; barriers and worlds |
| | `enumerate.py`, `observe.py` | Crash-point enumeration, sampling, pruning by what `load()` can observe |
| Virtual disk | `vfs.py`, `fds.py`, `rawio.py` | In-memory disk and recorder; descriptors; buffered I/O matching CPython |
| | `readcalls.py`, `tempdir.py` | Read-only observation calls; deterministic `tempfile` |
| Interception | `session.py`, `patch.py`, `patch_stubs.py` | Recording sessions; `os`/`open` replacements; refusal and fallback stubs |
| | `classification.py` | Default-deny table of every public `os`, `io` and `fcntl` callable |
| Guards | `sweep.py`, `tripwire.py` | Alias rebinding; audit-hook tripwire for real writes |
| | `determinism.py`, `limits.py` | Seeded clocks and randomness; wall-clock watchdog |

Why the layers are cut this way: [D-10](decisions/02-virtual-disk.md#d-10-keep-vfs-volatile-only-with-an-integrated-operation-log-recorder) (volatile-only disk with an integrated recorder), [D-24](decisions/03-front-door-and-conformance.md#d-24-run-checks-on-a-rebuilt-vfs-under-interception) (checks run on a
rebuilt disk), [D-44](decisions/04-interception-and-refusal.md#d-44-default-deny-classification-table-and-fixed-accepted-not-modelled-list) (default-deny classification) and [D-45](decisions/04-interception-and-refusal.md#d-45-scoped-one-level-alias-sweep-lazy-audit-hook-tripwire-bytecode-guard-and-vfs-caps) (alias sweep and tripwire).

## Invariants

These are properties the tests pin, not aspirations.

- **A call the tool does not model is refused by name.** It is never passed to the real disk and never approximated
  ([D-18](decisions/02-virtual-disk.md#d-18-record-only-successful-calls-and-refuse-unmodelled-calls-loudly), [D-44](decisions/04-interception-and-refusal.md#d-44-default-deny-classification-table-and-fixed-accepted-not-modelled-list)). `tests/test_classification.py` fails if any public callable lacks exactly one class.
- **`SAFE` means exhaustive.** A search that had to sample reports `NO FAILURE FOUND ... (not a proof)` ([D-06](decisions/01-spec-and-model.md#d-06-compare-world-counts-against-the-exhaustive-threshold-after-pruning-m73)).
- **Reports are deterministic.** The same inputs and seed give byte-identical text and tokens
  ([D-55](decisions/05-limits-shrinking-replay-observation.md#d-55-session-scoped-determinism-shims-for-time-random-secrets-uuid4-urandom-and-getpid), `tests/test_report.py`).
- **The spec decides.** If code and `docs/MODEL.md` disagree the code is wrong; a change of meaning is a decision.
- **Every check can fail.** Tests carry a known-bad control for each check and an allowed twin for each refusal.
- **User mistakes end in one line and exit 2**, never a traceback ([D-27](decisions/03-front-door-and-conformance.md#d-27-cli-subcommands-exit-codes-and-clean-error-reporting)).
- **Files the tool writes are UTF-8 with `\n` line endings** on every platform ([D-29](decisions/03-front-door-and-conformance.md#d-29-reconfigure-stdoutstderr-to-utf-8-with-errorsreplace-at-cli-start)).

## One call, end to end

`os.replace(tmp, path)` inside `save()`:

1. `patch.py` has replaced `os.replace` for the duration of the session, so the call lands in a Python function
   instead of the real one. A real file is never touched.
2. The function maps the path into the virtual root and calls `Vfs.rename`; the disk records
   `{"call": "rename", ...}` in the operation log, only if the call succeeded ([D-18](decisions/02-virtual-disk.md#d-18-record-only-successful-calls-and-refuse-unmodelled-calls-loudly)).
3. Later, `model.py` translates that log entry into an atomic group of two micro-operations: link the new name,
   unlink the old one (`docs/MODEL.md` section 3.4).
4. `worlds.py` places it among the other units, and a later `fsync` of the directory marks the group forced.
5. `enumerate.py` offers it, or not, in each world at each crash point, and `shrink.py` keeps it in a failing
   state only if it is needed to fail.

## Adding a modelled call

1. Add the name to `blackoutpy/classification.py` in the right class (a new name is refused until it is classified).
2. Implement it on `Vfs` or `FakeFds` and record it in the operation log with the exact dictionary of MODEL.md 3.2.
3. Bind it in `patch.py` and make sure `tests/test_patch.py` restores the original after the session.
4. Add a conformance step to `tools/conformance_programs.py` so the real OS is asked the same question.
5. Add an allowed twin and a refused twin in `hostile/`, then run `python tools/gen_readme_tables.py --write`.

## Tools outside the package

`tools/ref_enumerator.py` (second enumerator), `diff_reference.py`, `conformance.py` with `conformance_programs.py`,
`kill_crosscheck.py`, `check_stdlib_only.py`, `gen_readme_tables.py` and `claim_check.py`. What each one shows is in
[VERIFICATION.md](VERIFICATION.md).
