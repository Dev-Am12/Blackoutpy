# Decisions

This file records real judgment calls made while building Blackoutpy, along with the alternatives that were rejected and why. Entries state reasoning, not measured numbers. Changes to the meaning of a rule in `docs/MODEL.md` belong here.

## Template

```markdown
## D-NN: Short title

- **Decision:** what was chosen.
- **Context:** why a choice was needed now.
- **Alternatives rejected:** each alternative considered and why it was not chosen.
- **Consequences:** what follows from the choice, including trade-offs and obligations.
```

## D-01: Standard library only

- **Decision:** Blackoutpy and its tooling depend on the Python standard library alone, enforced by `tools/check_stdlib_only.py` in CI.
- **Context:** The tool needs deterministic file, AST, JSON, hashing, and testing primitives across Windows, macOS, and Linux without fragile installation steps.
- **Alternatives rejected:**
  - Third-party test or CLI frameworks (such as `pytest` or `click`): rejected because they add external dependencies, lockfile churn, and extra failure modes when judges or contributors run the tool on a fresh Python installation.
  - Optional third-party dependencies for extras: rejected because keeping one strict rule enforced by automation is simpler to verify than maintaining a split dependency policy.
- **Consequences:** Every feature, tool, and test must use `sys.stdlib_module_names` modules (plus `blackoutpy` itself). The trade-off is writing small focused helpers instead of pulling in external packages.

## D-02: Require Python 3.11 or newer with a version guard that exits 2

- **Decision:** Support Python 3.11 and newer, and place a version guard at the top of `blackoutpy/__init__.py` written in Python 3.8-parseable syntax that writes a clear message to `sys.stderr` and exits with code 2 on older interpreters.
- **Context:** Python 3.11 is the oldest release chosen for support; the code does not rely on any 3.11-only feature (`sys.stdlib_module_names` was added in Python 3.10), and the CI matrix covers Python 3.11 through 3.14. Running on an older Python would otherwise fail unpredictably instead of printing a clear usage error.
- **Alternatives rejected:**
  - Supporting Python 3.8 to 3.10: rejected because it widens the compatibility surface beyond the CI matrix.
  - Letting imports fail naturally with `SyntaxError` or `AttributeError`: rejected because exit code 2 with a clear message naming the running version and minimum requirement avoids confusing tracebacks.
  - Guarding with a runtime check written in newer syntax: rejected because an older interpreter would fail while parsing the guard itself before printing the message.
- **Consequences:** `blackoutpy/__init__.py` must stay parseable by Python 3.8, which `tests/test_version_guard.py` checks with `ast.parse(..., feature_version=(3, 8))`. Older interpreters exit with code 2 and a one-line message on stderr.

## D-03: Write the specification before code; treat the throwaway cross-check as non-independent

- **Decision:** Author `docs/MODEL.md` before writing production code, and treat the one-time throwaway script used to cross-check `tests/golden_verdicts.json` as non-independent because it was written with the same author's reading of the rules and is not committed to the repository.
- **Context:** A crash-consistency enumerator risks circular validation if the specification is derived from the implementation or if expected results are only checked by code sharing the same assumptions.
- **Alternatives rejected:**
  - Writing the specification after implementing the enumerator: rejected because implementation shortcuts would silently become the spec, hiding bugs.
  - Treating the throwaway script as an independent oracle: rejected because a script sharing the author's interpretation cannot reliably catch misreadings of the rules, and keeping it out of the repository makes it unrepeatable.
  - Committing the throwaway script as the reference implementation: rejected because the independent check needs to be `tools/ref_enumerator.py`, implemented from `docs/MODEL.md` alone without reading production enumerator code.
- **Consequences:** `docs/MODEL.md` is authoritative when code and spec disagree. Any true independence check waits for `tools/ref_enumerator.py` built directly from the specification.

## D-04: Combine torn verdicts using M8.6 (S6 reads DEPENDS ON FILESYSTEM with torn on)

- **Decision:** When the torn option is enabled, combine `strict_torn` and `relaxed_torn` with the same M8.2 rule (`verdict_torn` in `tests/golden_verdicts.json`, rule M8.6 in `docs/MODEL.md`). Under this rule, S6 reads `SAFE` with torn off and `DEPENDS ON FILESYSTEM` with torn on.
- **Context:** A torn append is visible in S6 only when its size change persists without the full data write. The strict model forbids size-before-data while the relaxed model allows it, so `strict_torn` is `SAFE` and `relaxed_torn` is `UNSAFE`.
- **Alternatives rejected:**
  - Reporting torn failure as a separate third verdict state outside M8.2: rejected because it adds another verdict vocabulary when the difference between strict-with-torn and relaxed-with-torn is already captured by `DEPENDS ON FILESYSTEM`.
  - Making `strict` allow size-before-data: rejected because it breaks the prefix-in-program-order definition of strict (M5.1) and blurs the distinction between the two models.
- **Consequences:** Every golden saver carries `strict`, `relaxed`, `strict_torn`, `relaxed_torn`, `verdict`, and `verdict_torn` for both atomicity and durability, and `tests/test_golden_file.py` and `tests/test_golden_verdicts.py` validate all six fields.

## D-05: Reject malformed logs strictly in the tool while allowing a lenient reference (M3.17)

- **Decision:** `blackoutpy/model.py` strictly rejects malformed operation logs with `OpLogError` (naming the call index for call-level errors), including unknown keys at top level, in `setup`, in calls, and in binary objects, missing `setup` or `calls`, forbidden root paths (M3.18), missing parent directories (M3.19), non-boolean `fail`, and empty `ack` tokens. The reference enumerator is allowed to remain lenient on malformed inputs because the diff harness feeds it only well-formed logs (M3.17).
- **Context:** Strict validation ensures user and judge mistakes fail clearly without silent defaults or tracebacks, while keeping the reference enumerator independent and focused on persistence semantics rather than duplicating input-schema enforcement.
- **Alternatives rejected:**
  - Allowing unknown keys or defaulting missing `setup`/`calls` in the production loader: rejected because typos in operation logs would silently change the checked scenario.
  - Modifying the reference enumerator to mirror every production validation rule: rejected because it couples the independent oracle to production input-checking details outside the model's world semantics.
- **Consequences:** Every rejected log shape in `tests/test_model_scenarios.py` has an allowed twin, while valid edge cases (`rename` with `src == dst` per M3.5, `write` and `truncate` on unlinked inodes per M3.20) continue to be accepted.

## D-06: Compare world counts against the exhaustive threshold after pruning (M7.3)

- **Decision:** Compare the **post-pruning** world count against the exhaustive limit in M7.3, while also reporting the unpruned world count on `CrashPointResult`.
- **Context:** Requirement P (M7.9) guarantees that pruning preserves the exact set of observed images. When a program writes many times to an unobserved temporary file before publishing it, enumerating the pruned space visits every distinct observed image exhaustively even when the unpruned count exceeds the limit.
- **Alternatives rejected:**
  - Comparing the unpruned world count against the limit: rejected because it would needlessly downgrade provably complete searches to sampled searches when unobserved writes inflate the raw count.
  - Reporting only the pruned count and discarding the unpruned count: rejected because reporting both keeps the effect of pruning transparent and auditable.
- **Consequences:** `CrashPointResult` exposes both `world_count` (effective, post-pruning) and `unpruned_world_count`. A run is still labelled `SAFE` only when every crash point is exhaustive over the sound pruned space.

## D-07: Apply micro-operations in emission order and canonicalise World.choices

- **Decision:** Sort `world.choices` by `op_id` inside `apply_world` (defending every caller) and canonicalise `World.choices` in ascending `op_id` order wherever `blackoutpy/enumerate.py` constructs a `World`.
- **Context:** The reference diff harness caught a real bug in `relaxed` mode: the enumerator placed forced units before free units in `World.choices`, and `apply_world` iterated the tuple in that order rather than emission order (docs/MODEL.md section 3.5). When a later forced rename and an earlier free rename touched the same path, the unlink ran before the link and left a stale entry behind.
- **Alternatives rejected:**
  - Sorting only inside `blackoutpy/enumerate.py`: rejected because a caller constructing `World` directly (or future delta debugging) could still pass out-of-order choices to `apply_world`.
  - Sorting only inside `apply_world`: rejected because keeping `World.choices` unsorted makes failing-world reports and equality checks order-dependent instead of canonical.
- **Consequences:** Emission-order semantics hold for every caller regardless of input tuple order, and `World.choices` produced by the enumerator is always canonical. A regression scenario and direct unsorted-`World` test guard against recurrence.

## D-08: Two-profile differential generator and emission-order control

- **Decision:** Split `tools/diff_reference.py` into two generator profiles chosen per log from the seed (`mixed` and `namespace`), keep `--seed` configurable, write `evidence/ref_diff_full.json` only for the default-seed `--full` run, and keep a known-bad control test in `tests/test_diff_quick.py` that restores pre-1.5 tuple-order application against the namespace-heavy profile.
- **Context:** The emission-order bug fixed in D-07 appeared only rarely under the original mixed generator because chained cross-directory renames with intervening directory barriers were uncommon.
- **Alternatives rejected:**
  - Simply raising the random log count on the original mixed generator: rejected because it increases runtime while still under-sampling the exact namespace-interaction shapes that expose ordering bugs.
  - Replacing the mixed generator completely with a namespace-only generator: rejected because the mixed profile exercises writes, truncates, sector-boundary tears, and `fsync` failures more heavily.
- **Consequences:** Differential runs exercise both data-heavy and namespace-heavy crash patterns under deterministic seeds, and the control test proves the quick harness can still detect a regression to tuple-order application.

## D-09: Allow first-party imports in tools/check_stdlib_only.py

- **Decision:** Treat a top-level import as first-party (allowed) in `tools/check_stdlib_only.py` when it names a `.py` file or directory present directly inside any scanned root (`blackoutpy/`, `tools/`, `tests/`) or the repository root. Unknown and third-party names remain violations.
- **Context:** Several tests and tools used `importlib.util.spec_from_file_location` solely to avoid being flagged when importing sibling test helpers or modules under `tools/`.
- **Alternatives rejected:**
  - Keeping the `importlib.util.spec_from_file_location` loader workaround: rejected because it obscures ordinary Python imports and adds unnecessary boilerplate in files reviewers read.
  - Hard-coding a static allowlist of module names inside `tools/check_stdlib_only.py`: rejected because every new helper or tool file would require updating the checker manually.
- **Consequences:** Tests and tools use ordinary imports (`import gallery_checkers`, `from tools import diff_reference`), while `tools/check_stdlib_only.py` continues to reject third-party and nonexistent module names.

## D-10: Keep Vfs volatile-only with an integrated operation-log recorder

- **Decision:** `blackoutpy/vfs.py` holds only the volatile filesystem state (what the running program sees) and records successful operations internally into a `docs/MODEL.md` section 3.1 operation log returned as a fresh copy by `oplog()`. Crash and durability semantics live strictly in the enumerator layer.
- **Context:** Phase 2 translates real Python file operations into operation logs without coupling runtime interception to crash enumeration or leaking mutable internal tables to callers or future read traps.
- **Alternatives rejected:**
  - Maintaining a durable view inside `Vfs`: rejected because durability depends on the crash point, persistence model, and torn option, and duplicating those rules inside `Vfs` would create a second source of truth that could drift from `blackoutpy/model.py` and `blackoutpy/worlds.py`.
  - Recording the operation log outside `Vfs` in a separate wrapper: rejected because every mutating call would have to be tracked in two places, risking desynchronisation when calls fail partway through validation or mutate state.
- **Consequences:** `Vfs` stays small and deterministic, read access goes strictly through `lookup`, `listdir`, `read`, and `size` (ready for a future read trap), and `oplog()` always feeds directly into `model.load_oplog`.

## D-11: Vfs recording rules for empty writes, truncate, failed calls, and fail=True barriers

- **Decision:** Only calls that succeed are recorded in `Vfs.oplog()`; calls that raise record nothing. Empty writes return `0` without recording (M3.6). `truncate` is always recorded even when the size does not change (M3.7). `fsync` and `fdatasync` with `fail=True` only record `"fail": true` and never raise inside `Vfs`.
- **Context:** The recorded operation log must match `docs/MODEL.md` sections 3 and 6 faithfully while keeping fault injection (`EIO` raising) cleanly separated in the future interception layer.
- **Alternatives rejected:**
  - Recording empty writes as no-op entries: rejected because M3.6 specifies that empty writes emit nothing.
  - Skipping no-op `truncate` calls when the size matches the current volatile size: rejected because M3.7 emits `S(inode, size)` unconditionally, and a durable base or earlier relaxed world can differ from the volatile size.
  - Recording calls before validating preconditions, or raising `EIO` inside `Vfs.fsync(fail=True)`: rejected because failed calls did not happen in the volatile state, and raising inside `Vfs` would tangle storage recording with interception control flow.
- **Consequences:** Replaying golden operation logs reproduces canonical JSON exactly, failed calls leave `oplog()["calls"]` unchanged, and `fail=True` handling stays isolated for step 4.1.

## D-12: Use a fixed VIRTUAL_BUFFER_SIZE = 8192

- **Decision:** Set `VIRTUAL_BUFFER_SIZE = 8192` in `blackoutpy/rawio.py` for default buffering (`buffering < 0` and text `buffering == 1`), independent of the host and Python version.
- **Context:** Buffering chunk sizes determine how `BufferedWriter` splits writes into raw `write` calls, which in turn determines the micro-operations and crash states explored.
- **Alternatives rejected:**
  - Following `io.DEFAULT_BUFFER_SIZE` or the host filesystem block size: rejected because chunking — and therefore verdicts — would vary across machines and Python versions.
- **Consequences:** Buffer chunking is deterministic across Windows, macOS, Linux, and Python 3.11 to 3.14.

## D-13: Allocate simulated descriptors lowest-free starting at 2**30

- **Decision:** `FakeFds` allocates simulated integer descriptors lowest-free starting at `2**30`, reusing the lowest closed descriptor.
- **Context:** Simulated descriptors must never collide with real OS descriptors held by Python, tests, or stdin/stdout/stderr, while remaining deterministic and easy to recognise.
- **Alternatives rejected:**
  - Starting at small integers (such as `3` or `100`): rejected because they can collide with real descriptors in the process.
  - Monotonically increasing ids without reuse: rejected because reusing lowest-free matches POSIX descriptor allocation semantics.
- **Consequences:** Real descriptors are cleanly distinguished by `fd < 2**30` (`is_fake(fd)` returns `False`).

## D-14: Preserve locale default text encoding via io.text_encoding

- **Decision:** When `encoding=None` in text mode, `open_virtual` resolves the encoding via `io.text_encoding(encoding)` through `io.TextIOWrapper`, matching real `open()`.
- **Context:** Real Python programs rely on `open()`'s locale default encoding behaviour (and `PYTHONUTF8` / `-X utf8` when enabled).
- **Alternatives rejected:**
  - Forcing UTF-8 unconditionally: rejected because it diverges from CPython's `open()` contract on locales where the default differs (such as Windows without UTF-8 mode).
- **Consequences:** Text encoding behaviour matches real `open()` on the host; tests that require cross-platform byte equality pass explicit `encoding="utf-8"`.

## D-15: Refuse durability-altering and unknown open flags; ignore harmless ones

- **Decision:** `FakeFds.open_path` refuses `O_SYNC`, `O_DSYNC`, `O_RSYNC`, `O_DIRECT`, `O_NONBLOCK`, `O_TMPFILE`, and any unknown flag bit with `VfsUnsupportedError` naming the flag. Harmless flags (`O_CLOEXEC`, `O_BINARY`, `O_NOINHERIT`, `O_NOCTTY`, `O_NOFOLLOW`, `O_LARGEFILE`) are accepted and ignored via `getattr(os, name, 0)`.
- **Context:** Durability-altering flags change what barriers exist in ways the persistence model does not represent; silently ignoring them would risk false `SAFE` verdicts.
- **Alternatives rejected:**
  - Silently ignoring unknown or sync flags: rejected because it violates the default-deny invariant and could misreport crash safety.
  - Failing on platform-specific harmless flags like `O_BINARY` or `O_CLOEXEC`: rejected because CPython's `io.FileIO` passes them automatically on Windows and POSIX.
- **Consequences:** Supported opens match CPython's exact flag bitmasks per platform, and unmodelled flags fail loudly with their name.

## D-16: Use a nonexistent virtual root checked before patching

- **Decision:** Use `/__blackoutpy__/root` on POSIX and `Z:\__blackoutpy__\root` on Windows as `VIRTUAL_ROOT`, and verify with the real `os.path.exists` before patching that it does not exist on disk (raising `BlackoutpyError` if it does).
- **Context:** If a workload bypasses interception with a pre-captured reference to the real `open`, writes must fail loudly rather than silently creating files on the host filesystem.
- **Alternatives rejected:**
  - Using a temporary directory on the real disk: rejected because a bypassed write would succeed silently and mutate the host filesystem.
  - Skipping the startup existence check: rejected because a pre-existing directory at the virtual root path would defeat the fail-loud safeguard.
- **Consequences:** Bypassed calls fail immediately with `OSError` wrapped in `WorkloadError`, and the real disk remains untouched.

## D-17: Case-sensitive POSIX-style model paths with Windows-aware root prefix matching

- **Decision:** Keep model paths case-sensitive and slash-separated on every platform. Only the virtual root prefix is compared case-insensitively on Windows; the remainder keeps its original case, both `\` and `/` separate on Windows, and `.` / `..` are normalised before the prefix check so escaping paths fall outside the root.
- **Context:** Crash verdicts and recorded operation logs must match across Windows, macOS, and Linux, while still accepting normal Windows paths constructed with mixed separators or differently-cased drive letters.
- **Alternatives rejected:**
  - Lowercasing entire mapped paths on Windows: rejected because it breaks cross-platform log equality and diverges from POSIX case sensitivity.
  - Naive string prefix checks without `normpath`: rejected because `..` escapes or sibling prefixes (such as `root2`) would be misclassified as inside the root.
- **Consequences:** `map_path` is a pure function accepting `path_mod`, allowing Windows path rules to be unit-tested on POSIX CI runners.

## D-18: Record only successful calls and refuse unmodelled calls loudly

- **Decision:** Only successfully completed calls are recorded in `Vfs`, and unmodelled or disallowed calls (the `REFUSED` table, bytes paths, `dir_fd`, writes outside the root, openers returning real descriptors) fail loudly with `UnsupportedCallError` naming the call and suggesting an alternative.
- **Context:** Silently approximating an unsupported call risks hiding real crash-consistency bugs and violates the default-deny invariant.
- **Alternatives rejected:**
  - Passing unsupported calls through to the real OS: rejected because it would mutate the host disk or break the model.
  - Silently ignoring unsupported calls as no-ops: rejected because it can produce false `SAFE` verdicts.
- **Consequences:** Errors name the offending call and nearest supported alternative; step 3.2 will expand the refusal table into the full default-deny set.

## D-19: Allow directory descriptors on every platform, including Windows

- **Decision:** Permit `os.open(dirpath, os.O_RDONLY)` and `os.fsync(fd)` / `os.fdatasync(fd)` on simulated directory descriptors on every platform, including Windows where real `os.open` cannot open a directory.
- **Context:** The model (docs/MODEL.md section 9) is POSIX-style on every platform, and standard crash-safe saver code (like S5) uses the POSIX directory-`fsync` idiom.
- **Alternatives rejected:**
  - Raising `PermissionError` or `UnsupportedCallError` on Windows for directory `os.open`: rejected because it would prevent checking POSIX-style savers like S5 on Windows machines and Windows CI.
- **Consequences:** S5 records `fsyncdir` identically on Windows, macOS, and Linux. `blackoutpy/patch.py`'s module docstring discloses that directory descriptors are modelled on Windows even though the real OS does not support them.

## D-20: Refused open flags match by full bit containment and name every alias

- **Decision:** A refused flag (O_SYNC, O_DSYNC, O_RSYNC, O_DIRECT, O_NONBLOCK, O_TMPFILE) is reported only when all of its bits are set in the caller's flags, and the error names every refused flag whose bits are all present. A plain `O_DIRECTORY` open is therefore accepted on Linux, where `O_TMPFILE` contains the `O_DIRECTORY` bit, and `O_DSYNC` is named correctly where `O_SYNC` contains the `O_DSYNC` bit and `O_RSYNC` has the same value as `O_SYNC`.
- **Context:** The first version tested `flags & bit` for each name in turn. It passed on Windows and macOS and failed on every Linux cell of CI, because several Linux flag constants overlap.
- **Alternatives rejected:**
  - Testing the flags in a different fixed order: rejected because aliases still make the first match arbitrary.
  - Special-casing Linux with `sys.platform`: rejected because the same overlap can appear on other systems and the containment rule needs no platform knowledge.
- **Consequences:** Messages can list more than one name for one flag value (for example `O_SYNC, O_DSYNC, O_RSYNC`), which is accurate. Tests use the flag names the host defines and never assume that two names differ.

## D-21: Buffer chunking follows the interpreter's own C classes, and tests measure it live

- **Decision:** The simulated buffer size stays the constant 8192 bytes (D-12), but the exact point at which CPython's `BufferedWriter` sends data to the raw layer is the interpreter's own rule. CPython 3.13 changed it for a single write of exactly the buffer size (3.11 and 3.12 keep it buffered; 3.13 and 3.14 write it through at once). Tests therefore compare against a reference `BufferedWriter` measured on the running interpreter, with the buffer size as a literal 8192, and never hard-code a chunk list for a boundary case.
- **Context:** The first version of the C3 test hard-coded the 3.12 behaviour and failed on 3.13 and 3.14 in CI. The decision to fix the buffer size removes the dependence on the host block size, not on the interpreter version.
- **Alternatives rejected:**
  - Re-implementing the buffering rule in pure Python so that all versions agree: rejected because the project relies on CPython's real C classes (never `_pyio`) to decide when bytes reach the disk.
  - Hard-coding per-version expectations: rejected because it would only restate the interpreter's behaviour and break on the next release.
- **Consequences:** A save function that writes exactly 8192 bytes in one call can be chunked differently on Python 3.11 and 3.12 than on 3.13 and later, so a verdict is a statement about the code on the interpreter that ran it (reports print the Python version). The README names this limit.

## D-22: Default to both strict and relaxed with torn writes off

- **Decision:** `explore()` and `check_saver()` default to `model="both"` and `torn=False`, using `enumerate.DEFAULT_SEED` and printing the seed in every report.
- **Context:** Ordinary savers should be evaluated across both POSIX models without unexpectedly blowing up the state space on the default call.
- **Alternatives rejected:**
  - Defaulting `torn=True`: rejected because it multiplies candidate worlds and makes sampled `NO FAILURE FOUND` results more likely on ordinary code.
- **Consequences:** Callers opt into torn writes explicitly with `torn=True`, and reports state both the active model set and `torn writes: on | off`.

## D-23: Use full-tree observation without pruning in the front door

- **Decision:** `explore_properties()` builds an observation set containing every file path and directory listing (including root `""`) referenced anywhere in the operation log and runs with `prune=False`.
- **Context:** The observation contract and read trap (step 3.8) do not exist yet, so pruning against a user-supplied check would be unsound if the check reads an undeclared file.
- **Alternatives rejected:**
  - Heuristic pruning based only on target paths: rejected because a check reading any other file could silently miss a failure, causing a false `SAFE`.
- **Consequences:** Every world check sees the complete virtual tree rebuilt from the observed image; step 3.8 will introduce opt-in pruning with the read trap.

## D-24: Run checks on a rebuilt Vfs under interception

- **Decision:** A check callable (`check(root, acked)` or the loader inside `check_saver`) runs against a fresh `Vfs` rebuilt from the observed image under the same `VIRTUAL_ROOT`. `None` or `True` passes; `False`, non-empty strings, and ordinary exceptions fail with a message; `BlackoutpyError` propagates as exit 2.
- **Context:** User loaders and checks use ordinary `open()` calls against the root path they were given, and tool errors (such as unsupported calls inside a check) must not be disguised as crash-consistency failures.
- **Alternatives rejected:**
  - Passing raw byte dicts to user checks: rejected because real loaders expect a filesystem path.
  - Catching `BlackoutpyError` as a violation: rejected because it would turn tool errors into fake failing worlds.
- **Consequences:** Checks reuse the same interception layer as savers, and tool errors exit with code 2 cleanly.

## D-25: Derive check_saver's starting durable state by running save(path, old)

- **Decision:** `check_saver()` runs `save(path, old)` once on an empty `data` directory at `<root>/data/state.json`, verifies `load(path) == old`, snapshots the resulting volatile state via public `Vfs` methods as the setup of the main run, runs `save(path, new)` followed by `ack("new")`, and verifies `load(path) == new` before exploration.
- **Context:** This ensures the starting durable file matches the exact byte format produced by the user's own saver and catches argument-order or round-trip bugs before exploring worlds.
- **Alternatives rejected:**
  - Writing `json.dumps(old)` directly as setup: rejected because user savers may use custom encodings, headers, or layouts.
- **Consequences:** Both sanity checks raise `UsageError` (exit 2) with guidance on `order=` and round-tripping when saver and loader disagree.

## D-26: Classify S1's earliest cut after truncate under Cause C

- **Decision:** In `blackoutpy/report.py`, Cause C matches when a size change `S` on an inode persisted and any write `W` on the same inode is not persisted (either lost before the cut or not yet emitted before the cut, as in S1 at `k = 1`). The `lost:` line continues to report strictly operations emitted before the cut.
- **Context:** S1 fails first at crash point `k = 1` immediately after `truncate data/state.json to 0 bytes`, before `write` is emitted. Under the strict before-cut interpretation alone, S1 would fall through to generic Cause D instead of Cause C.
- **Alternatives rejected:**
  - Reporting Cause D for S1 at `k = 1`: rejected because it hides the concrete in-place-overwrite diagnosis requested for S1.
  - Listing future un-emitted calls in `lost:`: rejected because a call after the power cut was never lost.
- **Consequences:** `lost:` remains exact (`nothing before the cut was lost` for S1 at `k = 1`) while `cause:` accurately identifies the in-place overwrite (Cause C).

## D-27: CLI subcommands, exit codes, and clean error reporting

- **Decision:** Provide `python -m blackoutpy` with three subcommands (`check`, `demo`, `corpus`), exit codes `0` (clean), `1` (failing world found under any selected model, including `DEPENDS ON FILESYSTEM`, or corpus mismatch), and `2` (usage or tool error). Catch `BlackoutpyError` as `blackoutpy: error: ...` and unexpected exceptions as `blackoutpy: internal error: <Type>: <text>` without tracebacks unless `BLACKOUTPY_DEBUG=1`.
- **Context:** Judges run one command from a clean clone; raw tracebacks for typos or bad JSON hurt usability, while hiding unexpected internal bugs during development hurts debugging.
- **Alternatives rejected:**
  - Printing tracebacks on user mistakes: rejected because it violates AGENTS.md invariant 10.
  - Exiting `0` on `DEPENDS ON FILESYSTEM`: rejected because a filesystem-dependent saver can lose data integrity under POSIX.
- **Consequences:** All user and tool errors exit `2` cleanly with one-line messages, and developers can set `BLACKOUTPY_DEBUG=1` to inspect internal tracebacks.

## D-28: Load user files via private module names and resolve gallery/golden relative to the package

- **Decision:** Load `FILE.py:function` targets with `importlib.util.spec_from_file_location` under a private module name (`_blackoutpy_user_<hash>`) while temporarily placing the file's directory first on `sys.path`. Locate `examples/gallery.py` and `tests/golden_verdicts.json` relative to `blackoutpy/cli.py`, not the current working directory.
- **Context:** User files may share names with stdlib or repository modules, and `demo`/`corpus` should work regardless of which directory the user runs `python -m blackoutpy` from.
- **Alternatives rejected:**
  - Requiring callers to pass `PYTHONPATH` or run only from the repository root: rejected because judges may invoke `demo` or `check` from any directory.
  - Importing user files under their bare stem name: rejected because a user file named `json.py` or `os.py` could shadow standard-library modules.
- **Consequences:** User target loading works cleanly with sibling imports, `demo`/`corpus` are cwd-independent, and `sys.path` is always restored in `finally`.

## D-29: Reconfigure stdout/stderr to UTF-8 with errors="replace" at CLI start

- **Decision:** Reconfigure `sys.stdout` and `sys.stderr` to UTF-8 with `errors="replace"` inside `cli.main()` (not at import time).
- **Context:** Windows consoles often default to cp1252, and an unencodable character in a user's exception message or JSON value could otherwise crash the CLI after checking finishes.
- **Alternatives rejected:**
  - Setting `PYTHONIOENCODING` externally or failing on cp1252 consoles: rejected because judges run the command in their default shell environment.
  - Reconfiguring streams at module import time: rejected because importing `blackoutpy.cli` should have no side effects.
- **Consequences:** `python -m blackoutpy demo` exits cleanly under `PYTHONIOENCODING=cp1252`, and all built-in report text remains ASCII.

## D-30: Differential conformance compares per-step outcomes and final trees with platform-aware exclusions

- **Decision:** `tools/conformance.py` and `tools/conformance_programs.py` run seeded random programs over a fixed namespace (`a`, `b`, `c`, `d/x`, `d/y`, `e/z`, initial dir `d`) against both a temporary directory and `session.activate`, comparing normalized per-step outcomes `("ok", summary)` or `("error", type, errno)` and the full sorted tree `(path, kind, bytes)` after closing all handles. On Windows, steps whose real behavior differs by design (`rename` over existing, `rename`/`replace`/`unlink` of open handles, `fsyncdir`, opening a directory as a file) are excluded and counted; on POSIX all steps run. Diverging programs are shrunk greedily while preserving platform validity (and keeping unexpected divergences from collapsing into known ones).
- **Context:** The simulated file layer must match real OS semantics for every supported call, and CI tests Linux, macOS, and Windows.
- **Alternatives rejected:**
  - Comparing only the final directory tree: rejected because intermediate return values and error types (`UnsupportedOperation` vs `OSError`) would be missed.
  - Running the Windows-excluded subset on POSIX too: rejected because directory fsync and open-handle unlink/replace are core POSIX crash-safety behaviors that must be checked on Linux and macOS.
  - Shrinking without checking platform validity: rejected because removing a `close` step on Windows would synthesize an excluded open-handle `replace`/`unlink` divergence.
- **Consequences:** POSIX CI cells exercise the full step set, Windows still exercises file I/O, namespace ops on closed files, and error semantics, and every reported divergence shrinks to a minimal valid reproducer.

## D-31: Record three Windows CRT quirks as platform-scoped KNOWN_DIVERGENCES

- **Decision:** Keep the simulator POSIX-style and record three verified Windows CRT behaviors in `KNOWN_DIVERGENCES` (scoped strictly to `os.name == "nt"` and matching `errno.EBADF` plus the exact descriptor flags): `win_os_read_zero_on_wronly`, `win_os_write_empty_on_rdonly`, and `win_os_fsync_on_rdonly`. Verify in `tests/test_conformance_quick.py` that each still reproduces on Windows and does not occur on POSIX.
- **Context:** On Windows, MSVC's `_read(fd, buf, 0)` and `_write(fd, buf, 0)` return `0` without checking access mode, and `_commit(fd)` fails with `EBADF` on `O_RDONLY` descriptors, whereas docs/MODEL.md section 9 specifies a POSIX-style model on every platform.
- **Alternatives rejected:**
  - Emulating Windows CRT quirks in `FakeFds`: rejected because the simulator models POSIX semantics identically across platforms (invariant 9 and MODEL.md section 9).
  - Excluding `os.read(n=0)`, `os.write(b"")`, and `os.fsync` from the generator: rejected because hiding divergences weakens the harness and removes POSIX coverage.
- **Consequences:** Windows conformance exits `0` while printing every known hit, and any new or POSIX divergence still exits `1`.

## D-32: Raise io.UnsupportedOperation on unbuffered VirtualRaw access-mode mismatches

- **Decision:** In `blackoutpy/rawio.py`, check `self._readable` in `VirtualRaw.readinto` and `self._writable` in `VirtualRaw.write` and `VirtualRaw.truncate`, raising `io.UnsupportedOperation` with CPython's `io.FileIO` messages (`"File not open for reading"` / `"File not open for writing"`).
- **Context:** Differential conformance caught unbuffered (`buffering=0`) streams raising `OSError(EBADF)` instead of `io.UnsupportedOperation` when read/write/truncate conflicted with the open mode.
- **Alternatives rejected:**
  - Listing the mismatch in `KNOWN_DIVERGENCES`: rejected because it was a genuine simulator bug affecting every platform, not a host quirk.
  - Checking mode in `FakeFds`: rejected because `os.read`/`os.write` legitimately raise `OSError(EBADF)` on bad access modes; only the `io.FileIO`-level wrapper raises `UnsupportedOperation`.
- **Consequences:** `VirtualRaw` now matches `io.FileIO` on unbuffered mode errors across all platforms, while `FakeFds` keeps POSIX `EBADF` for raw descriptor calls.

## D-33: Executable documentation commands in README.md and JUDGES.md

- **Decision:** Keep the first public `README.md` and `JUDGES.md` grounded solely in features that exist today, mark runnable commands with a leading `$ ` and trailing `# exit <code>` only inside fenced `text` blocks (providing both POSIX and PowerShell quoting in `JUDGES.md`), and verify them automatically in `tests/test_docs_commands.py` (skipping the recursive `python -m unittest` invocation while asserting its presence).
- **Context:** Every claim in the documentation needs a verifiable command, and judges run on Linux, macOS, and Windows PowerShell.
- **Alternatives rejected:**
  - Leaving documentation unchecked by tests: rejected because CLI syntax or demo output could drift silently.
  - Using POSIX-only single-quoted JSON in `JUDGES.md`: rejected because Windows PowerShell 5.1 strips unescaped inner double quotes when calling native executables.
  - Running `python -m unittest` inside `tests/test_docs_commands.py`: rejected because it would recurse indefinitely; CI runs the test suite directly.
- **Consequences:** Both docs stay aligned with the real CLI output, stay within 120 characters per prose line, and avoid referencing private planning files.

## D-34: Directory descriptors follow POSIX for write and are refused for lseek

- **Decision:** `os.write` on a read-only directory descriptor raises `EBADF` (the access-mode check comes first), exactly as POSIX systems do. `os.lseek` on a directory descriptor is refused with a named `VfsUnsupportedError`, and the conformance generator never produces it.
- **Context:** The 300-program conformance run (D-30) was green on Windows, where directory descriptors cannot be opened, and failed on every Linux and macOS cell. The simulator answered `EISDIR` for both calls. The real systems answer `EBADF` for a write; for `lseek` they return a position or `EINVAL` depending on the call and the filesystem.
- **Alternatives rejected:**
  - Mimicking one filesystem's `lseek` answer on a directory: rejected because the real answer differs between filesystems and between whence values, so any choice would be an unchecked approximation.
  - Recording the directory `lseek` as a known divergence: rejected because it is a simulator choice, not a platform quirk, and a refusal tells the user the truth.
- **Consequences:** A save function that seeks a directory descriptor gets a clear refusal. The unit test for directory descriptors now states the POSIX errors and points at the conformance comparison as the authority. One mutant control needed more programs (400) because the generator's random stream shifted.

## D-35: Model read-only observation calls and os.makedirs directly against volatile Vfs state

- **Decision:** Add `blackoutpy/readcalls.py` to intercept `os.stat`, `os.lstat`, `os.fstat` (fake fds only), `os.listdir`, `os.access`, `os.makedirs`, and `os.path.{exists,lexists,isfile,isdir,islink,getsize}` (supporting three-part dotted names in `patch.py`). Read-only calls answer from volatile Vfs state and emit no log entries; `os.makedirs` emits parent-first `mkdir` calls via `Vfs.mkdir`; `stat` returns zeroed int and nanosecond timestamp fields (`st_size = 0` for directories, `st_ino = inode` for files and `0` for directories). Refuse `os.scandir`, `os.path.{getmtime,getatime,getctime}`, `os.utime`, `os.chmod`, `os.chown`, and `os.readlink` by name with alternatives.
- **Context:** Unpatched `os.path.exists`, `os.stat`, `os.listdir`, `os.access`, and `os.makedirs` queried the nonexistent real disk, silently changing saver control flow (for example skipping `.bak` rename branches) or blaming user code with `FileNotFoundError`.
- **Alternatives rejected:**
  - Patching only `os.stat` and not `os.path.*`: rejected because on Windows and newer interpreters several `os.path` helpers call C functions directly without going through Python's `os.stat`.
  - Patching `pathlib.Path` methods directly: rejected because `Path.exists`, `is_file`, `is_dir`, `stat`, and `mkdir(parents=True, exist_ok=True)` automatically delegate to the patched `os`/`os.path` layer.
  - Recording observation calls in the operation log: rejected because observations do not mutate durability state and are not part of the model vocabulary.
- **Consequences:** Common `.bak` and `os.makedirs(..., exist_ok=True)` savers now execute their true branches without touching the real disk, while unmodelled metadata/scandir calls fail loudly.

## D-36: Read FakeFds._get for os.fstat and keep conformance stat_size/makedirs constrained

- **Decision:** In `blackoutpy/readcalls.py`, implement `os.fstat` on fake descriptors using `FakeFds._get(fd)` plus public `vfs.size(entry.inode)` so `blackoutpy/fds.py` stays untouched in this step. In `tools/conformance_programs.py`, keep `stat_size` targeting file names (not directories, whose POSIX `st_size` is filesystem metadata rather than `0`) and keep `makedirs` targeting directory names (`e`, `e/sub`, `d`, `d/sub`) so Windows does not attempt to open a newly created directory as a file.
- **Context:** `FakeFds.size_of(fd)` raises `EISDIR` on directory descriptors and does not return the inode id needed for `st_ino`, and POSIX directory `st_size` varies by filesystem.
- **Alternatives rejected:**
  - Editing `blackoutpy/fds.py` to add a public stat accessor: rejected because `fds.py` is outside the allowed files for this step.
  - Allowing `makedirs` on file-slot names in conformance: rejected because it turns `"a"` into a directory that later Windows file steps cannot exclude via `DIR_NAMES`.
- **Consequences:** `os.fstat` accurately reports `st_ino` and directory mode without modifying `fds.py`, and POSIX conformance avoids false directory-size mismatches.

## D-37: Zero-byte writes never move a descriptor's position

- **Decision:** In `blackoutpy/fds.py`, `FakeFds.write` updates `entry.position = offset + written` only when `written > 0`, both in append mode and in normal mode.
- **Context:** Real operating systems return `0` from an empty `O_APPEND` write without moving the file descriptor offset to EOF, whereas `FakeFds.write` unconditionally moved `entry.position` to `offset + 0` (EOF).
- **Alternatives rejected:**
  - Special-casing `O_APPEND` only: rejected because zero-byte writes never advance a descriptor position in either mode, and guarding on `written > 0` matches both POSIX and Windows with one condition.
  - Recording the mismatch in `KNOWN_DIVERGENCES`: rejected because it is a real simulator bug on every platform, not a host quirk.
- **Consequences:** Empty writes leave descriptor position unchanged everywhere, matching live OS behavior tested in `tests/test_fds.py` and `tests/test_conformance_quick.py`.

## D-38: Disclose unintercepted direct constructors in JUDGES.md and README.md

- **Decision:** Replace the overly broad claim in `JUDGES.md` ("never writes to the real disk during exploration") with an accurate two-sentence summary naming `io.FileIO` as an example not yet intercepted until the planned audit-hook tripwire lands. Add a matching bullet in `README.md` "Not handled" and split the run-on `tempfile`/`shutil`/observation bullet into separate bullets for observation calls, `pathlib`, `tempfile`, and `shutil`. Lock in current behavior with a documented limitation test in `tests/test_session.py`.
- **Context:** The G1 review caught that a direct `io.FileIO` call inside a checked save bypasses `builtins.open`/`io.open` interception and writes to the real disk.
- **Alternatives rejected:**
  - Keeping the broad claim until the tripwire step: rejected because every claim in the public docs must be true of the code today.
  - Adding the audit-hook tripwire inside this cleanup step: rejected because this step is scoped to cleanup and documentation truth.
- **Consequences:** Public documentation accurately reflects today's interception boundary, and `tests/test_session.py` explicitly marks the test to invert when the tripwire lands.

## D-39: Record deliberate tool errors per session so swallowed refusals fail loudly

- **Decision:** Route deliberate `BlackoutpyError` / `UnsupportedCallError` / `VfsUnsupportedError` raise sites in `patch.py`, `readcalls.py`, `rawio.py`, and `fds.py` through `errors.raise_tool_error` (and record `VfsUnsupportedError` re-raised from `vfs.rename` inside `patch.py` so `vfs.py` stays untouched). `session.activate()` resets a session-scoped list on entry and restores the previous one on exit. `session._execute_once`, `explore._wrap_checker`, and `saver._sanity_load` raise the first recorded error after execution if the list is non-empty — unchanged if it propagated directly, or with the swallowed-error suffix if caught or replaced. `activate()` itself does not raise on exit so callers like `tests/test_patch.py` can still test refusals followed by twins inside one `activate()` block.
- **Context:** A workload or `load()` that caught `Exception`, `BaseException`, or used a bare `except:` around a refused call (such as `os.link` or `os.sync`) silently carried on, producing a verdict for a different program.
- **Alternatives rejected:**
  - Raising inside `activate()`'s `finally` block: rejected because direct `activate()` users and refusal-plus-twin tests legitimately catch an `UnsupportedCallError` and continue within the same block.
  - Recording ordinary simulated `OSError`s (`FileNotFoundError`, `FileExistsError`, `IsADirectoryError`): rejected because real programs routinely catch and handle those.
- **Consequences:** Swallowed refusals in workloads, sanity loads, and exploration checks exit `2` with the exact explanation suffix, while unswallowed refusals and consecutive sessions remain clean.

## D-40: Model os.truncate, os.ftruncate, and POSIX os.pread/os.pwrite

- **Decision:** Remove `os.truncate` and `os.ftruncate` from `REFUSED`. Add `FakeFds.truncate(fd, length)` (raising `EINVAL` for negative lengths, `EISDIR` for directories, and `EACCES` on Windows / `EINVAL` on POSIX for read-only descriptors; leaving `FakeFds.ftruncate` raising `EBADF` for `VirtualRaw` and existing descriptor tests), `FakeFds.pread(fd, n, offset)`, and `FakeFds.pwrite(fd, data, offset)` (leaving descriptor position unchanged and writing at `offset` even on `O_APPEND`, matching Linux `pwrite(2)`). Wire `os.truncate` (path or descriptor; missing file raises `ENOENT`, directory raises `EISDIR`, negative length raises `EINVAL`, outside root refused), `os.ftruncate`, and conditional `os.pread`/`os.pwrite` (where `hasattr(os, name)`) in `patch.py`. Extend `tools/conformance_programs.py` and `tools/conformance.py` with `os_ftruncate`, `os_truncate`, `os_pread`, and `os_pwrite` (skipping `os_pread`/`os_pwrite` on Windows and reporting counts).
- **Context:** Measured live on Windows: `os.ftruncate(ro_fd, 1)` raises `PermissionError(EACCES)`, `os.ftruncate(ro_fd, cur_size)` returns `None` (MSVC `_chsize_s` short-circuits when `length == current_size`), `os.ftruncate(rw_fd, -1)` raises `OSError(EINVAL)`, `os.truncate(dir, 0)` raises `PermissionError(EACCES)`, `os.truncate(file, -1)` is a silent no-op on Windows Python 3.12, and `os.pread`/`os.pwrite` are absent on Windows.
- **Alternatives rejected:**
  - Probing a temp file inside `FakeFds.truncate` to discover read-only errno: rejected because exploration must never write to the real disk (invariant 6).
  - Emulating Windows's silent no-op for `os.truncate(file, -1)` or same-size `ftruncate` on read-only descriptors: rejected because negative sizes are invalid and POSIX checks writability regardless of size (`win_os_ftruncate_same_size_on_rdonly` is recorded as a platform-scoped `KNOWN_DIVERGENCES` entry on Windows).
  - Changing `FakeFds.ftruncate` to `EACCES` on Windows: rejected because `VirtualRaw` and `tests/test_fds.py` expect `EBADF` on `FakeFds.ftruncate`.
- **Consequences:** `os.truncate` and `os.ftruncate` now record `truncate` calls identically to `f.truncate()`, `os.fdopen` is tested with twins, and conformance covers the new calls on POSIX (while `os_pread`/`os_pwrite` on Linux/macOS CI must verify `pwrite` on `O_APPEND` and `ftruncate(ro_fd)` errno on macOS).

## D-41: Refuse os.pwrite on append descriptors and order ftruncate errors by access mode

Context: the Linux conformance run of step 3.1a showed two divergences that the Windows host could not see. First, `os.ftruncate` on a read-only directory descriptor answers EINVAL on Linux while the simulator answered EISDIR. Second, `os.pwrite` on a descriptor opened with `O_APPEND` appends at the end of the file on Linux and ignores the offset, while other systems honour the offset; D-40 stated the opposite for Linux.

Decision: `FakeFds.truncate` checks the access mode before the directory check, so a read-only descriptor of any kind fails like any read-only descriptor on the host platform. `FakeFds.pwrite` on an append descriptor is refused by name through `raise_tool_error`; the conformance generator never emits `os_pwrite` on an append descriptor. This supersedes the `pwrite` part of D-40.

Rejected alternatives: matching Linux only (the verdict would depend on the judge's operating system); matching the offset-honouring behaviour only (wrong on Linux, the most common judge platform).

## D-42: Deterministic tempfile redirection, lazy <root>/tmp, and pathlib touch/resolve behavior

- **Decision:** Add `blackoutpy/tempdir.py` activated and restored by `session.activate()`. Inside a session, set `tempfile.tempdir` to `<root>/tmp` and replace `tempfile._name_sequence` with a seeded `_DeterministicNameSequence` (same names across determinism runs and subprocesses). Create durable empty `tmp` lazily in `vfs._setup_dirs` and `vfs._entries` (emitting no `mkdir` call) only when a caller actually touches the default temp dir (`gettempdir`, or `dir=None` in `mkstemp`/`mkdtemp`/`NamedTemporaryFile`), keeping Tripwire A and golden logs byte-identical. Create `NamedTemporaryFile` with `delete=False` and wrap `delete=True` so close/exit unlinks through the patched `os.unlink` (avoiding Windows `O_TEMPORARY` and POSIX `_TemporaryFileCloser`'s captured real `os.unlink`). Refuse `tempfile.TemporaryFile`, `tempfile.TemporaryDirectory.cleanup` (detaching its finalizer so no post-session cleanup runs), and `shutil.rmtree` loudly with alternatives. Leave `pathlib` unpatched: `resolve(strict=False)` normalizes virtual paths cleanly, `touch(exist_ok=False)` creates an empty file, and `touch(exist_ok=True)` (default) is refused loudly via `os.utime`.
- **Context:** Real Python savers commonly use `tempfile.mkstemp`, `NamedTemporaryFile(delete=False)`, and `Path` helpers; unpatched `tempfile` probed real candidate directories, used random names (triggering `NondeterminismError`), and bypassed patched `os.unlink` on close.
- **Alternatives rejected:**
  - Always adding `"tmp"` to every session's `setup.dirs`: rejected because it would change Tripwire A and golden logs for workloads that never touch the default temp dir.
  - Letting CPython's `NamedTemporaryFile(delete=True)` run unmodified: rejected because on Windows it passes unmodelled `O_TEMPORARY` and on POSIX `_TemporaryFileCloser.cleanup` captures the real `os.unlink` at import time.
  - Patching `pathlib.Path.touch(exist_ok=True)` to skip `os.utime`: rejected because timestamps are unmodelled and refusing loudly via `os.utime` avoids silently approximating it.
- **Consequences:** `mkstemp`, `mkdtemp`, `NamedTemporaryFile`, and `pathlib` savers match their `os`/`open` twins across S3/S4/S5, and `tempfile` state restores identically on exit (including on exceptions).

## D-43: Model os.scandir as a sorted volatile snapshot and keep os.fwalk refused

- **Decision:** Move `os.scandir` from `REFUSED` to `READ_MODELED_NAMES` in `blackoutpy/readcalls.py`. Return a `_VirtualScandirIterator` (iterator and context manager with idempotent `close()`; iterating after close yields nothing) over a call-time snapshot of `_VirtualDirEntry` objects sorted by `name`. Each entry exposes `name`, `path`, `__fspath__`, `is_dir`, `is_file`, `is_symlink` (always `False`), `stat` (zeroed timestamps matching `os.stat`), and `inode()` (simulator inode id for files, `0` for directories). Refuse descriptor arguments to `os.scandir`, pass paths outside the virtual root to the real call, and add `os.fwalk` to `REFUSED` (where present, POSIX only).
- **Context:** `pathlib.Path.iterdir()` uses `os.listdir` before Python 3.13 and `os.scandir` from 3.13, causing the same program to pass on 3.12 and fail on 3.13/3.14; `os.walk`, `Path.glob`, and `Path.rglob` also rely on `os.scandir` everywhere.
- **Alternatives rejected:**
  - Keeping `os.scandir` refused: rejected because it breaks Python-version consistency for `Path.iterdir()` and blocks recovery code that scans directories.
  - Emulating live directory mutation during iteration: rejected because real `scandir` iteration order and visibility of concurrent changes are filesystem-dependent, whereas a sorted call-time snapshot is deterministic across runs.
  - Modelling `os.fwalk`: rejected because it uses directory descriptors (`dir_fd`) internally and is unmodelled.
- **Consequences:** `os.scandir`, `os.walk`, `Path.iterdir`, `Path.glob`, and `Path.rglob` behave identically across Python 3.11 to 3.14, while `os.fwalk` remains refused loudly on POSIX. Windows NTFS's stale cached `DirEntry.stat().st_size` on open files (until `os.stat` or `close` refreshes it) is recorded as platform-scoped known divergence `win_scandir_cached_stat_size` in `tools/conformance.py`.

## D-44: Default-deny classification table and fixed ACCEPTED, NOT MODELLED list

- **Decision:** Add `blackoutpy/classification.py` classifying every public callable of `os` (plus `posix`/`nt` canonicalized to `os`), `io`, `fcntl`, and `builtins.open` into exactly one class (`MODELLED`, `PURE`, `PASSTHROUGH_READONLY`, `ACCEPTED`, or `REFUSED`), using exact entries that override pairwise-disjoint regex family rules. `os.path` is intentionally excluded from the table because its file-touching helpers delegate to `os.stat`, `os.lstat`, and `os.readlink` (with `os.path.get{m,a,c}time` still refused by `patch.py`). At `patch.install()` time, any unclassified public callable in `os`, `posix`/`nt`, `io`, or `fcntl` is replaced by a refusing stub carrying `__blackoutpy_refused__ = True`, and `io.FileIO` and `io.open_code` are classified `REFUSED`. Move `os.chmod`, `os.fchmod`, `os.utime`, `fcntl.flock`, and `fcntl.lockf` to `ACCEPTED`: they run as no-ops on paths/descriptors under the root (missing paths still raise `FileNotFoundError`, outside paths are refused), are counted on `RecordedRun.accepted`, and appear on an `accepted:` line right after `settings:` in reports when non-empty.
- **Context:** An explicit deny-list allows newly added or forgotten platform callables (such as `os.dup2`, `os.pipe`, `os.fallocate`, or Python 3.14 additions) to reach the real OS, violating invariant 4. Meanwhile `os.chmod(tmp, 0o600)` and `Path.touch()` are common save idioms that cannot affect crash durability under the model.
- **Alternatives rejected:**
  - Keeping an explicit deny-list: rejected because unknown callables fail open and can execute real OS calls.
  - Continuing to refuse `os.chmod` and `os.utime`: rejected because they are in the specification's fixed accepted-but-not-modelled list (`docs/MODEL.md` section 10) and cannot alter content, size, names, or barriers.
  - Printing `accepted: none` when the counter is empty: rejected to keep demo output, README snippet, and existing reports unchanged.
- **Consequences:** Default-deny enforces invariant 4 across `os`, `posix`/`nt`, `io`, and `fcntl`, `Path.touch()` works cleanly, and `io.FileIO` is refused by name inside sessions (pre-captured references still await the audit-hook tripwire).

## D-45: Scoped one-level alias sweep, lazy audit-hook tripwire, bytecode guard, and Vfs caps

- **Decision:** Add `blackoutpy/sweep.py` to build a unified `id(orig) -> (orig, repl)` registry from both `patch` and `tempdir` installed state and rebind one-level references inside functions under test (`__defaults__`, `__kwdefaults__`, `__closure__`), their defining module globals, and classes defined in those modules (skipping `blackoutpy`, `importlib`, `unittest`, and stdlib patched modules), restoring everything on exit. Add `blackoutpy/tripwire.py` with a single lazily installed `sys.addaudithook` guarded by `_ACTIVE` and an `exempt()` context manager; on write-capable `open` or mutating `os.*` audit events (ignoring integer fds), record and raise `UnsupportedCallError` via `raise_tool_error`. Set `sys.dont_write_bytecode = True` during sessions so lazy imports never write `.pyc` files. Add F-9 caps in `blackoutpy/vfs.py`: `MAX_FILE_SIZE` (64 MiB), `MAX_TOTAL_WRITTEN` (16 MiB), and `MAX_RECORDED_CALLS` (100,000), checked before buffer allocation.
- **Context:** `from os import fsync, replace` and `from tempfile import NamedTemporaryFile` bypass module-attribute patching; pre-captured `io.FileIO` bypasses classification; huge offsets/payloads could exhaust memory during exploration.
- **Alternatives rejected:**
  - Deep recursive container sweeping (dicts/lists): rejected because mutating arbitrary user data structures risks corrupting state and still cannot guarantee catching arbitrary wrappers; the tripwire catches deeper escapes loudly instead.
  - Installing the audit hook at module import time: rejected so simply importing `blackoutpy` adds zero global hook overhead.
  - Checking caps after buffer extension: rejected because `bytearray.extend` would already have raised `MemoryError` or exhausted host RAM.
- **Consequences:** One-level aliases work seamlessly and restore identically; escaped real writes fail with exit code 2 even when swallowed; lazy imports succeed cleanly; huge writes/offsets raise named `UnsupportedCallError`s without allocating memory. Documented residual: CPython emits no audit event for `os.write`, `os.pwrite`, `os.ftruncate`, `os.fsync`, or `os.sync` on a real descriptor opened before a session.

## D-46: Rebind os.scandir captured in glob and pathlib classes, and classify the names found by CI

Context: on Python 3.13 `glob._StringGlobber` (used by `Path.glob` and `Path.rglob`) holds `os.scandir` in a class attribute bound when the module is imported, so the session patch never reached it. The real `os.scandir` ran on the virtual path, failed, and `glob` ignores that error: the answer was an empty list, a silent wrong result. Python 3.14 calls `os.scandir` at call time and is not affected. CI also found names the classification table missed: `os.lchmod`, `os.readinto`, `os.reload_environ`, `io.GenericAlias`, `io.Reader`, `io.Writer` (macOS, Python 3.13 on Windows, Python 3.14 everywhere).

Decision: `sweep.install_stdlib` rebinds, for the duration of a session, class attributes of the classes defined in `glob`, `pathlib` and `pathlib._local` that hold an original replaced function, with the registry the alias sweep already builds; it runs on every session, with or without functions under test. `os.lchmod` and `os.readinto` are REFUSED with an alternative, `os.reload_environ`, `io.GenericAlias`, `io.Reader` and `io.Writer` are PURE.

Rejected alternatives: patching `glob._StringGlobber.scandir` by name (breaks when the class is renamed); a version check for 3.13 (the dependence is on how the stdlib captures the function, not on the version); leaving `Path.glob` refused (judges use it).

## D-47: Honest ENOSYS/ENOTSUP fallbacks for shutil, CopyFile2 bypass, and MODULE_REFUSALS

- **Decision:** Remove `os.sendfile` and `os.copy_file_range` from `REFUSED` (reversing D-44 for these two calls) and add them with `os.listxattr` (overriding the `xattr$` family rule) in `_OS_ERRNO_STUBS`, mapped to `CLASS_MODELLED` so `posix.*` mirrors automatically. In `blackoutpy/patch.py`, `os.sendfile` and `os.copy_file_range` raise ordinary `OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))` and `os.listxattr` raises `OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP), path)` without calling `raise_tool_error`. On Windows where `_winapi.CopyFile2` exists, wrap `shutil.copy2` during the session to call `shutil.copyfile` and `shutil.copystat`. Add `MODULE_REFUSALS` in `blackoutpy/classification.py` (`shutil.copytree`, `shutil.rmtree`, `subprocess.Popen`, `mmap.mmap`, `sqlite3.connect`, `threading.Thread.start` bypassing threads with `_blackoutpy_internal = True`, and `asyncio.run`), installed and restored by identity in `patch.py` only when the top-level module is already in `sys.modules` at session start. Because `blackoutpy/tempdir.py` is outside this step's allowed files, `session.py` keeps `patch.py`'s `MODULE_REFUSALS["shutil.rmtree"]` stub active after `tempdir.install`.
- **Context:** Keeping `os.sendfile` and `os.copy_file_range` refused made `shutil.copy` succeed on Windows and fail on POSIX, making verdicts depend on the judge's platform; on Windows, `shutil.copy2` bypassed `open()` via `_winapi.CopyFile2` and failed with `FileNotFoundError`.
- **Alternatives rejected:**
  - Leaving `os.sendfile` and `os.copy_file_range` refused: rejected because platform-dependent verdicts for ordinary `shutil.copy` savers break portability.
  - Fabricating `ERROR_ACCESS_DENIED` in `_winapi.CopyFile2`: rejected because it misleads any direct caller; wrapping `shutil.copy2` triggers the same fallback without fabricating an errno.
  - Eagerly importing refused modules at session start: rejected to avoid import overhead and mutating unused stdlib modules; the lazy-import residual is documented in `README.md`.
  - Refusing `threading.Thread.start` unconditionally: rejected so internal Blackoutpy threads marked `_blackoutpy_internal = True` continue to work.
- **Consequences:** `shutil.copy`, `shutil.copy2`, `shutil.copyfile`, and same-directory `shutil.move` give identical verdicts to their manual twins; named module calls fail loudly with exit code 2 even when swallowed. Note that `shutil.move`'s import-time default `copy_function=copy2` is not rewritten for cross-device fallbacks, and removing the now-shadowed `shutil.rmtree` refusal from `blackoutpy/tempdir.py` remains a small follow-up.

## D-48: One-line CLI parse errors, PowerShell JSON file inputs, sys.modules registration, and hostile docstring shape

- **Decision:** Subclass `argparse.ArgumentParser` as `_BlackoutpyParser` in `blackoutpy/cli.py` so every parse error emits a single-line `blackoutpy: error:` message with exit code `2`; when `unrecognized arguments:` has a leftover token containing `\` or ending with `}`, append the PowerShell split-JSON hint recommending single quotes or `--old-file` and `--new-file`. Add mutually exclusive required groups for `--old`/`--old-file` and `--new`/`--new-file` (UTF-8 JSON files). Add `_split_spec` so Windows drive-letter paths without a `:function` suffix are reported as invalid `SAVE`/`LOAD` specs instead of importing drive letter `C`. Register file-loaded user modules in `sys.modules[mod_name]` during `_cmd_check` (cleaning up newly added `_blackoutpy_user_*` entries in `finally:`) so `blackoutpy.sweep` can rebind aliases (`from os import fsync, replace`) when invoked through the CLI. Keep `hostile/` module docstrings strictly to `expect: exit=<0|1|2>`, optional `message:`, and optional `args:`, holding platform-only skip rules in `tests/test_hostile.py`.
- **Context:** PowerShell 5.1 splits unescaped double-quoted JSON into stray arguments that made `argparse` dump multiline usage text; Windows drive letters fooled `rsplit(":", 1)`; and file-loaded CLI modules missing from `sys.modules` bypassed `blackoutpy.sweep`.
- **Alternatives rejected:**
  - Leaving `argparse`'s default `error()` handler: rejected because it prints multiline usage text instead of `blackoutpy: error:` and omits the PowerShell hint.
  - Leaving `_load_module_from_file` out of `sys.modules`: rejected because `from os import fsync, replace` then bypassed interception under the CLI with `EBADF`.
  - Adding an extra `platform:` header line to `hostile/` docstrings: rejected to keep the three-line docstring format exact.
- **Consequences:** All CLI misuse cases exit `2` with one-line messages and no tracebacks; judges on any shell can pass `--old-file`/`--new-file`; and `from os import ...` works through `python -m blackoutpy check`.

## D-49: Watchdog wall-clock limits via PyThreadState_SetAsyncExc and generated hostile table

- **Decision:** Add `blackoutpy/limits.py` with `TimeLimitError` (subclass of `BlackoutpyError`, exit code `2`) and `time_limit(seconds)` using a single daemon watchdog thread marked `_blackoutpy_internal = True` that calls `ctypes.pythonapi.PyThreadState_SetAsyncExc` with the `TimeLimitError` class (storing the formatted message per thread id in `_PENDING_MESSAGES` and recording the `TimeLimitError` instance via `record_tool_error` so swallowed timeouts still exit `2` with `SWALLOWED_SUFFIX`). Default limits are `30` seconds per workload run (`run_recorded`) and `120` seconds per property's checks (`explore_properties` and `_sanity_load`); `--timeout SECONDS` on `check` and `timeout=` on `check_saver`/`explore` set the workload limit and give checks four times that. In `time_limit`'s `except TimeLimitError:` handler, replace the freshly instantiated async exception with `state.fired_exc` unless `SWALLOWED_SUFFIX` is already present (so uncaught timeouts stay clean while swallowed timeouts keep the suffix). Add `tools/gen_readme_tables.py` (`--write` / `--check`) to generate the `hostile/` table in `README.md` between `<!-- BEGIN hostile-table -->` and `<!-- END hostile-table -->`, and update `evidence/README.md` to name `evidence/ref_diff_full.json` and `tools/diff_reference.py --full`.
- **Context:** Pure-Python infinite loops in `save()` or `load()` could hang runs indefinitely, `README.md` lacked a drift-proof edge-case table, and `evidence/README.md` falsely claimed no evidence existed.
- **Alternatives rejected:**
  - Passing a `TimeLimitError` instance to `PyThreadState_SetAsyncExc`: rejected because CPython rejects instances with `SystemError` (it requires a `BaseException` subclass).
  - Running user code in a separate subprocess per check: rejected because startup overhead would blow the quick-tier budget and complicate session interception.
  - Using `signal.SIGALRM`: rejected because it is unavailable on Windows.
  - Hand-maintaining the hostile table in `README.md`: rejected because it drifts silently from `hostile/`.
- **Consequences:** Pure-Python loops in `save()` and `load()` (including swallowed ones) terminate with exit code `2` and a message naming `--timeout`; single blocking C calls cannot be interrupted until they return to Python bytecode. `README.md`'s hostile table stays synchronized via `tests/test_readme_tables.py`, and `evidence/README.md` matches the repository contents.

## D-50: Built-in check factories and explore() accepting a dict of named checks

- **Decision:** Add `blackoutpy/checks.py` exporting `old_or_new`, `valid_json`, `is_prefix_of`, `records_acked`, and `no_zero_filled_tail`, each returning a `check(root, acked)` callable following D32 semantics, and re-export them from `blackoutpy/__init__.py` below the version guard. Extend `explore()` so `check` may be either a single callable (property name `"CHECK"`, unchanged) or a `dict` mapping property names to `check(root, acked)` callables, returning one verdict per name in `ExploreResult` just like `explore_properties()`.
- **Context:** Real-code verification of log savers (`S6`, `S7`, `S8`) and ordinary user invariants benefits from checking both atomicity and durability in one `explore()` call using reusable factories, without duplicating the recording step.
- **Alternatives rejected:**
  - Requiring callers to drop down to `run_recorded()` + `explore_properties()` for multiple properties: rejected because `explore()` is the public front door and a dict argument keeps it concise while staying backwards-compatible.
  - Adding a separate `explore_many()` function: rejected as redundant surface area.
  - Having `is_prefix_of` implicitly check durability: rejected because atomicity (prefix validity) and durability (acknowledged records present) are distinct properties in `docs/MODEL.md` section 8.
- **Consequences:** Single-check calls to `explore()` behave identically, multi-property checks run in one pass with one `ExploreResult`, and `tests/test_golden_savers.py` verifies `S2`, `S6`, `S7`, and `S8` directly against `tests/golden_verdicts.json` through the public API.

## D-51: Keep demo at S1–S5, extend corpus to S1–S8 with torn columns, and add multi-sector torn hint

- **Decision:** Keep `python -m blackoutpy demo` unchanged at `S1` to `S5` (preserving the README output snippet). Add `S6`, `S7`, and `S8` (with their setups, framing helpers, readers, and built-in checks) to `examples/gallery.py` in a separate `LOG_GALLERY` dict while leaving `GALLERY` (`S1` to `S5`) untouched. Extend `python -m blackoutpy corpus` to evaluate all eight savers (`S1` to `S8`) under `strict` and `relaxed` with torn both off and on, printing `match` or `MISMATCH <columns>` per saver and ending with `corpus: 8 of 8 match the golden verdicts`. Keep torn writes off by default for `check`, and emit a single `note:` line after `settings:` (or `accepted:` when present) in `build_saver_report` whenever torn is off and the largest single write spans two or more 512-byte sectors (computed from its offset and length).
- **Context:** Judges should see torn writes verified in `corpus` without altering the concise `demo` table or penalizing small JSON settings savers that cannot tear at 512-byte granularity.
- **Alternatives rejected:**
  - Expanding `demo` to `S1` to `S8`: rejected because it changes the README `Run it` snippet and mixes JSON replace savers with binary append-log savers in the opening table.
  - Turning `--torn` on by default: rejected because it multiplies worlds on larger payloads and makes sampled non-proof verdicts more likely on ordinary savers.
  - Mixing `S6` to `S8` into `GALLERY`: rejected because `GALLERY` holds `(title, save(path, value))` tuples while log savers take `(root)` with custom setups and checks.
- **Consequences:** `demo` stays byte-identical, `corpus` verifies all twelve golden verdict columns across `S1` to `S8` (and kills the torn-off mutant on `S6`), and multi-sector reports with torn off clearly tell users to rerun with `--torn`.

## D-52: Deterministic ddmin shrinker, tear-point shortening, cap behavior, and torn cause template

- **Decision:** Add `blackoutpy/shrink.py` with `is_legal_world`, `ShrinkResult`, `DEFAULT_SHRINK_CAP` (`2000`), and `shrink_world`. Forced units always remain persisted; strict worlds shrink by dropping any boundary tear (or choosing a shorter legal tear point) and binary-searching the shortest failing legal prefix; relaxed worlds run deterministic Zeller ddmin over chosen unforced units and then try shorter legal tear points for any surviving torn unit. If `max_checks` is hit, return the unshrunk input world with `hit_cap=True` and emit `shrink: stopped at <cap> checks` in `build_saver_report`. In `explore_properties`, shrink the failing world on `VerdictRecord`, recompute its observed image and violation message, and keep verdict text, earliest failing crash point, and exit code unchanged. In `report._select_cause`, check for a torn write before `CAUSE_A` and `CAUSE_C` so torn failures print the dedicated torn-write explanation and fix while keeping existing `S1`–`S5` sentences byte-identical.
- **Context:** The enumerator returns the first failing world it encounters at the earliest failing crash point, which can include unrelated persisted operations; `S6` with torn writes previously fell through to `CAUSE_C` instead of explaining the torn sector write.
- **Alternatives rejected:**
  - Silently returning a partially shrunk world when hitting the check cap: rejected because returning the unshrunk world with an explicit `shrink: stopped at <cap> checks` line keeps cap hits loud and honest.
  - Exhaustive brute-force minimization in production: rejected because relaxed crash points can contain many free units where exponential search is impractical, whereas ddmin guarantees 1-minimality deterministically within the cap.
  - Shrinking only the persisted set without shortening tear points: rejected because a shorter legal tear point gives a smaller failing example at minimal extra cost.
- **Consequences:** Failing worlds are deterministically 1-minimal and legal for the failing model, `S6` with torn writes reports the torn-write cause sentence, and `demo` output remains byte-identical.

## D-53: Answer ENOTSUP from posix._fcopyfile so macOS shutil.copyfile falls back to read and write

- **Decision:** While a session is active, `posix._fcopyfile` (present on macOS only) raises `OSError(ENOTSUP)`. CPython's `shutil._fastcopy_fcopyfile` treats EINVAL and ENOTSUP as "give up on the fast path" and copies with ordinary buffered reads and writes, which the simulator models.
- **Context:** CI on macOS 3.11 and 3.14 failed `shutil.copy`, `copy2` and `copyfile` with `EBADF`: the real `_fcopyfile` was called on a virtual descriptor. Same family as D-47 (`os.sendfile`, `os.copy_file_range`).
- **Alternatives rejected:** refusing `shutil.copyfile` by name on macOS (the verdict would depend on the judge's system); wrapping `shutil.copyfile` itself (hides which fast path failed).
- **Consequences:** `shutil.copy`, `copy2`, `copyfile` and same-directory `move` behave the same on Linux, macOS and Windows. The test simulates the macOS function on other POSIX systems and uses the real one on macOS.

## D-54: Stub chflags and lchflags with ENOTSUP, make Windows root mapping independent of isabs, audit shutil's source

- **Decision:** `os.chflags` and `os.lchflags` (macOS and BSD) raise `OSError(ENOTSUP)` with the path while a session is active, like `os.listxattr` (same family as D-47). CPython's `shutil.copystat` calls `chflags` whenever the stat result has `st_flags` and ignores ENOTSUP, so `copy2` and `copystat` finish. The modelled stat result carries `st_flags = 0` where the platform has that field. `map_path` on Windows no longer calls `ntpath.isabs`: a path is absolute when the part after the drive starts with a separator, which is what 3.12 and earlier answered. A test reads `shutil`'s source with `ast` and requires every `os` name it uses to be classified, so a name reachable only on another operating system is decided when it first appears.
- **Context:** macOS CI failed `shutil.copy2` with `os.chflags` refused after the `_fcopyfile` fix (D-53); the fix had been checked only against the first failing call. Windows 3.13 and 3.14 CI failed two step 3.5 tests because Python 3.13 changed `ntpath.isabs("/x")` to False, so the tests' hardcoded root `/__blackoutpy__/root` never matched any path. The tests now use `VIRTUAL_ROOT`.
- **Alternatives rejected:** accepting `chflags` as a silent no-op (the program would believe the flags were set); refusing it by name (the verdict would depend on the judge's system); only changing the tests for Windows (the same drive-less root would still break on 3.13 and later).
- **Consequences:** `shutil.copy`, `copy2`, `copystat`, `copyfile` and `move` behave the same on Linux, macOS and Windows. Tests simulate macOS (`_fcopyfile`, `chflags`, `st_flags`) and the 3.13 `isabs` rules on every platform and Python.

## D-55: Session-scoped determinism shims for time, random, secrets, uuid4, urandom, and getpid

- **Decision:** Add `blackoutpy/determinism.py` (`install`/`restore`), called by `session.activate` and `session._execute_once` before `patch.install` and restored after `patch.restore`. Seed `random` (saving and restoring `random.getstate()`), install a shared seeded `urandom_fn` onto both `os.urandom` (via `patch.install`, reclassified `CLASS_MODELLED` with `os.getpid`) and `random._urandom` (making `uuid.uuid4`, `random.SystemRandom`, and `secrets` deterministic), return fixed `FIXED_PID` from `os.getpid`, and replace `time` clocks (`time`, `monotonic`, `perf_counter`, `process_time`, `thread_time`, their `*_ns` pairs, and `clock_gettime*` where present) with strictly increasing seed-offset sequences. `time.sleep` sleeps for real and advances the shimmed clocks by the requested duration. Import `uuid` in `blackoutpy/determinism.py` and add `uuid.uuid1` and `uuid.getnode` to `MODULE_REFUSALS` (`use uuid.uuid4 or uuid.uuid5`) so even lazy `import uuid` inside `save()` is refused. Forward `seed` through `run_recorded(..., seed=...)` to both `determinism.install` and `tempdir.install`. Update `NondeterminismError` to mention module-level state and unseeded `datetime` values.
- **Context:** Realistic savers embed `uuid.uuid4().hex`, `time.time_ns()`, `random.random()`, `secrets.token_hex()`, or `os.getpid()` in temporary file names, which previously triggered `NondeterminismError`; `uuid.uuid1` and `uuid.getnode` read host clock/MAC addresses (or spawn `ifconfig` on macOS).
- **Alternatives rejected:**
  - Leaving `os.urandom` and `os.getpid` in `CLASS_PURE` and patching them only in `determinism.py`: rejected because putting them in `patch.install` gives automatic `posix`/`nt` mirroring and `sweep.py` rebinding of `from os import urandom, getpid`.
  - Trying to shim `datetime.datetime.now()`: rejected because `datetime.datetime` is implemented in C and cannot be attribute-patched reliably.
  - Modifying `blackoutpy/limits.py` to capture real clocks: rejected because `limits.py` waits via `threading.Event.wait`, which uses `threading`'s import-time monotonic clock and stays unaffected by patching `time`.
- **Consequences:** Attribute-style `time`, `random`, `secrets`, `SystemRandom`, `uuid.uuid4`, `os.urandom`, and `os.getpid` calls are reproducible by seed and restore identically on exit (including on exceptions). `from time import time` aliases are not swept (documented in `README.md`), while `from uuid import uuid4` works because `uuid.uuid4` resolves `os.urandom` at call time. Forwarding `seed` from `check_saver`/`explore` into `run_recorded` awaits a small follow-up since `saver.py` and `explore.py` were outside this step's allowed files.

## D-56: Replay command, unchanged bp1 token format, and seed forwarding from saver

- **Decision:** Keep the `bp1.<base64url>` token format unchanged (`v`, `k`, `log`, `model`, `seed`, `torn`, `world`). Extract `oplog_fingerprint()` and `format_failure_block()` in `blackoutpy/report.py` so `check` and `replay` share the exact fingerprint and block rendering. Add `blackoutpy/replay.py` with `decode_replay_token`, `replay_recorded`, and public `replay(token, save, load, old, new, order=None, timeout=...)` (re-exported from `blackoutpy/__init__.py` below the version guard). Add `replay` subcommand in `blackoutpy/cli.py`. Always re-record using `data["seed"]` from the token, and forward `seed=seed` inside `blackoutpy/saver.py` so `check_saver(..., seed=...)` and `--seed` seed `time`, `random`, `uuid4`, and `tempfile` names consistently with `replay`. For `torn=True` tokens (whose `bp1` format omits the tear point index), match legal candidate worlds sharing the exact persisted `op_id` set and prefer a torn candidate that reproduces the failure. Add a `replay` dispatch prefix in `tests/test_hostile.py` for corrupt-token `hostile/` cases.
- **Context:** Reports already emitted `bp1.` tokens, but nothing consumed them; replaying a `uuid4`-based saver checked with `--seed 7` requires both `check_saver` and `replay` to pass the session seed to `run_recorded`.
- **Alternatives rejected:**
  - Changing the `bp1` format to bump version or embed tear points: rejected because existing tokens in tests and docs must stay valid.
  - Using the default seed during `replay`: rejected because savers using `uuid4`, `time`, or `random` would fail the fingerprint check for the wrong reason.
  - Duplicating failure-block formatting inside `replay.py`: rejected because sharing `format_failure_block()` guarantees byte-identical reproduction.
- **Consequences:** Tokens from `check` (including non-default `--seed` and `uuid4`/`time` savers) replay byte-identically under CLI, API, subprocess, and `cp1252`; corrupt, stale, and no-longer-failing tokens exit `2` with their exact messages and no tracebacks.

## D-57: POSIX real-SIGKILL cross-check tool using a RawIOBase wrapper and unbuffered pipe handshake

- **Decision:** Add `tools/kill_crosscheck.py` (POSIX only; exits `2` on Windows) covering `S1` to `S8` from `examples/gallery.py`. In the child process, wrap `builtins.open`/`io.open` with a minimal real-fd `_RealRaw(io.RawIOBase)` under C `BufferedWriter`/`BufferedReader` (`VIRTUAL_BUFFER_SIZE`), plus `os.fsync`, `os.fdatasync` (when present), `os.replace`, `os.rename`, `os.unlink`, `os.remove`, `os.mkdir`, `os.rmdir`, and `ack`, pausing via unbuffered `os.write(1, "at k\n")` / blocking `os.read(0, 1)` right before operation `k`. The parent uses `select.select` with `20`-second handshake and exit timeouts, sends `signal.SIGKILL`, reaps the child, reads the real directory state relative to `os.path.realpath(tempfile.mkdtemp(...))` (safe for macOS `/var` symlinks), and compares it with the simulated all-persisted world at `k`. For `k == len(calls)`, the child runs to completion and reports its recorded op-kind sequence for comparison against the simulation. Add a CI step gated by `if: runner.os != 'Windows'` with `timeout-minutes: 2`.
- **Context:** V6 requires proving that process-crash worlds match real `SIGKILL` outcomes at every operation boundary; CPython's `builtins.open` uses C `io.FileIO` directly and bypasses Python `os.open`/`os.write`, so wrapping `open` with a real-fd `RawIOBase` is required to pause cleanly before `create`, `truncate`, and `write`.
- **Alternatives rejected:**
  - Relying on `ptrace` or `/proc`: rejected as Linux-only and unavailable on macOS.
  - Patching only `os.open`/`os.write`: rejected because `builtins.open` bypasses them in C.
  - Leaving `tempfile.mkdtemp()` unresolved: rejected because macOS resolves `/var` to `/private/var`.
- **Consequences:** CI verifies all eight gallery savers against real `SIGKILL` runs on Linux and macOS (validating process-crash boundaries only, not power loss); Windows cleanly skips the POSIX test and exits `2` if invoked directly.

## D-58: Observation contract, Vfs ReadTrap, taint-aware auto-expansion, and pruning in check_saver

- **Decision:** Add `ReadTrap` in `blackoutpy/observe.py` (`paths`, `listed_dirs`, `read_inodes`) and an optional `_read_trap` hook on `Vfs` (`set_read_trap`, notified on `read`, `size`, non-directory `lookup`, and `listdir`), enabled by `session.activate(..., read_trap=trap)` and always cleared in `finally:`. Extend `explore_properties()` and `explore()` with `observes=None`, `has_recovery=False`, and `pruner=None`: `observes=None` or `has_recovery=True` disables pruning (full tree), while a declared `observes` enables pruning using `read_observes=full_observes` so checks run against the full tree under the read trap. Any read of a file path outside `observes`, or content/size read of a tainted inode, expands `observes` and re-explores (at most 3 rounds; prints `observation: expanded to include <sorted names>` in `report.py` only when expanded; non-convergence raises `UsageError` exit `2` naming the path and `observes=[...]`). Directory listings (`os.listdir`) record names only in `listed_dirs` and never trigger expansion or taint. Update `check_saver()` to collect the paths `load` reads during `_sanity_load` on `main_run.vfs` and pass `observes` (with `data/state.json`) to `explore_properties()`.
- **Context:** Without observation-set pruning, unrelated appends (for example logging to a separate file `load` never reads) explode the relaxed state space and turn provable `SAFE` savers into sampled non-proofs; without the read trap, pruning would be unsound for fallback loaders reading `.bak`/`.tmp` files.
- **Alternatives rejected:**
  - Leaving `check_saver()` unpruned: rejected because unrelated file writes prevent exhaustive proofs on realistic savers.
  - Letting `os.listdir` expand all files in the listed directory: rejected because listing-only loaders read names, not contents, and expanding would defeat pruning.
  - Passing pruned-only images into `_rebuild_vfs_from_image`: rejected because a fallback `load` reading an unobserved `.bak` file would see `ENOENT` instead of triggering expansion.
- **Consequences:** Unrelated writes are pruned soundly (50 appends to an unread log yield exhaustive `SAFE`), fallback loaders auto-expand and match unpruned verdicts, non-converging dynamic reads fail cleanly with exit `2`, and `demo`/`corpus` outputs stay byte-identical.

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

## Planner decisions

The entries below record planning-level decisions that originally used shorthand labels `D59` to `D64` before being mapped onto the repository's sequential `D-NN` identifiers (continuing after `D-66`). Measured evidence lives in `evidence/ref_diff_full.json`, `evidence/conformance_full_nt.json`, and `evidence/conformance_full_posix.json` rather than hand-typed numbers here.

| Planner label | Decision id |
|---|---|
| `D59` | `D-67` |
| `D60` | `D-68` |
| `D61` | `D-69` |
| `D62` | `D-70` |
| `D63` | `D-71` |
| `D64` | `D-72` |

## D-67: Decline the stretch litmus test (NO-GO)

- **Decision:** Do not build the optional stretch litmus experiment comparing Blackoutpy against real filesystem power-cut tooling inside this release.
- **Context:** Time and portability constraints favour keeping the repository self-contained, standard-library-only, and runnable without kernel tools, virtual machines, or container setup across Windows, macOS, and Linux.
- **Alternatives rejected:**
  - Running an external crash-testing harness or VM-based disk logger: rejected because it requires privileged tooling and non-portable setup that violates the zero-dependency, no-Docker design.
  - Shipping a synthetic substitute labelled as a real power-cut test: rejected because `docs/MODEL.md` section 9 states that real power loss cannot be tested without a virtual machine.
- **Consequences:** Validation relies on the independent reference enumerator (`evidence/ref_diff_full.json`), real-OS conformance (`evidence/conformance_full_nt.json`, `evidence/conformance_full_posix.json`), and POSIX `SIGKILL` process-crash cross-checks (`tools/kill_crosscheck.py`).

## D-68: Lock the feature cut list to preserve soundness and shipping quality

- **Decision:** Defer non-essential scope (including `mmap`, threads, subprocesses, `sqlite3`, hard links, symlinks, extended attributes, directory renames, and recovery-crash enumeration) and keep them explicitly refused or documented as not modelled.
- **Context:** Expanding into unmodelled kernel or concurrency primitives would risk silent approximations and weaken the core soundness guarantees under time pressure.
- **Alternatives rejected:**
  - Partial best-effort shims for unmodelled features: rejected because silent approximation violates the default-deny rule and produces misleading `SAFE` verdicts.
  - Leaving excluded calls undocumented: rejected because judges and users need an explicit boundary between modelled, accepted-not-modelled, and refused behaviour.
- **Consequences:** Every excluded call is refused loudly by `blackoutpy/classification.py` and `blackoutpy/patch.py`, and the README edge-case table stays generated from `hostile/`.

## D-69: Inject fsync failures as EIO on file barriers with an optional replay key

- **Decision:** Model `--fsync-fail` (`fsync_fail` API argument) as `None`, a positive integer `N`, or `"each"`, injecting `OSError(errno.EIO, ...)` on file `fsync`/`fdatasync` calls (never directory barriers), recording `"fail": true` in the operation log so `docs/MODEL.md` section 6 marks covered unforced operations lost, and storing the optional `ff` key in `bp1.` replay tokens only when `fsync_fail` is set.
- **Context:** Applications must handle failed `fsync` calls without assuming a retry flushes previously failed dirty pages. Recording the failure in the existing log schema lets the enumerator and reference oracle stay aligned.
- **Alternatives rejected:**
  - Failing directory barriers with the same counter: rejected because file and directory barrier retries behave differently in the gallery `S9` scenario and user code.
  - Always including `"ff": null` in `bp1.` tokens: rejected because existing tokens generated without `fsync_fail` must stay byte-identical and valid.
- **Consequences:** `S9` reproduces the golden verdicts under `fsync_fail=1`, letting `EIO` escape ends the run without an `ack` and reports an `escaped` note, and existing `bp1.` tokens remain valid.

## D-70: Evaluate barrier necessity per recorded non-failed sync call and redundant pairs

- **Decision:** Analyse barrier necessity in `blackoutpy/barriers.py` over each recorded non-failed `fsync`, `fdatasync`, or `fsyncdir` call (up to the configured cap), classifying each as `LOAD-BEARING` if removing it alone raises any property's verdict rank (`SAFE` < `NO FAILURE FOUND` < `DEPENDS ON FILESYSTEM` < `UNSAFE`), `REDUNDANT ALONE` otherwise, and testing pairs of `REDUNDANT ALONE` calls (up to the pair cap) for `NEEDED TOGETHER`. Keep call sites out of the operation log in a side list on `RecordedRun`.
- **Context:** Users need actionable feedback on which sync calls actually protect their invariants without altering operation-log fingerprints, determinism checks, or `bp1.` replay tokens.
- **Alternatives rejected:**
  - Grouping barriers by file path or call site before removal: rejected because two calls on the same file can play different roles around a rename or intermediate write.
  - Storing source file/line metadata inside the operation log: rejected because line edits would perturb fingerprints and replay tokens.
- **Consequences:** Removing a barrier re-explores the recorded log without rerunning the saver; when no sync call is recorded, the report prints a single explicit line under `barriers:`.

## D-71: Materialize failing worlds as full trees under atomicity/ and durability/

- **Decision:** Implement `--materialize DIR` (`blackoutpy/materialize.py`) to refuse non-empty or non-directory targets, leave `DIR` uncreated when nothing fails, and write each failing property's full virtual tree (not only observed paths) under `DIR/atomicity/` or `DIR/durability/` alongside `TIMELINE.txt`.
- **Context:** Inspecting a failing crash state with ordinary tools requires real files, empty directories, and exact byte contents matching `apply_world()`.
- **Alternatives rejected:**
  - Materializing only `observes` items: rejected because unobserved files and empty directories are part of the real disk state that recovery code may encounter.
  - Overwriting an existing non-empty directory: rejected to prevent accidental data loss.
- **Consequences:** Real loaders can inspect materialized directories directly, unsafe path segments from operation logs are rejected before writing, and passing runs leave the filesystem untouched.

## D-72: Cut the speculative patch.py refactor

- **Decision:** Keep `blackoutpy/patch.py` in its current working structure instead of splitting or rewriting it late in the cycle.
- **Context:** `blackoutpy/patch.py` already passes the default-deny classification checks, conformance suites (`evidence/conformance_full_nt.json`, `evidence/conformance_full_posix.json`), and hostile tests; a large structural refactor without a behaviour change carries regression risk with no user-facing benefit.
- **Alternatives rejected:**
  - Splitting `patch.py` into multiple submodules during final hardening: rejected because moving tightly coupled descriptor, read-trap, and restore hooks risks subtle state-restoration bugs.
  - Leaving the trade-off unrecorded: rejected because AGENTS.md flags large modules and calls for documenting the decision.
- **Consequences:** Maintenance risk stays contained while all public interfaces, classification tables, and restoration invariants remain covered by existing tests.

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


