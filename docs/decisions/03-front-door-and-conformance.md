# Decisions: Front door, CLI and conformance

How a saver is run and checked, how errors are reported, and how the pretend disk is compared with the real one. Part of the [decision index](../../DECISIONS.md).

## Contents

- [D-22: Default to both strict and relaxed with torn writes off](#d-22-default-to-both-strict-and-relaxed-with-torn-writes-off)
- [D-23: Use full-tree observation without pruning in the front door](#d-23-use-full-tree-observation-without-pruning-in-the-front-door)
- [D-24: Run checks on a rebuilt Vfs under interception](#d-24-run-checks-on-a-rebuilt-vfs-under-interception)
- [D-25: Derive check_saver's starting durable state by running save(path, old)](#d-25-derive-check_savers-starting-durable-state-by-running-savepath-old)
- [D-26: Classify S1's earliest cut after truncate under Cause C](#d-26-classify-s1s-earliest-cut-after-truncate-under-cause-c)
- [D-27: CLI subcommands, exit codes, and clean error reporting](#d-27-cli-subcommands-exit-codes-and-clean-error-reporting)
- [D-28: Load user files via private module names and resolve gallery/golden relative to the package](#d-28-load-user-files-via-private-module-names-and-resolve-gallerygolden-relative-to-the-package)
- [D-29: Reconfigure stdout/stderr to UTF-8 with errors="replace" at CLI start](#d-29-reconfigure-stdoutstderr-to-utf-8-with-errorsreplace-at-cli-start)
- [D-30: Differential conformance compares per-step outcomes and final trees with platform-aware exclusions](#d-30-differential-conformance-compares-per-step-outcomes-and-final-trees-with-platform-aware-exclusions)
- [D-31: Record three Windows CRT quirks as platform-scoped KNOWN_DIVERGENCES](#d-31-record-three-windows-crt-quirks-as-platform-scoped-known_divergences)
- [D-32: Raise io.UnsupportedOperation on unbuffered VirtualRaw access-mode mismatches](#d-32-raise-iounsupportedoperation-on-unbuffered-virtualraw-access-mode-mismatches)
- [D-33: Executable documentation commands in README.md and JUDGES.md](#d-33-executable-documentation-commands-in-readmemd-and-judgesmd)
- [D-34: Directory descriptors follow POSIX for write and are refused for lseek](#d-34-directory-descriptors-follow-posix-for-write-and-are-refused-for-lseek)
- [D-35: Model read-only observation calls and os.makedirs directly against volatile Vfs state](#d-35-model-read-only-observation-calls-and-osmakedirs-directly-against-volatile-vfs-state)
- [D-36: Read FakeFds._get for os.fstat and keep conformance stat_size/makedirs constrained](#d-36-read-fakefds_get-for-osfstat-and-keep-conformance-stat_sizemakedirs-constrained)
- [D-37: Zero-byte writes never move a descriptor's position](#d-37-zero-byte-writes-never-move-a-descriptors-position)
- [D-38: Disclose unintercepted direct constructors in JUDGES.md and README.md](#d-38-disclose-unintercepted-direct-constructors-in-judgesmd-and-readmemd)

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
  - Printing tracebacks on user mistakes: rejected because it violates the project rule that user mistakes never print tracebacks.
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
