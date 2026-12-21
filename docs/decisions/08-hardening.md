# Hardening decisions

Judgment calls from the last hardening pass. Back to the [index](../../DECISIONS.md).

## D-75: Preload refused modules and guard them with the audit hook

- **Decision:** Import the top-level module of every `MODULE_REFUSALS` key once when `session.py` is imported, and refuse the `sqlite3.connect` and `subprocess.Popen` audit events with the same message text.
- **Context:** Stubs were installed only for modules already imported, so `import sqlite3` inside `save()` created a real database on the first recording run.
- **Alternatives rejected:**
  - Importing inside `activate()` or `patch.install()`: the determinism shims are active by then, and modules capture shimmed functions.
  - Preloading alone: `import _sqlite3` goes around the stub.
- **Consequences:** Lazy imports are refused on the first run with the named message.

## D-76: Build the old state for in-place savers by retrying from an empty file

- **Decision:** If `save(old)` raises `FileNotFoundError` on the empty disk, retry once from an empty `data/state.json`, call `save(old)` twice, and print a `setup:` line. `replay` shares the same code.
- **Context:** Savers that open with `r+b` or rename the old file first could not be checked at all.
- **Alternatives rejected:**
  - A `--setup-file` option: a first-time user would have to discover it.
  - Calling `save(old)` once: a saver that renames to `.bak` first would leave the empty placeholder there.
- **Consequences:** Savers that work on an empty disk behave exactly as before. A saver that needs real earlier content exits 2 and says so.

## D-77: Record tear points only for large torn worlds; materialize with fsync-fail

- **Decision:** A replay token gets a `tears` key only when the search without it would exceed the candidate cap. `--fsync-fail each` uses the same report finalization as a normal run.
- **Context:** `check` could print a token that `replay` rejected, and `--fsync-fail each --materialize` wrote nothing.
- **Alternatives rejected:**
  - Always writing `tears`: existing tokens would change.
  - Raising the cap: the search grows exponentially.
- **Consequences:** Existing tokens are byte-identical.

## D-78: Escape user text, bound echoed values, handle interrupts and closed pipes

- **Decision:** Escape everything outside printable ASCII in reports and error lines, shorten the old value on the `scenario:` line, exit 130 on Ctrl-C and exit quietly when stdout is closed.
- **Context:** An exception message containing newlines could imitate a verdict line.
- **Alternatives rejected:**
  - `repr()` for escaping: it doubles backslashes and adds quotes.
- **Consequences:** Ordinary ASCII reports are unchanged.

## D-79: One timeout injection, then a hard exit on the command line only

- **Decision:** The watchdog raises `TimeLimitError` in the checked code once. If the block is still running after a grace period, the command line tool writes one line and ends the process with exit 2. Library callers are never killed.
- **Context:** A loop with a bare `except:` caught the single timeout and ran forever.
- **Alternatives rejected:**
  - Raising the error repeatedly: it could interrupt the watchdog's own cleanup, and where it landed differed between Python versions.
  - Hard exit for library callers: `check_saver()` must not end its host process.
- **Consequences:** A library caller cannot stop code that swallows the timeout and loops.

## D-80: Generate the measured-evidence table and pin quoted output

- **Decision:** `tools/gen_readme_tables.py` renders the stats table from the tests, hostile files, golden file, evidence files and CI workflow; a test checks the README's quoted report lines against real output.
- **Context:** Hand-typed numbers went stale as soon as tests were added.
- **Alternatives rejected:**
  - Running the suite to count tests: slow and recursive; counting `test*` methods with `ast` is enough.
- **Consequences:** Adding a test or hostile case requires `gen_readme_tables.py --write`.

## D-81: Machine-readable --json output for check and replay

- **Decision:** Add `blackoutpy/jsonout.py` and a `--json` flag on `check` and `replay` that writes one sorted-key, ASCII JSON object with schema version `1` and one trailing newline on stdout (and the same content to `--out`). On errors (including argument-parsing errors), keep the existing stderr line and also write `{"error": ..., "exit_code": ..., "schema": 1}` to stdout. Leave non-`--json` output unchanged.
- **Context:** CI jobs needed to read verdicts, failure details, and replay tokens without scraping prose reports.
- **Alternatives rejected:**
  - Changing the default output to JSON: rejected because human judges read the text report directly.
  - Emitting JSON errors only on stderr: rejected because CI consumers parse stdout with a single schema regardless of exit status.
  - Embedding JSON formatting directly inside `blackoutpy/cli.py`: rejected to keep CLI orchestration separate from serialization and avoid growing `cli.py`.
- **Consequences:** CI consumers get a stable ASCII JSON contract across success, failure, and error paths, while human text output remains byte-identical.

## D-82: Repeatable --setup-file NAME=PATH places initial files under data/ before save(old)

- **Decision:** Add repeatable `--setup-file NAME=PATH` on `check` and `replay` and `setup_files` (`dict[str, bytes]`) on `check_saver()` and `replay()`. Validate `NAME` as a single filename (rejecting empty, `/`, `\`, `.`, `..`, NUL, drive letters, and duplicates) and read `PATH` as raw bytes placed at `data/NAME` before `save(old)` runs. Disable automatic empty-file retry whenever setup files are supplied, print `setup:      files placed before save(old): ...` (sanitized and sorted) directly after `scenario:`, and keep the `bp1.` replay token format unchanged.
- **Context:** Savers that parse real earlier content (for example updating a field inside an existing JSON document) still failed even after the empty-file retry of `D-76`.
- **Alternatives rejected:**
  - Embedding setup file bytes inside the `bp1.` replay token: rejected because existing tokens stay compact and unchanged, and mismatched setup files already fail fingerprint or legality checks.
  - Allowing subdirectories in `NAME`: rejected to keep the option minimal and prevent path-traversal mistakes.
  - Still running the empty-file retry when `--setup-file` is provided: rejected because replacing explicit initial files with an empty `data/state.json` would hide user mistakes.
- **Consequences:** Savers needing real prior files now check and replay cleanly without changing token format, while runs without `--setup-file` stay byte-identical.

## D-83: Emit self-contained unittest regression files with --emit-test

- **Decision:** Add `blackoutpy/emit.py` and `--emit-test PATH` on `check`. When `exit_code` is `1`, write a deterministic, UTF-8, LF `unittest` file that loads `FILE.py` specs relative to the emitted test file (or module specs with `importlib.import_module`), calls `blackoutpy.check_saver` with the same `old`, `new`, `order`, `model`, `torn`, `fsync_fail`, and `seed` embedded via `json.loads(repr(json.dumps(...)))`, and asserts `exit_code == 0` with `report.text` as the failure message. Refuse an existing `PATH` upfront with exit `2`. When nothing fails, write nothing and print `emit-test: nothing to write, no failing world` (suppressed in `--json` mode so stdout remains one JSON object).
- **Context:** A failing crash-safety check should be easy to turn into a regression test in the user's own project without manual copy-paste or absolute paths.
- **Alternatives rejected:**
  - Embedding absolute paths to user saver files: rejected because emitted tests must stay portable across machines and match repository determinism rules.
  - Pasting raw Python literals or f-strings from user JSON values: rejected because quotes, backslashes, newlines, or triple quotes could break syntax or inject code.
  - Overwriting an existing file at `PATH`: rejected to avoid clobbering user tests silently.
- **Consequences:** Failing checks produce portable, injection-safe `unittest` files with no timestamps or absolute paths, while passing checks write nothing.

## D-84: Share the documented-command cache in claim_check and test Windows shell quoting in CI

- **Decision:** Add a module-level `SHARED_CMD_CACHE`, `cache_key()` (normalizing `--materialize <dir>`), and `run_cmd_cached()` in `tools/claim_check.py`, and default `check_doc_command_line`, `check_documented_commands`, `check_corpus_verdicts`, `run_checks`, and `main` to `SHARED_CMD_CACHE`. Have `tests/test_claim_check.py` call `claim_check.main([])` in-process and have `tests/test_docs_commands.py` reuse `SHARED_CMD_CACHE` and `run_cmd_cached()`. Add one Windows step to `.github/workflows/ci.yml` running the README's S1 command in Windows PowerShell 5.1 (`shell: powershell`, escaped JSON form) and in `cmd` with `--old-file`/`--new-file`, checking exit code `1`, without adding matrix cells.
- **Context:** `tests/test_claim_check.py` and `tests/test_docs_commands.py` re-ran the same documented commands (including `tools/diff_reference.py --quick`), and no CI step verified the README's quoted-JSON S1 command in real Windows shells.
- **Alternatives rejected:**
  - Persisting a subprocess cache on disk: rejected because serializing `CompletedProcess` objects adds temp-file state and cleanup complexity when calling `claim_check.main([])` in-process achieves full sharing cleanly.
  - Adding a new CI matrix cell for Windows shell quoting: rejected because the README stats table counts matrix cells and one step on existing Windows cells covers both PowerShell 5.1 and `cmd`.
  - Removing known-bad controls to save time: rejected because every control must remain executable and capable of failing.
- **Consequences:** Each documented command runs at most once per test-suite process while every known-bad control remains active. The GitHub Actions YAML step itself can only be verified on GitHub.

## D-85: Split patch.py and cli.py under 500 lines and replace private Vfs/FakeFds accesses

- **Decision:** Move refusal stubs, `ENOSYS`/`ENOTSUP` fallbacks, module refusals, `shutil.copy2` fallback, and default-deny scanning from `blackoutpy/patch.py` into `blackoutpy/patch_stubs.py` (re-exporting `_enosys` and `_listxattr_enotsup` for existing tests). Move `BlackoutpyParser` and the argument-parser builders from `blackoutpy/cli.py` into `blackoutpy/cli_args.py`. Add `Vfs.ensure_setup_dir()`, `FakeFds.check_open()`, and `FakeFds.stat_info()` so `tempdir.py` and `readcalls.py` stop accessing private fields directly. Extend `tests/test_code_shape.py` to check the new modules and enforce the 500-line ceiling on all four split modules.
- **Context:** `patch.py` and `cli.py` had grown past the 500-line guideline, and `tempdir.py` / `readcalls.py` relied on private attributes with `noqa` suppressions.
- **Alternatives rejected:**
  - Leaving `patch.py` and `cli.py` intact and raising the size guideline: rejected because splitting cohesive responsibilities keeps both modules easy to audit without changing behaviour.
  - Editing `tests/test_shutil_modules.py` to import from `patch_stubs`: rejected to stay strictly within the allowed file list and keep internal test imports compatible.
- **Consequences:** All four split modules stay at or below 500 lines, replacement installation order and CLI output remain byte-identical, and `tempdir.py` / `readcalls.py` use only public `Vfs` and `FakeFds` methods.

## D-86: Raise POSIX-style OSError or named refusals on virtual root and open(directory)

- **Decision:** In `blackoutpy/vfs.py`, handle the root path `""` directly without triggering `OpLogError`: `mkdir("")` raises `EEXIST`, `rmdir("")` raises `ENOTEMPTY` when non-empty and `EBUSY` when empty, `unlink("")` raises `EISDIR`, `rename("", dst)` raises `VfsUnsupportedError` (directory rename refusal), and `rename(file, "")` raises `EISDIR` (`ENOENT` if the source is missing). In `blackoutpy/rawio.py`, `open_virtual()` and `VirtualRaw.__init__()` reject open directory descriptors with `IsADirectoryError` (`errno.EISDIR`) on every platform, including Windows, while `os.open(dir, os.O_RDONLY)` plus `os.fsync` continues to work. Remove the duplicate `shutil.rmtree` patch from `tempdir.py` and the `_keep_patch_rmtree` helper from `session.py`, and describe the checker contract in words in `checks.py`.
- **Context:** Calling namespace operations on the virtual root leaked `OpLogError: path must not be empty`, and `open()` on a directory either succeeded until read or failed with a misleading `lseek` message. Windows raises `PermissionError` for real directories while POSIX raises `IsADirectoryError`.
- **Alternatives rejected:**
  - Matching Windows `PermissionError` for `open(dir)` on Windows: rejected because `docs/MODEL.md` section 9 specifies POSIX-style semantics consistently across platforms, and `vfs.py` / `fds.py` already raise `EISDIR` for directory targets.
  - Refusing all root namespace calls with `UnsupportedCallError`: rejected because `FileExistsError`, `ENOTEMPTY`, `EBUSY`, and `IsADirectoryError` match what POSIX callers expect and already mirror non-root directory behaviour.
- **Consequences:** Root namespace mistakes and `open(dir)` fail with clean POSIX errors without touching operation logs or replay tokens. Distinct directory `st_ino` values were deferred pending permission to update two existing tests outside this step's allowed file list (`tests/test_readcalls.py` and `tests/test_scandir.py`).

## D-87: An emitted test must run wherever the check ran

- **Decision:** `--emit-test` embeds setup files (as hex inside the JSON text) and a non-default `--timeout`. A `FILE.py`
  spec that has no relative path from the output file (another Windows drive) is refused before the check runs.
- **Context:** A test emitted after `--setup-file` could never pass, and the cross-drive refusal came after the check,
  so the finished report was never printed.
- **Alternatives rejected:**
  - Embedding an absolute path for the other-drive case: rejected because the file would not be portable.
  - Refusing `--emit-test` together with `--setup-file`: rejected because savers that need prior content are the ones
    most in need of a regression test.
- **Consequences:** Emitted tests reproduce the checked scenario. Other-drive layouts need the module form or an output
  path on the saver's drive.

## D-88: Fix strict shrink monotonicity, ReadTrap inode mismatch, and wrapped fsync EIO

- **Decision:** Scan upward in `shrink._shrink_strict` instead of binary-searching prefix lengths, drop the cross-numbering `trap.read_inodes & tainted_all` intersection in `explore._record_trap_hits` (relying on `trap.paths` against `obs_files`), and accept an injected fsync `EIO` anywhere in the escaping exception's `__cause__` or `__context__` chain in `session.py`. Also renumber the duplicate `D-86` emitted-test entry to `D-87`.
- **Context:** Non-monotonic failing predicates could skip a shorter strict prefix under binary search; rebuilt `Vfs` inode ids did not match operation-log inode ids and caused spurious observation expansions; savers wrapping a failed `fsync` with `raise SaveError() from exc` were rejected as `WorkloadError`.
- **Alternatives rejected:**
  - Keeping the `read_inodes` intersection by remapping rebuilt `Vfs` inodes to log inodes: rejected because `ReadTrap.paths` already records every file path looked up on the rebuilt `Vfs`, which has no hard links or symlinks.
  - Matching only direct `exc is fault.injected_error`: rejected because M6.1 allows the injected `EIO` to escape, and wrapping it in an application exception still aborts the save without acknowledging.
  - Changing `report.make_replay_token` to emit `tears` below `MAX_REPLAY_CANDIDATES`: deferred because `S6` has multiple legal tear choices and `tests/test_replay.py` explicitly asserts that the `S6` torn token omits `tears`.
- **Consequences:** Strict shrinking returns the true shortest failing prefix within the check cap, pruning no longer triggers spurious expansions from inode renumbering, and wrapped fsync `EIO` escapes reach a verdict. Item (a) (`tears` below the candidate cap) remains open pending direction on the `S6` replay token test.

## D-89: Small input, output, timeout, and tripwire guards

- **Decision:** Sanitize file and function names in `barriers._format_site`; emit a truncation line when redundant barrier pairs exceed `MAX_PAIRS`; check `--setup-file` sizes against `MAX_FILE_SIZE` and `MAX_TOTAL_WRITTEN` via `stat().st_size` before reading; reject equal `old` and `new` in `replay` with `EQUAL_OLD_NEW_MSG`; slice `determinism._sleep` into short real sleeps so `--timeout` interrupts sleeping savers cleanly; map audit event `mmap.__new__` to `MODULE_REFUSALS["mmap.mmap"]` in `tripwire.py`; and allow `"br"` and `"tr"` alongside `"r"`, `"rb"`, `"rt"` as read-only modes outside the virtual root.
- **Context:** Hardening review identified seven small gaps across reporting, CLI validation, timeouts, the audit-hook tripwire, and read-only mode matching.
- **Alternatives rejected:**
  - Checking `isinstance(mode, str) and "r" in mode` for outside-root reads: rejected because it would accept invalid mode strings rather than Python's exact read-only modes.
  - Relying on the watchdog hard-exit grace period for `time.sleep()`: rejected because slicing the sleep lets Python raise `TimeLimitError` cleanly without claiming the code caught the timeout.
- **Consequences:** Each gap fails loudly or formats safely with zero change to `demo`, `corpus`, or the persistence model.

## D-90: Always emit tears for torn replay worlds and preserve best shrink result at cap

- **Decision:** Write `--out` before writing stdout in `cli._write_report_output` so `--json` emits only the error object when `--out` fails; emit `"tears"` in `report.make_replay_token` whenever any choice in the world is torn (while keeping the `MAX_REPLAY_CANDIDATES` fallback for large untorn worlds and backward compatibility for old tokens); return the smallest confirmed failing world when `shrink_world` hits `max_checks` and scan shorter untorn prefixes in `_shrink_strict` even when a boundary tear cannot be dropped; reject `old == new` in `blackoutpy.replay()` with `EQUAL_OLD_NEW_MSG`; and answer `os.path.exists`, `isfile`, `isdir`, and `getsize` (plus `lexists`/`islink`) from `FakeFds` for virtual descriptors.
- **Context:** Unwritable `--out` with `--json` emitted both the report and the error object; torn worlds below `MAX_REPLAY_CANDIDATES` could replay with a different tear point; shrinking threw away confirmed progress on hitting the check cap; `blackoutpy.replay()` accepted `old == new`; and `os.path.*` helpers passed virtual descriptors to the host OS.
- **Alternatives rejected:**
  - Keeping `tears` omitted below `MAX_REPLAY_CANDIDATES`: rejected because `replay` could choose a different torn write than `check` printed (as demonstrated with two unforced multi-sector writes).
  - Discarding partial shrink progress on hitting `max_checks`: rejected because returning the smallest confirmed failing world is strictly more useful and still carries `hit_cap=True`.
- **Consequences:** Torn replay tokens always reproduce their exact tear choices (including `S6`), old tokens without `tears` continue to replay, and `--out` errors stay single-object JSON.

## D-91: Align emit-test wording, regular-file setup checks, and API size caps

- **Decision:** Describe `--emit-test` output as a "standalone unittest file that uses blackoutpy" instead of "self-contained"; remove the unused `shutil` import and dead `shutil.rmtree` entry from `sweep.py`; restore/remove the `sys.modules` entry if an emitted `_load_file_module` fails during `exec_module`; refuse equal resolved `--materialize` and `--emit-test` paths before running the check; include the `emit-test: nothing to write` line in `--out` as well as stdout (still suppressed in `--json` mode); include `total_pairs` and `pairs_truncated` on `barrier_report`'s early return; delegate `NaN` in `determinism._sleep` to `real_sleep` so it matches CPython's `ValueError`; and require regular files (`stat.S_ISREG`) for `--setup-file` while enforcing `MAX_FILE_SIZE` and `MAX_TOTAL_WRITTEN` in `saver.normalize_setup_files`.
- **Context:** Cleanup review found minor mismatches across CLI validation, API parity, emitted module cleanup, barrier return shape, NaN sleep handling, and wording.
- **Alternatives rejected:**
  - Hard-coding CPython's `NaN` error string in `determinism._sleep`: rejected because delegating to `real_sleep(secs)` stays exact across Python versions and hosts.
  - Checking `--setup-file` only in the CLI: rejected because direct Python API callers of `check_saver()` and `replay()` must obey the same `Vfs` caps.
- **Consequences:** CLI and Python API enforce consistent validation, emitted loaders clean up failed imports, and `barrier_report` always returns the same key set.

## D-92: Reject excessively nested CLI JSON before calling json.loads()

- **Decision:** Add `blackoutpy/json_input.py` with `MAX_JSON_NESTING = 128`, an iterative scanner `check_json_nesting()`, and `parse_json_text()`. Route `--old`, `--new`, `--old-file`, and `--new-file` through `parse_json_text()` in `blackoutpy/cli.py`, preserving `ValueError` and `RecursionError` handling around `json.loads()` and keeping the existing invalid-JSON `UsageError` prefixes.
- **Context:** On Python 3.14, CPython's JSON parser can accept deeply nested JSON (such as 100,000 nested arrays) on some runners without raising `RecursionError`, letting the object reach `save()` (`json.dumps`) or `_sanity_load()` (equality comparison), where stack overflow occurs in different places across Ubuntu and macOS.
- **Alternatives rejected:**
  - Catching `RecursionError` only around `json.loads()`: rejected because a parser that accepts deep input lets the overflow happen downstream in user code or comparison.
  - Catching every `RecursionError` in `cli.main()` and relabelling it as invalid JSON: rejected because it would misattribute genuine recursion errors from checked save/load code.
  - Increasing Python's recursion limit: rejected because stack limits depend on the host OS and C stack size and cannot guarantee portability.
  - Enforcing a small character-count cap on CLI JSON: rejected because shallow valid JSON payloads may legitimately be large.
- **Consequences:** Deeply nested CLI JSON is rejected deterministically with exit code 2 across all Python versions and operating systems before `json.loads()` or user code executes.

## D-93: Exit code 3 for inconclusive sampled runs and CLI/replay/emit hardening

- **Decision:** Introduce `verdicts.exit_code_for_verdicts()` returning `1` when any property has a failing verdict, `3` when no property failed and any property was sampled/non-exhaustive, and `0` only on an exhaustive pass. Use it in `explore_properties()` and `_run_each_fsync_report()`, and propagate `result.exit_code` from `_collect_failure_blocks()` for the `fsync-fail=each` report path. Harden `decode_replay_token()` with `MAX_REPLAY_TOKEN_LENGTH = MAX_FILE_SIZE // 16` before Base64 decoding, explicit UTF-8 error handling, and `parse_json_text()`. Move `--old-file`/`--new-file` reads into `json_input.read_json_file()` using `stat.S_ISREG` before opening (avoiding FIFO blocking), `fstat` re-check, and a `MAX_FILE_SIZE + 1` bounded read. Restrict `--seed` to unsigned 64-bit integers (`0` to `2^64 - 1`) without big-int conversion. Use exclusive creation (`open("x", ...)`) in `emit.write_emitted_test()` with unlink on partial-write `OSError`. Send `--emit-test --json` notices to `stderr`, handle `BrokenPipeError` and non-pipe `OSError` cleanly on stdout and JSON error output, disable `allow_abbrev` on the root parser and all subparsers, and document the trusted-code boundary in `README.md`.
- **Context:** Final review identified that sampled searches with no counterexample exited `0` (conflicting with the rule against false `SAFE`), replay tokens and `--old-file`/`--new-file` bypassed bounds, `--seed` accepted unbounded integers, `emit-test` had a `lexists`-to-write TOCTOU window, JSON output could drop `--emit-test` notices or leak `OSError`/`BrokenPipeError`, and argparse silently accepted abbreviated flags.
- **Alternatives rejected:**
  - Returning `0` for sampled searches without a failure: rejected because exit code `0` must mean an exhaustive pass.
  - Using a third-party schema validator or `sysexits` codes: rejected to preserve stdlib-only dependencies and the established `0`/`1`/`2` exit-code contract.
  - Opening `--old-file`/`--new-file` before checking `S_ISREG`: rejected because opening a POSIX FIFO can block indefinitely.
  - Leaving `lexists()` + `write_text()` in `emit.py`: rejected because a concurrent file creation overwrites the target.
- **Consequences:** Exhaustive passes exit `0`, failures exit `1`, usage/tool errors exit `2`, and inconclusive sampled runs exit `3` consistently across CLI, API, and `--json`. Valid replay tokens and full documented CLI flags remain compatible.
