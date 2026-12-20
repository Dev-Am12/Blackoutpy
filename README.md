# Blackoutpy

Blackoutpy pretends the power was cut at every moment of Python file-saving code, enumerates the disk states its
stated model allows, checks your invariant on each one, and reports the smallest failing timeline with a replay token.
Precision lane, Code Olympics Winter 2026.

<!-- BEGIN contrast-table -->
| saver | atomicity | durability |
| --- | --- | --- |
| `S1` naive overwrite (truncate, write, close) | UNSAFE | UNSAFE |
| `S3` temp file plus rename, no fsync | DEPENDS ON FILESYSTEM | UNSAFE |
| `S5` temp file, fsync file, rename, fsync directory | SAFE | SAFE |
<!-- END contrast-table -->

Go further with `--fsync-fail N|each` (inject `EIO` into file sync calls), `--barriers` (rank which sync calls are
load-bearing), and `--materialize DIR` (write a failing world's full tree and `TIMELINE.txt` to a real folder).

## Run it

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

## Tests

```text
$ python -m unittest discover -s tests   # exit 0
```

## Check your own save function

Pass a `save` and `load` function along with JSON values for the old and new state:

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

Exit codes: `0` no failing world found; `1` failing world found (`DEPENDS ON FILESYSTEM` counts as `1`);
`2` tool, workload, or usage error (no traceback for user mistakes).

## What it checks

`check_saver` evaluates two properties:

- **ATOMICITY**: after any crash point, `load()` returns a value equal to either `old` or `new`.
- **DURABILITY**: after the saver has acknowledged success, `load()` returns a value equal to `new`.

Two persistence models run by default:

- **strict**: pending operations persist as a prefix in program order, and every operation up to the last successful
  barrier persists. It represents an optimistic ordered-journal filesystem.
- **relaxed**: every forced operation persists, plus any subset of the remaining unforced operations in emission
  order (atomic rename groups stay whole). It represents a pessimistic filesystem where data, size, and directory
  updates can reorder independently.

Verdicts:

- `SAFE`: passed both models in an exhaustive search.
- `DEPENDS ON FILESYSTEM`: passed `strict`, failed `relaxed`.
- `UNSAFE`: failed `strict` (and therefore also fails `relaxed`).
- `NO FAILURE FOUND in N sampled worlds (not a proof)`: sampled search exceeded 16,384 worlds at one or more crash
  points and found no failure; it is never labelled `SAFE`.

## Deep-dive flags

### Torn writes (`--torn`)

Torn 512-byte sector writes are off by default; pass `--torn` to test partial sector-aligned writes:

```text
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a": 1}' --new '{"a": 2}' --torn   # exit 1
```

### Injecting fsync failures (`--fsync-fail`)

Pass `--fsync-fail N` (1-based file `fsync`/`fdatasync` call index) or `--fsync-fail each` to inject `OSError(EIO)`
into file sync calls and record the failed sync in the model (directory `fsync` calls and errors other than `EIO` are
not injected). `--fsync-fail` on a saver with no file fsync call exits 2 with
`the run has only 0 file fsync calls; --fsync-fail each never fires`. A saver that lets `EIO` escape ends the run
without `ack`, skips the post-save sanity load, and can get `SAFE` with an `and save() did not catch it` note:

```text
$ python -m blackoutpy check examples/gallery.py:s5_save load --old '{"a":1}' --new '{"a":2}' --fsync-fail each # exit 0
```

### Barrier necessity (`--barriers`)

Pass `--barriers` on `check` (cannot be combined with `--fsync-fail`) to remove each recorded `fsync`, `fdatasync`,
and directory `fsync` call in turn without re-running `save()`, plus up to 10 redundant pairs:

```text
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a": 1}' --new '{"a": 2}' --barriers   # exit 1
```

### Materializing a failing world (`--materialize`)

Pass `--materialize DIR` to write each failing property's full persisted tree and `TIMELINE.txt` under an empty or new
folder `DIR` (leaving it uncreated when nothing fails):

```text
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a":1}' --new '{"a":2}' --materialize out # exit 1
```

## Gallery (S1 to S9)

Generated from `tests/golden_verdicts.json` by `python tools/gen_readme_tables.py --write`:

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

## Verification

| claim | command | evidence file |
| --- | --- | --- |
| Reference enumerator diff | `python tools/diff_reference.py --quick` | `evidence/ref_diff_full.json` |
| Conformance on `nt` | `python tools/conformance.py --programs 5000` | `evidence/conformance_full_nt.json` |
| Conformance on `posix` | `python tools/conformance.py --programs 5000` | `evidence/conformance_full_posix.json` |
| Golden corpus (S1 to S9) | `python -m blackoutpy corpus` | `tests/golden_verdicts.json` |
| Kill cross-check (POSIX CI only) | `python tools/kill_crosscheck.py` | none (POSIX CI only) |
| every documented command and number is checked | `python tools/claim_check.py` | none (runs live) |

```text
$ python -m blackoutpy corpus   # exit 0
$ python tools/diff_reference.py --quick   # exit 0
```

<!-- BEGIN conformance-table -->
| platform | programs | outcomes compared | known divergences | unexpected |
| --- | --- | --- | --- | --- |
| `nt` | 5000 | 98271 | 188 | 0 |
| `posix` | 5000 | 100030 | 0 | 0 |
<!-- END conformance-table -->

## Edge cases tested

Generated from `hostile/` by `python tools/gen_readme_tables.py --write` (`--check` fails if stale):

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
| `fsync_fail_bad_arg.py` | non-integer --fsync-fail rejected | 2 | `invalid value for --fsync-fail: 'x'` |
| `fsync_fail_zero.py` | zero --fsync-fail rejected | 2 | `invalid value for --fsync-fail: '0'` |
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

## What this does not prove

- Both enumerators were derived from the same specification (`docs/MODEL.md`), so agreement proves the code matches
  the specification, not that the specification matches real disks.
- The strict model is the optimistic ordered-journal model; the relaxed model is the pessimistic one; real
  filesystems lie between them.
- A rename between two directories is treated as one atomic group that is forced as a whole if either directory is
  synced; this can only hide the state of the source name, never the target.
- Directory durability verdicts are statements about the POSIX model; real Windows has no documented way for a program
  to flush a directory. The simulator accepts directory descriptors on every platform, so a save function that skips
  the directory flush on Windows with an `os.name` check will be checked without it there.
- The tool checks the code you give it; it does not look at your disk.
- On POSIX (Linux and macOS CI), `python tools/kill_crosscheck.py` cross-checks process-crash worlds against real
  `SIGKILL` runs; this validates process-crash boundaries only, not power-loss behaviour.
- How a buffered write is split into operations follows the interpreter's own buffered writer, which changed for a
  single write of exactly the buffer size in Python 3.13, so a verdict is a statement about your code on the
  interpreter that ran it; every report prints the Python version.

## Not handled

- Threads and signals.
- `mmap`.
- Subprocesses.
- `sqlite3`.
- Hard links and symlinks (`os.link` and `os.symlink` raise `UnsupportedCallError`).
- Permissions, ownership, and timestamps: `os.chmod`, `os.fchmod`, `os.umask`, `os.utime`, `fcntl.flock`, and
  `fcntl.lockf` run as counted no-ops (never touching content, size, names, or barriers) and are listed on the
  `accepted:` line of the report; `os.chown`, `os.fchown`, `os.lchown`, and `os.path.getmtime`/`getatime`/`getctime`
  are refused.
- Directory renames (refused with `VfsUnsupportedError` naming the operation).
- Disk-full errors.
- Crashes during recovery.
- Direct `io.FileIO` and `io.open_code` are refused by the classification table, every unclassified public callable
  on `os`, `posix`/`nt`, `io`, and `fcntl` is refused by default, and a lazy `sys.addaudithook` tripwire stops
  escaped real file writes, renames, removes, mkdirs, rmdirs, truncates, links, chmods, and utimes (recording the
  error even if caught). Residual: Python emits no audit event for `os.write`, `os.pwrite`, `os.ftruncate`,
  `os.fsync`, or `os.sync`, so a real descriptor opened before a session started is not guarded.
- Resource caps: single file size is capped at 64 MiB, total written payload per run at 16 MiB, and recorded calls
  per run at 100,000; exceeding a cap raises `UnsupportedCallError`.
- Determinism shims: while a session is active, `time` clocks (`time`, `monotonic`, `perf_counter`,
  `process_time`, `thread_time`, and `*_ns` plus `clock_gettime*` where present), `random`, `random._urandom`
  (covering `SystemRandom` and `secrets`), `os.urandom` (covering `uuid.uuid4`), `os.getpid`, and `tempfile` names
  are seeded deterministically from the session seed; `time.sleep` sleeps for real and advances the shimmed clocks.
  `uuid.uuid1` and `uuid.getnode` are refused (`use uuid.uuid4 or uuid.uuid5`). Not seeded: `datetime.datetime.now`
  (implemented in C) and `from time import time` aliases (not swept; use `time.time()`). `from uuid import uuid4`
  works because `uuid.uuid4` reads `os.urandom` at call time.
- Observation contract and pruning: `check_saver` collects the paths `load` reads under a read trap and prunes
  unrelated writes/truncates (`explore(..., observes=None)` disables pruning). Reading a file outside `observes` or
  a tainted inode expands `observes` and re-explores up to 3 rounds (printing `observation: expanded to include ...`);
  directory listings read names only and expand nothing. Non-converging dynamic reads exit 2.
- Wall-clock limits: an internal watchdog thread stops each workload run after 30 seconds and each property's checks
  after 120 seconds (adjustable via `--timeout SECONDS`; checks get four times that) using
  `PyThreadState_SetAsyncExc` with `TimeLimitError` (exit 2). Code blocked inside a single C call cannot be
  interrupted until it returns to Python bytecode.
- Observation calls: `os.path.exists`, `os.path.isfile`, `os.path.isdir`, `os.path.lexists`, `os.path.islink`,
  `os.path.getsize`, `os.stat`, `os.lstat`, `os.fstat`, `os.listdir`, `os.scandir`, `os.walk`, `os.access`, and
  `os.makedirs` are modelled against the volatile virtual disk; `os.fwalk`, `os.chown`, `os.fchown`, `os.lchown`,
  `os.readlink`, and `os.path.getmtime`/`getatime`/`getctime` are refused.
- `pathlib`: `write_text`, `write_bytes`, `read_text`, `read_bytes`, `open`, `rename`, `replace`, `unlink`
  (including `missing_ok`), `mkdir` (`parents`, `exist_ok`), `exists`, `is_file`, `is_dir`, `iterdir`, `glob`,
  `rglob`, `resolve(strict=False)`, and `touch` (`exist_ok=True` and `False`) work over the virtual disk.
- `tempfile`: `mkstemp`, `mkdtemp`, `NamedTemporaryFile` (`delete=True` unlinks on close through patched
  `os.unlink`; `delete=False` does not), and `gettempdir` work with deterministic names and a lazy durable
  `<root>/tmp` directory; `TemporaryFile` and `TemporaryDirectory` cleanup (`shutil.rmtree`) are refused by name.
- `shutil`: `shutil.copy`, `shutil.copy2`, `shutil.copyfile`, and `shutil.move` work over the virtual disk
  (`os.sendfile` and `os.copy_file_range` answer `ENOSYS` and `os.listxattr` answers `ENOTSUP` so stdlib fallbacks
  run through `open()`, and on Windows `shutil.copy2` bypasses `_winapi.CopyFile2` to run `copyfile` and
  `copystat`). `shutil.copytree` and `shutil.rmtree` are refused by name.
- Refused modules (installed only when already present in `sys.modules` at session start): `subprocess.Popen` (which
  also stops `subprocess.run`, `call`, `check_call`, and `check_output`), `mmap.mmap`, `sqlite3.connect`,
  `threading.Thread.start` (except internal threads marked `_blackoutpy_internal = True`), and `asyncio.run`.
  Residual: a lazy import of one of these modules inside a checked `save` function escapes installation.
- Save functions that read files other than through the supported intercepted calls (`open`, `io.open`, `os.open`,
  `os.fdopen`, `os.read`, `os.write`, `os.pread`/`os.pwrite` on POSIX, `os.lseek`, `os.truncate`, `os.ftruncate`,
  `os.fsync`, `os.fdatasync`, `os.replace`, `os.rename`, `os.unlink`, `os.remove`, `os.mkdir`, `os.rmdir`,
  `os.makedirs`, `os.stat`, `os.lstat`, `os.fstat`, `os.listdir`, `os.access`, and
  `os.path.{exists,lexists,isfile,isdir,islink,getsize}`).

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

The specification, plan, and review were done with Claude (Anthropic). The code was written by coding agents
(Gemini 4 Hydrogen and GPT 6 Luna) working under the rules in [AGENTS.md](AGENTS.md). The author chose the project,
the lane, the model's rules, and every product decision, ran every verification command, and reviewed the code of
each step against the specification. [DECISIONS.md](DECISIONS.md) records the judgment calls. The specification was
written before the code, and an independent second enumerator, written from the specification alone by a separate
agent session, is compared with the production one on thousands of random logs.

## Layout

- `.github/` — GitHub Actions CI workflow running tests, stdlib-only check, and conformance on eight matrix cells.
- `blackoutpy/` — the standard-library-only package (model, enumerator, VFS, interception, front door, CLI).
- `docs/` — the formal specification (`MODEL.md`).
- `evidence/` — committed outputs generated by tools in `tools/`.
- `examples/` — `examples/gallery.py` (savers `S1` to `S9`) and `examples/redundant_fsync.py`.
- `hostile/` — one file per hostile or edge-case input with its expected exit code and message.
- `tests/` — `unittest` suite covering the model, enumerator, VFS, interception, CLI, conformance, and docs.
- `tools/` — reference enumerator, differential harnesses, conformance tool, and stdlib-only checker.

## Decisions

- Standard library only: no third-party dependencies ([DECISIONS.md#d-01](DECISIONS.md#d-01-standard-library-only)).
- Two models bracketing real filesystems, with torn writes off by default
  ([DECISIONS.md#d-22](DECISIONS.md#d-22-default-to-both-strict-and-relaxed-with-torn-writes-off)).
- `SAFE` only when exhaustive; sampled searches never report `SAFE`
  ([DECISIONS.md#d-06](DECISIONS.md#d-06-compare-world-counts-against-the-exhaustive-threshold-after-pruning-m73)).
- Refuse unmodelled calls rather than approximate them silently
  ([DECISIONS.md#d-18](DECISIONS.md#d-18-record-only-successful-calls-and-refuse-unmodelled-calls-loudly)).
- The model is specified in [docs/MODEL.md](docs/MODEL.md) and checked by a second independent enumerator
  (entry `D-03` in [DECISIONS.md](DECISIONS.md)).

See [JUDGES.md](JUDGES.md) for a five-minute walkthrough.
