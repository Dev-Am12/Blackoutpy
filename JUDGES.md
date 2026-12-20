# Judges Guide

Blackoutpy exercises your save function against a simulated disk under a virtual root, enumerates the states its
stated model allows after a power cut, and reports the smallest failing timeline with a replay token. Every public
callable in `os`, `posix`/`nt`, `io`, and `fcntl` is classified (modelled, pure, accepted-not-modelled, or refused
by default), and a lazy audit-hook tripwire stops escaped real file operations; because Python emits no audit event
for `os.write`, `os.pwrite`, `os.ftruncate`, `os.fsync`, or `os.sync`, a real descriptor opened before a session is
not guarded.

## Requirements

- Python 3.11 or newer, nothing to install.
- Works on Windows, macOS, and Linux.

## Five-minute path

POSIX shells (Linux, macOS, Git Bash):

```text
$ python -m blackoutpy demo   # exit 0
$ python -m blackoutpy corpus   # exit 0
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}'   # exit 1
$ python -m blackoutpy check examples/gallery.py:s5_save load --old '{"a": 1}' --new '{"a": 2}'   # exit 0
$ python -m unittest discover -s tests   # exit 0
```

Windows PowerShell (single-quoted JSON, or `--old-file` / `--new-file` with UTF-8 JSON files to avoid quoting):

```text
$ python -m blackoutpy demo   # exit 0
$ python -m blackoutpy corpus   # exit 0
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{\"a\": 1}' --new '{\"a\": 2}'   # exit 1
$ python -m blackoutpy check examples/gallery.py:s5_save load --old '{\"a\": 1}' --new '{\"a\": 2}'   # exit 0
$ python -m unittest discover -s tests   # exit 0
```

File form (any shell, with UTF-8 JSON files `old.json` and `new.json`):

```text
python -m blackoutpy check examples/gallery.py:s1_save load --old-file old.json --new-file new.json
```

Replay a `bp1.` token printed by `check` (same arguments after the token; exits `1` when reproduced):

```text
python -m blackoutpy replay <token> examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}'
```

More features (barriers, failed fsync, torn writes; none writes a folder):

```text
$ python -m blackoutpy check examples/gallery.py:s5_save load --old '{"a": 1}' --new '{"a": 2}' --barriers  # exit 0
$ python -m blackoutpy check examples/gallery.py:s5_save load --old 1 --new 2 --fsync-fail each  # exit 0
$ python -m blackoutpy check examples/gallery.py:s3_save load --old '{"a": 1}' --new '{"a": 2}' --torn  # exit 1
```

Pass `--materialize DIR` to `check` to write each failing world's tree and `TIMELINE.txt` to a new or empty folder.

## Verdicts and output

- `demo` prints S1-S5; `corpus` matches S1-S9 (`corpus: 9 of 9 match the golden verdicts`); `s1_save` exits `1`.
- `SAFE`: every crash point passed exhaustively under both strict and relaxed models.
- `DEPENDS ON FILESYSTEM`: passed strict, failed relaxed (or strict-torn vs relaxed-torn when `--torn` is set).
- `UNSAFE`: failed even under strict; reports the earliest failing timeline and a `bp1.` replay token.
- `NO FAILURE FOUND in N sampled worlds (not a proof)`: sampled search found no failure; never labelled `SAFE`.

## Platform notes

- **Windows:** POSIX dir-sync model; NTFS divergences are listed in `evidence/conformance_full_nt.json`.
- **macOS:** BSD flags and `_fcopyfile` paths are handled; `tools/kill_crosscheck.py` runs in CI.
- **Linux:** POSIX conformance is in `evidence/conformance_full_posix.json`; `tools/kill_crosscheck.py` runs in CI.

## Where to look in the code

- `docs/MODEL.md` — authoritative specification of micro-operations, barriers, worlds, pruning, and verdicts.
- `blackoutpy/model.py`, `blackoutpy/worlds.py`, `blackoutpy/enumerate.py` — rules, worlds, enumeration, and pruning.
- `blackoutpy/vfs.py`, `blackoutpy/fds.py`, `blackoutpy/rawio.py`, `blackoutpy/patch.py` — virtual disk and I/O layer.
- `blackoutpy/barriers.py`, `blackoutpy/faults.py`, `blackoutpy/replay.py`, `blackoutpy/shrink.py` — analysis tools.
- `blackoutpy/sweep.py`, `blackoutpy/session.py`, `blackoutpy/tripwire.py` — alias sweep, session, and tripwire.
- `tools/diff_reference.py` and `tools/conformance.py` — independent enumerator diff and real-OS conformance checks.

## What is not claimed

See [What this does not prove](README.md#what-this-does-not-prove) and [Not handled](README.md#not-handled) in
`README.md`.
