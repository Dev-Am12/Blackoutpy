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

## What you should see

- `demo` prints the five-row verdict table (`S1` through `S5`), the full failing timeline for `S1`, and a usage hint.
- `corpus` compares `S1` through `S9` against `tests/golden_verdicts.json` (with torn off and on; `S9` runs with
  `fsync_fail=1`) and ends with `corpus: 9 of 9 match the golden verdicts`.
- `check` on `s1_save` prints `ATOMICITY   UNSAFE`, `DURABILITY  UNSAFE`, failing timelines, and replay tokens.
- `check` on `s5_save` prints `ATOMICITY   SAFE` and `DURABILITY  SAFE` with exit code `0`.
- `unittest` runs the quick-tier test suite (including doc commands, conformance controls, and golden verdicts).

## Where to look in the code

- `docs/MODEL.md` — authoritative specification of micro-operations, barriers, worlds, pruning, and verdicts.
- `blackoutpy/model.py` and `blackoutpy/worlds.py` — operation-log validation, micro-operations, and world generation.
- `blackoutpy/enumerate.py` — crash-point enumeration, exhaustive vs sampled labeling, and observation pruning.
- `blackoutpy/vfs.py`, `blackoutpy/fds.py`, `blackoutpy/rawio.py`, and `blackoutpy/patch.py` — virtual disk and I/O
  interception.
- `tools/diff_reference.py` and `tools/conformance.py` — independent enumerator diff and real-OS conformance checks.

## What is not claimed

See [What this does not prove](README.md#what-this-does-not-prove) and [Not handled](README.md#not-handled) in
`README.md`.
