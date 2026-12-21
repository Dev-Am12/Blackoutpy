# Decisions: The virtual disk

How the pretend file system, descriptors and buffers behave, and why each rule follows the real operating system. Part of the [decision index](../../DECISIONS.md).

## Contents

- [D-10: Keep Vfs volatile-only with an integrated operation-log recorder](#d-10-keep-vfs-volatile-only-with-an-integrated-operation-log-recorder)
- [D-11: Vfs recording rules for empty writes, truncate, failed calls, and fail=True barriers](#d-11-vfs-recording-rules-for-empty-writes-truncate-failed-calls-and-failtrue-barriers)
- [D-12: Use a fixed VIRTUAL_BUFFER_SIZE = 8192](#d-12-use-a-fixed-virtual_buffer_size--8192)
- [D-13: Allocate simulated descriptors lowest-free starting at 2**30](#d-13-allocate-simulated-descriptors-lowest-free-starting-at-230)
- [D-14: Preserve locale default text encoding via io.text_encoding](#d-14-preserve-locale-default-text-encoding-via-iotext_encoding)
- [D-15: Refuse durability-altering and unknown open flags; ignore harmless ones](#d-15-refuse-durability-altering-and-unknown-open-flags-ignore-harmless-ones)
- [D-16: Use a nonexistent virtual root checked before patching](#d-16-use-a-nonexistent-virtual-root-checked-before-patching)
- [D-17: Case-sensitive POSIX-style model paths with Windows-aware root prefix matching](#d-17-case-sensitive-posix-style-model-paths-with-windows-aware-root-prefix-matching)
- [D-18: Record only successful calls and refuse unmodelled calls loudly](#d-18-record-only-successful-calls-and-refuse-unmodelled-calls-loudly)
- [D-19: Allow directory descriptors on every platform, including Windows](#d-19-allow-directory-descriptors-on-every-platform-including-windows)
- [D-20: Refused open flags match by full bit containment and name every alias](#d-20-refused-open-flags-match-by-full-bit-containment-and-name-every-alias)
- [D-21: Buffer chunking follows the interpreter's own C classes, and tests measure it live](#d-21-buffer-chunking-follows-the-interpreters-own-c-classes-and-tests-measure-it-live)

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
