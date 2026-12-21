# Decisions: Failure model and documentation checks

Failed fsync, barrier analysis, materialized trees, the generated README tables and the claim checker. Part of the [decision index](../../DECISIONS.md).

## Contents

- [D-59: Refusing equal old/new, shared relative-path error helper, explore seed forwarding, and test speedups](#d-59-refusing-equal-oldnew-shared-relative-path-error-helper-explore-seed-forwarding-and-test-speedups)
- [D-60: File fsync EIO injection, escaped fault handling, optional replay ff key, and S9 corpus](#d-60-file-fsync-eio-injection-escaped-fault-handling-optional-replay-ff-key-and-s9-corpus)
- [D-61: Side-list barrier call sites and barrier-necessity ranking without re-running save](#d-61-side-list-barrier-call-sites-and-barrier-necessity-ranking-without-re-running-save)
- [D-62: Materializing full persisted trees of failing worlds to an empty or new directory](#d-62-materializing-full-persisted-trees-of-failing-worlds-to-an-empty-or-new-directory)
- [D-63: Killing the non-atomic rename mutant via src+dst observation alongside S1..S9](#d-63-killing-the-non-atomic-rename-mutant-via-srcdst-observation-alongside-s1s9)
- [D-64: Nested conformance generator, Windows file-onto-dir divergences, and scandir step-index fix](#d-64-nested-conformance-generator-windows-file-onto-dir-divergences-and-scandir-step-index-fix)
- [D-65: G2 fix package (os.fsync file objects, replay candidate cap, empty barriers line, --order help, accepted os.umask)](#d-65-g2-fix-package-osfsync-file-objects-replay-candidate-cap-empty-barriers-line---order-help-accepted-osumask)
- [D-66: README truth pass, generated contrast and gallery tables, and backticked-path check](#d-66-readme-truth-pass-generated-contrast-and-gallery-tables-and-backticked-path-check)
- [D-73: Shared claim_check parser, single-source forbidden list, and unweakened doc/claim tests](#d-73-shared-claim_check-parser-single-source-forbidden-list-and-unweakened-docclaim-tests)
- [D-74: Code-shape test covers saver.py, barriers.py, and materialize.py](#d-74-code-shape-test-covers-saverpy-barrierspy-and-materializepy)

## D-59: Refusing equal old/new, shared relative-path error helper, explore seed forwarding, and test speedups

- **Decision:** Put `EQUAL_OLD_NEW_MSG`, `is_absolute_path`, and `reject_outside_root` in `blackoutpy/errors.py`. Refuse `old == new` (Python equality on JSON values) with `UsageError` in both `check_saver()` and `cli._cmd_check()` while leaving `cli._cmd_replay()` unchanged so existing tokens remain replayable. Have `blackoutpy/patch.py` and `blackoutpy/readcalls.py` delegate `_reject_outside` (and `patch._is_absolute`) to those helpers; relative paths (including Windows drive-relative paths like `C:rel.tmp`) receive the actionable working-directory message, while absolute and rooted-without-drive paths keep the existing outside-root message consistently across Python 3.11-3.14. Forward `seed` to `run_recorded()` in `explore()`. Add descriptions for all undocumented `hostile/*.py` files in `tools/gen_readme_tables.py`. Speed up slow tests without weakening assertions or changing production code: use `seed=7` for the conformance replace-keeps-source control, `--programs 5` for the conformance CLI determinism check, write at offset 0 for the 16-write sampled test (while asserting `total_world_count > 16384`), use fewer namespace-heavy logs for the tuple-order control, shorten the watchdog/sleep loop parameters in `test_determinism.py::test_H`, run four subcommand `--help` checks in-process in `test_cli.py::test_E`, and cache identical subprocess `argv` results inside `test_all_documented_commands_match_exit_codes`.
- **Context:** G2a review found equal `old`/`new` yielding vacuous `SAFE` verdicts (F-31), relative paths giving an unhelpful outside-root error (F-32), `explore()` ignoring `seed` when recording (F-30), undocumented hostile cases in the generated README table, and quick-tier tests running close to the quick-tier budget.
- **Alternatives rejected:**
  - Also refusing `old == new` in `replay`: rejected because replay should stay able to reproduce tokens produced earlier.
  - Relying on `ntpath.isabs` directly: rejected because Python 3.13 changed `ntpath.isabs` for rooted paths without a drive letter.
  - Optimizing production `session.activate()` / `patch.install()` inside this step: rejected because the task explicitly forbids changing production behaviour for speed here.
  - Lowering assertion strength in slow tests: rejected because each sped-up test keeps its original property and adds explicit bounds where needed.
- **Consequences:** Vacuous `old == new` checks fail cleanly with exit `2`, relative-path mistakes tell users how to build paths from `save()`'s path argument, `explore(..., seed=...)` is deterministic across `uuid4`/`time`/`random`, every hostile case has a plain description in `README.md`, and the quick tier runs comfortably under budget.

## D-60: File fsync EIO injection, escaped fault handling, optional replay ff key, and S9 corpus

- **Decision:** Add `blackoutpy/faults.py` (`parse_fsync_fail`, `FsyncFault`) and wire an optional `fault` tracker into `FakeFds` (counting file `fsync`/`fdatasync` calls only; directory descriptors are never counted or failed). When call `N` must fail, record the failure via `Vfs.fsync(..., fail=True)` or `Vfs.fdatasync(..., fail=True)` and raise a fresh `OSError(errno.EIO, os.strerror(errno.EIO))` remembered by identity on `fault.injected_error`. In `session._execute_once()`, an escaping `fault.injected_error` ends the run cleanly with `fsync_escaped=True` (never routed through `record_tool_error`, never wrapped in `WorkloadError`, and skipping the post-save sanity load in `check_saver()` and `replay()`). In `check_saver(..., fsync_fail=...)`, measure `M` from a failure-free main run, raise `UsageError` when `N > M` (or when `M == 0` under `"each"`), and print the `fsync-fail:` lines using two spaces after the colon. Under `"each"`, explore the failure-free case plus every `N` in `1..M`, rank verdicts `UNSAFE > DEPENDS ON FILESYSTEM > NO FAILURE FOUND > SAFE`, and render the failure block (and replay token `ff`) from the first run reaching the worst verdict for each property. Add optional key `ff` to `bp1.` replay tokens only when active so existing tokens and `demo` stay byte-identical. Add `s9_save` to `examples/gallery.py` (`LOG_GALLERY["S9"]`, `fsync_fail=1`) and extend `corpus` to `S1..S9`.
- **Context:** Real savers that catch and retry a failed `fsync` still expose unpersisted data after rename under the failed-fsync model (`docs/MODEL.md` M6, golden row `S9`); injecting `EIO` from Python lets authors test that bug class directly without editing logs by hand.
- **Alternatives rejected:**
  - Failing directory descriptors (`fsyncdir`) during `--fsync-fail`: rejected because the feature explicitly targets file sync calls only.
  - Recording the injected `EIO` through `record_tool_error`: rejected because the F-16 swallow detector would turn a caught `EIO` (like `S9`'s retry) into exit `2`.
  - Always including `"ff": null` in `bp1.` replay tokens: rejected because existing tokens and `demo` output must remain byte-identical.
  - Silently succeeding when `--fsync-fail N` exceeds `M` or when `M == 0` under `"each"`: rejected because silent no-ops hide misconfigured fault tests.
- **Consequences:** `S9` reproduces the golden operation log and all six `UNSAFE` columns with real code, `corpus` verifies `9 of 9` golden savers, `S5` with escaping `EIO` stays `SAFE` with the escaped note, `"each"` handles multi-fsync savers cleanly, and existing tokens and `demo` remain unchanged.

## D-61: Side-list barrier call sites and barrier-necessity ranking without re-running save

- **Decision:** Capture `(basename, lineno, funcname)` for `fsync`, `fdatasync`, and `fsyncdir` calls in `Vfs._sites` (exposed via `Vfs.sites()` and stored as `RecordedRun.sites`, excluded from `oplog()`, fingerprints, tokens, and two-run determinism checks). Identify skipped frames by walking `sys._getframe()` past `blackoutpy/`, `<frozen ...>`, and stdlib prefixes derived live from `sysconfig.get_paths()` (`stdlib`, `platstdlib`) and `sys.prefix`, using `path_mod`-aware separator normalization. Add `blackoutpy/barriers.py` (`barrier_report`) to drop each recorded non-failed barrier in turn (capped at the first forty barriers, with a note when truncated), then test up to ten pairs of `REDUNDANT ALONE` calls in index order for `NEEDED TOGETHER`, skipping ranking when baseline `ATOMICITY` and `DURABILITY` are both `UNSAFE`. Pass `baseline_result` from `check_saver()` so the baseline is not explored twice. Expose `barriers=False` on `check_saver()` (`Report.barriers`) and `--barriers` on `check`, refusing `--barriers` combined with `--fsync-fail`.
- **Context:** Authors need to know which `fsync` and `fsyncdir` calls actually preserve safety versus which ones are redundant, without altering canonical operation logs or replay tokens.
- **Alternatives rejected:**
  - Embedding call sites inside the operation log JSON: rejected because it would change operation-log fingerprints, replay tokens, and golden logs.
  - Re-running `save()` for each barrier removal: rejected because removing entries from the recorded log is exact, deterministic, and avoids re-executing user code.
  - Hard-coding stdlib directory paths: rejected for portability across virtual environments, operating systems, and Python versions.
- **Consequences:** `demo`, reports without `--barriers`, canonical logs, and replay tokens stay byte-identical; `--barriers` cleanly reports `LOAD-BEARING`, `REDUNDANT ALONE`, and `NEEDED TOGETHER` sites using user-facing basenames and line numbers.

## D-62: Materializing full persisted trees of failing worlds to an empty or new directory

- **Decision:** Add `blackoutpy/materialize.py` (`validate_materialize_dir`, `materialize_report`) and wire `materialize=None` on `check_saver()` and `--materialize DIR` on `check`. Store failing-world tuples `(prop_name, log, world, timeline_text)` on `Report.failing_worlds` (default `()`), preserving `Report.failing_details` unchanged. Rebuild each failing property's entire persisted disk tree via `blackoutpy.worlds.apply_world()` (skipping entries whose parent directory is absent), writing empty directories, unobserved files with exact bytes, and `TIMELINE.txt` (UTF-8, LF, matching the failure block from `{PROP} failure:` through `replay token:`). Validate upfront that `DIR` is absent or an empty directory, refuse absolute or parent-traversal names before writing, turn `OSError` into `UsageError` (exit `2`), and leave `DIR` uncreated when nothing fails (printing `materialize: nothing to write, no failing world`).
- **Context:** Inspecting a failing world in a real folder lets developers reproduce `load()` failures directly with standard tools; materializing only observed paths would hide unobserved files and empty directories created by the saver.
- **Alternatives rejected:**
  - Materializing only `observes` items: rejected because unobserved files and empty directories belong to the real disk state.
  - Overwriting or deleting a non-empty `DIR`: rejected to avoid destroying user files.
  - Creating an empty `DIR` when all checks pass: rejected so passing runs leave the real filesystem untouched.
- **Consequences:** Failing runs produce inspectable `atomicity/` and `durability/` trees matching `apply_world()` byte-for-byte with real `load()` reproducing the reported error, while passing runs, `demo`, and reports without `--materialize` stay unchanged.

## D-63: Killing the non-atomic rename mutant via src+dst observation alongside S1..S9

- **Decision:** Keep the golden comparison across `S1..S9` for all four model columns in `tests/test_mutation_controls.py`: mutants `(a)` (`fsync` no-op), `(b)` (all barriers ignored), `(c)` (`fsyncdir` ignored), and `(e)` (`fsync` failure rule ignored) are each killed by named golden rows. For mutant `(d)` (non-atomic `rename`), assert that observing both `d/tmp` and `d/settings` kills the mutant (exposing `(b"NEW", b"NEW")`, absent when rename is atomic) and explicitly note that `S1..S9` alone return no mismatches because no golden entry observes the source name alongside the destination.
- **Context:** Measured during step 4.5: splitting `U(d, tmp)` and `L(d, settings, 2)` leaves every golden verdict unchanged across `S1..S9` because none of those entries observes `d/tmp`.
- **Alternatives rejected:**
  - Editing `tests/golden_verdicts.json` inside this step: forbidden (`DO NOT TOUCH`).
  - Weakening mutant `(d)` or asserting a nonexistent golden killer: dishonest and violates V7.
- **Consequences:** Every one of the five mutations has a reproducible failing control (and a no-op control that produces zero mismatches), and the gap in `S1..S9` source-name observation is surfaced clearly for future review.

## D-64: Nested conformance generator, Windows file-onto-dir divergences, and scandir step-index fix

- **Decision:** Extend `tools/conformance_programs.py` with nested names (`d/sub`, `e/sub`, `d/sub/p`, `d/sub/q`, `e/sub/r`) and step kinds `walk`, `isdir`, and `isfile`. Target `rename`/`replace` onto `"d"` (always a directory) without adding `DIR_NAMES` entries to `known_files`, preventing subsequent steps from treating directories as files. Add `win_rename_file_onto_dir` (`FileExistsError` vs `IsADirectoryError`) and `win_replace_file_onto_dir` (`PermissionError` vs `IsADirectoryError`) to `KNOWN_DIVERGENCES` in `tools/conformance.py`, with matching live checks in `tests/test_conformance_quick.py::test_D_known_divergences_still_exist_on_this_platform`. Restrict `_open_paths_in_program()` to steps before `step_index` so a later `os_close` does not hide an open file during `scandir`. Record `python_version` and aggregated `known_divergences` counts in `--out` JSON files, render the README conformance table from `evidence/conformance_full_*.json`, and raise the CI conformance step count in `.github/workflows/ci.yml`.
- **Context:** The first full Windows run surfaced real NTFS error-code differences for renaming/replacing files onto existing directories, a generator state bug that added directory names to `known_files`, and a matcher bug where a later `os_close` masked an open file during `scandir`.
- **Alternatives rejected:**
  - Changing `blackoutpy/vfs.py` to mimic Windows error codes: rejected because the specification defines POSIX semantics (`docs/MODEL.md`) and `blackoutpy/` is untouched in this step.
  - Excluding `rename`/`replace` onto directories on Windows: rejected because comparing the real Windows error against the documented divergence validates both paths.
- **Consequences:** Full Windows conformance finishes with zero unexpected divergences, `README.md` renders the committed evidence table deterministically, and CI verifies the nested conformance suite on all matrix cells.

## D-65: G2 fix package (os.fsync file objects, replay candidate cap, empty barriers line, --order help, accepted os.umask)

- **Decision:** (1) F-34: convert objects carrying a callable `fileno()` inside `patch._os_fsync` and `patch._os_fdatasync` before fake/real dispatch, forwarding invalid objects directly to the real `os.fsync`/`os.fdatasync` so the host `TypeError` text is never hard-coded. (2) F-33: in `replay._candidate_worlds`, check `math.prod(len(opt) for opt in options) > MAX_REPLAY_CANDIDATES` (`65536`) before constructing any `World`, raising `UsageError` with the exact message; also run `_candidate_worlds` under `time_limit(checks_timeout)`. (3) F-36: in `barriers._render_lines`, print `  no fsync, fdatasync or directory fsync call was recorded` when no barriers were recorded. (4) F-37: add `metavar="ORDER"` and clarify `--order` help text in `cli.py` while keeping choices unchanged. (5) F-38: move `os.umask` from `_OS_REFUSED` to `_OS_ACCEPTED` in `classification.py` and implement a session-scoped counted no-op in `patch.py` starting at `0o022` (returning the previous mask and never calling the host `os.umask`), restoring the original `os.umask` callable on exit or error while keeping `os.register_at_fork` refused.
- **Context:** G2 execution review uncovered five usability and robustness defects (false `EBADF` on `os.fsync(f)`, exponential torn-candidate replay blowup, silent empty `--barriers` output, cluttered `--order` help text, and unnecessary refusal of `os.umask`).
- **Alternatives rejected:**
  - Hard-coding the `TypeError` message for invalid `os.fsync` arguments: rejected for portability across Python versions.
  - Reading the real host `os.umask` inside the session: rejected because verdicts must not depend on the user's host umask.
  - Changing the `bp1.` token format to store tear indices: rejected because existing tokens must remain valid.
- **Consequences:** All five defects are fixed without altering any verdict, replay token, or `demo` output; `corpus` remains `9 of 9` and `os.umask` calls are counted on `accepted:`.

## D-66: README truth pass, generated contrast and gallery tables, and backticked-path check

- **Decision:** Add `contrast-table` (`S1`, `S3`, `S5`) and `gallery-table` (`S1` to `S9`) generators to `tools/gen_readme_tables.py` sourced from `tests/golden_verdicts.json` (truncating long gallery titles cleanly so rows stay within the line-length limit). Restructure `README.md` so the pitch, contrast table, and one-line summary of `--fsync-fail`, `--barriers`, and `--materialize` appear before `demo`; remove the stale `fsync` failure bullet; list all three committed evidence files in `evidence/README.md`; add the Comparison section using only the stated verified facts; and add drift controls plus regression checks for `not injected yet` and backticked repository paths in `tests/test_readme_tables.py` and `tests/test_docs_commands.py`. Redirect `--materialize` commands to a temporary directory inside `tests/test_docs_commands.py` so running the documented command leaves the working tree clean.
- **Context:** G2 review found stale claims in `README.md` (claiming `fsync` failure was not injected yet and listing eight savers) and `evidence/README.md` (omitting `conformance_full_posix.json`).
- **Alternatives rejected:**
  - Typing the contrast and gallery tables by hand: rejected because generated tables cannot drift from `tests/golden_verdicts.json`.
  - Leaving `--materialize out` unexecuted in `tests/test_docs_commands.py`: rejected because every documented `$` command must run and verify its exit code.
- **Consequences:** Every README table matches its source file, every documented `$` command runs cleanly, no stale `not injected yet` text remains, and every backticked repository path is verified to exist.

## D-73: Shared claim_check parser, single-source forbidden list, and unweakened doc/claim tests

- **Decision:** Move the fenced-block parser, command runner, PowerShell command mapping, backticked-path checker, and `FORBIDDEN_SUBSTRINGS` tuple into `tools/claim_check.py`, and import them from `tests/test_docs_commands.py` and `tests/test_claim_check.py`. Exclude only `tools/claim_check.py` itself from the text scan of check `(f)` (its filename is still checked). Split check `(c)` between the `<!-- BEGIN conformance-table -->` region and the preceding three-column rows of `## Verification`, and share `cmd_cache` between checks `(a)` and `(d)` so `corpus` runs once per invocation. Keep `tests/test_docs_commands.py` and `tests/test_claim_check.py::test_cli_passes_on_repository` both running their full checks without cross-test skipping.
- **Context:** Step 5.3 consolidates repository claim verification into one runnable CLI tool executed by CI on Linux Python 3.12 while avoiding duplication of parsing rules or obfuscating the stray-artifact list.
- **Alternatives rejected:**
  - Duplicating the command parser and forbidden-string list in both `tools/claim_check.py` and `tests/test_docs_commands.py`: rejected because the two copies could drift.
  - Obfuscating the forbidden substrings so `claim_check.py` could scan itself: rejected because reviewers need to read the exact rule plainly.
  - Skipping `diff_reference.py --quick` inside `test_docs_commands.py` or depending on test execution order: rejected because every test must remain valid when run alone and unweakened.
- **Consequences:** Standalone `python tools/claim_check.py` checks every claim with one line per check, `tests/test_docs_commands.py` reuses the shared helpers, and the quick tier remains honest even though it executes `diff_reference.py --quick` from both the standalone docs test and the end-to-end `claim_check.py` CLI test.

## D-74: Code-shape test covers saver.py, barriers.py, and materialize.py

- **Decision:** Keep `blackoutpy/patch.py` untouched (per `D-72`), split `_run_each_fsync_report` and `check_saver` in `blackoutpy/saver.py` and `barrier_report` in `blackoutpy/barriers.py` into private helpers of at most forty lines each using an internal `cfg` dict to avoid bloated parameter lists, and enforce the sixty-line ceiling across `blackoutpy/saver.py`, `blackoutpy/barriers.py`, and `blackoutpy/materialize.py` in `tests/test_code_shape.py`.
- **Context:** Step 5.5 asks to split the three longest functions in `saver.py` and `barriers.py` and add a test checking three modules without touching `patch.py`.
- **Alternatives rejected:**
  - Passing every option individually between private helpers in `saver.py`: rejected because long signatures alone push helper spans over forty lines and obscure data flow.
  - Including `blackoutpy/patch.py` in `tests/test_code_shape.py`: rejected because `_build_replacements` is explicitly kept as-is under `D-72`.
  - Adding an xfail or exception list inside `tests/test_code_shape.py`: rejected because tests should enforce clean invariants without carve-outs.
- **Consequences:** Every function in `saver.py`, `barriers.py`, and `materialize.py` stays well below forty lines, public signatures stay unchanged, and CLI outputs remain byte-identical.
