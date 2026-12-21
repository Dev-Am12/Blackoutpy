# Limits

What Blackoutpy models, what it accepts without modelling, what it refuses, and what it cannot show. Every item here
is either enforced by a test or is a stated boundary of the model. The short version is in the
[README](../README.md#what-it-does-not-do).

## Contents

- [What a verdict does and does not mean](#what-a-verdict-does-and-does-not-mean)
- [Not modelled](#not-modelled)
- [Accepted without modelling](#accepted-without-modelling)
- [Modelled surface](#modelled-surface)
- [Refused by name](#refused-by-name)
- [Guards and their residual gaps](#guards-and-their-residual-gaps)
- [Caps, time limits and determinism](#caps-time-limits-and-determinism)
- [Observation contract and pruning](#observation-contract-and-pruning)
- [Platform notes](#platform-notes)

## What a verdict does and does not mean

- Both enumerators were derived from the same specification ([MODEL.md](MODEL.md)), so their agreement shows the code
  matches the specification, not that the specification matches real disks.
- Strict is the optimistic ordered-journal model and relaxed the pessimistic one; real filesystems lie between them.
  `DEPENDS ON FILESYSTEM` marks the gap.
- Power loss itself is never tested; it would need a virtual machine. On POSIX, `tools/kill_crosscheck.py` compares the
  process-crash worlds (every call applied, nothing lost) with real `SIGKILL` runs. That validates call boundaries only.
- A rename between two directories is one atomic group, forced as a whole if either directory is synced. This can only
  hide the state of the source name, never the target.
- The tool checks the code you give it. It does not look at your disk.
- How a buffered write is split into operations follows the interpreter's own buffered writer, which changed for a
  single write of exactly the buffer size in Python 3.13. A verdict is about your code on the interpreter that ran it;
  every report prints the Python version.
- The cause text printed with a failure is generic. It does not yet tell a missing `fsync` from one that failed.
- `--fsync-fail` injects `EIO` into file `fsync` and `fdatasync` only. Directory syncs and other errors are not injected.

## Not modelled

Threads and signals; `mmap`; subprocesses; `sqlite3`; hard links and symlinks; permissions, ownership and timestamps
(see the next section); directory inode numbers (every directory reports `st_ino = 0`, so `os.path.samefile` on two
directories is not modelled); directory renames (refused with `VfsUnsupportedError` naming the operation); disk-full
errors; crashes during recovery; sector sizes other than 512; reordering below the units of MODEL.md section 5. Calls
made through `ctypes` or another C extension are not intercepted, so they reach the real system unseen.

The old state is built by running `save(old)` on an empty disk. If that raises `FileNotFoundError`, it is retried once
from an empty `data/state.json`, calling `save(old)` twice, and the report prints a `setup:` line. For a saver that
reads real earlier content, pass `--setup-file NAME=PATH` (repeatable; places `PATH` at `data/NAME` before `save(old)`
and disables the empty-file retry).

## Accepted without modelling

`os.chmod`, `os.fchmod`, `os.umask`, `os.utime`, `fcntl.flock` and `fcntl.lockf` run as counted no-ops. They never touch
content, size, names or barriers, and every report lists them on its `accepted:` line when one ran. `os.umask`
starts at `0o022`, never reads the host's mask, and is restored when the session ends.

## Modelled surface

| Area | Works over the virtual disk | Refused |
| --- | --- | --- |
| `open` family | `open`, `io.open`, `os.open`, `os.fdopen`, `os.read`, `os.write`, `os.lseek` | `io.FileIO`, `io.open_code` |
| Descriptors | `os.fsync`, `os.fdatasync` (descriptor or file object), `os.truncate`, `os.ftruncate`, POSIX `os.pread`, `os.pwrite` | `os.pwrite` on an append descriptor |
| Names | `os.replace`, `os.rename`, `os.unlink`, `os.remove`, `os.mkdir`, `os.rmdir`, `os.makedirs` | `os.link`, `os.symlink` |
| Observation | `os.stat`, `os.lstat`, `os.fstat`, `os.listdir`, `os.scandir`, `os.walk`, `os.access`, `os.path.exists`, `isfile`, `isdir`, `lexists`, `islink`, `getsize` | `os.fwalk`, `os.readlink`, `os.chown`, `os.path.getmtime`, `getatime`, `getctime` |
| `pathlib` | `write_text`, `write_bytes`, `read_text`, `read_bytes`, `open`, `rename`, `replace`, `unlink`, `mkdir`, `exists`, `is_file`, `is_dir`, `iterdir`, `glob`, `rglob`, `resolve(strict=False)`, `touch` | |
| `tempfile` | `mkstemp`, `mkdtemp`, `NamedTemporaryFile`, `gettempdir`, with deterministic names | `TemporaryFile`, `TemporaryDirectory` cleanup |
| `shutil` | `copy`, `copy2`, `copyfile`, `move` | `copytree`, `rmtree` |

`os.sendfile` and `os.copy_file_range` answer `ENOSYS`, and `os.listxattr` answers `ENOTSUP`, so that the standard
library's fast paths fall back to `open()`. On macOS `posix._fcopyfile`, `chflags` and `lchflags` answer `ENOTSUP` for the same reason; on Windows
`shutil.copy2` skips `_winapi.CopyFile2`.

## Refused by name

Every public callable of `os`, `posix`/`nt`, `io` and `fcntl` has exactly one class: modelled, pure, read-only
passthrough, accepted, or refused. A name that has no class is refused. The message names the call and says what to
do instead. Some module functions are refused too, also when the module is first imported inside `save()`:
`subprocess.Popen` (which also stops `run`, `call`, `check_call` and `check_output`), `mmap.mmap`, `sqlite3.connect`,
`threading.Thread.start` (internal threads excepted), `asyncio.run`, `shutil.copytree`, `shutil.rmtree`, `uuid.uuid1`
and `uuid.getnode`. The audit-hook tripwire also stops `sqlite3.connect` and `subprocess.Popen` when they are reached
another way, such as through `_sqlite3`.

## Guards and their residual gaps

- Direct `io.FileIO` is refused. A lazy audit-hook tripwire stops real file writes, renames, removes, mkdirs, rmdirs,
  truncates, links, chmods and utimes that escaped the simulation, and records the error even if the code caught it.
- Residual gap: Python emits no audit event for `os.write`, `os.pwrite`, `os.ftruncate`, `os.fsync` or `os.sync`. A real
  descriptor opened before a session started is therefore not guarded.
- Aliases are swept one level deep (function defaults, closures, the module's globals and the classes it defines).
  A deeper alias is not swept; the tripwire catches the real call it makes.

## Caps, time limits and determinism

- CLI JSON inputs (`--old`, `--new`, `--old-file`, and `--new-file`) are limited to a container nesting depth of 128
  (`{}` and `[]`, ignoring brackets inside strings). Deeper input is rejected before `json.loads()` and before the
  user's `save()` or `load()` runs, exiting with code 2. File inputs (`--old-file`, `--new-file`) must be regular files
  within the 64 MiB file-size cap and are read with a bounded read.
- `--seed` accepts unsigned 64-bit integers (`0` to `2^64 - 1`). Replay tokens are bounded to `MAX_FILE_SIZE // 16`
  characters before base64 decoding and use the same JSON nesting and parser validation.
- Sampled searches that find no failure return exit code `3` (inconclusive, not a proof), never `0`.
- Only run trusted saver and loader code: Blackoutpy is a correctness-testing tool, not a security sandbox.
- A single file is capped at 64 MiB, the total written payload per run at 16 MiB and the recorded calls per run at
  100,000. Exceeding a cap raises `UnsupportedCallError`.
- A watchdog stops each workload run after 30 seconds and each property's checks after 120 seconds (`--timeout SECONDS`
  adjusts it; checks get four times that) with `TimeLimitError` (exit 2). Code blocked inside one C call cannot be
  interrupted until it returns to Python bytecode.
- Code that catches the timeout and keeps running (a loop with bare `except:` or `except BaseException:`) is ended by
  the command line tool five seconds later with exit 2. In the Python API, `check_saver()` never ends your process, so
  a loop that swallows `BaseException` is not stopped.
- While a session is active the clocks (`time`, `monotonic`, `perf_counter`, `process_time`, `thread_time` and their
  `_ns` forms), `random`, `secrets`, `os.urandom`, `os.getpid` and `tempfile` names are seeded from the session seed.
  `time.sleep` really sleeps and advances the shimmed clocks.
- Not seeded or intercepted: `datetime.datetime.now` (implemented in C) and `from time import ...` aliases (including
  `time.sleep`). Call `time.time()`, `time.sleep()`, and other clock functions through the `time` module.
- Torn replay tokens record the tear points whenever any choice in the world is torn, or when the combination search
  would exceed 65,536. A legacy token without them that needs that many is refused with exit 2.
- A replay of a world that fails both properties reports `ATOMICITY` (checked first).

## Observation contract and pruning

`check_saver` records the paths `load()` reads and prunes writes and truncates it cannot observe. Pruning is off for
`explore(..., observes=None)`. If `load()` reads a file outside the recorded set, or a tainted inode, the set is
expanded and the search repeated, up to three rounds, with a printed `observation: expanded to include ...` line.
Directory listings read names only and expand nothing. A load that never converges exits 2. A test compares pruned
and unpruned results on every scenario ([D-58](decisions/05-limits-shrinking-replay-observation.md)).

## Platform notes

Directory durability verdicts are statements about the POSIX model. Windows has no documented way to flush a
directory, and the simulator accepts directory descriptors on every platform, so a saver that skips the directory flush
on Windows with an `os.name` check is checked without it there. The named differences between the simulator and
NTFS are listed in `evidence/conformance_full_nt.json`.
