# Evaluator's guide

Needs Python 3.11 or newer and nothing else. `python tools/claim_check.py` re-runs the commands here and in the README.

## Five minutes

1. The built-in demo: five ways to save a file, each checked with the power cut at every moment.

```text
$ python -m blackoutpy demo   # exit 0
```

2. One failure in full, then the same failure from a file of inputs, then an exact replay of a printed token.

```text
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}'   # exit 1
```

On Windows PowerShell 5.1 the inner quotes need escaping (or use the file form below):

```text
$ python -m blackoutpy check examples/gallery.py:s1_save load --old '{\"a\": 1}' --new '{\"a\": 2}'   # exit 1
```

```text
python -m blackoutpy check examples/gallery.py:s1_save load --old-file old.json --new-file new.json
python -m blackoutpy replay <token> examples/gallery.py:s1_save load --old '{"a": 1}' --new '{"a": 2}'
```

3. The three extras: partial writes, which fsync calls matter, and a failed fsync.

```text
$ python -m blackoutpy check examples/gallery.py:s3_save load --old 1 --new 2 --torn  # exit 1
$ python -m blackoutpy check examples/redundant_fsync.py:save load --old 1 --new 2 --barriers  # exit 0
$ python -m blackoutpy check examples/swallow_eio.py:save load --old 1 --new 2 --fsync-fail each  # exit 1
```

`--materialize DIR` writes each failing disk state and a `TIMELINE.txt` into a new or empty folder.

4. The whole suite, one command:

```text
$ python -m unittest discover -s tests   # exit 0
```

## Try to break it

Exit codes: `0` exhaustive pass, `1` failure found, `2` usage or tool error (no traceback), `3` inconclusive (sampled).
Refused calls exit `2` with a clear message; an in-place saver is simply checked:

```text
$ python -m blackoutpy check hostile/write_outside_root.py:save load --old '{"a": 1}' --new '{"a": 2}'   # exit 2
$ python -m blackoutpy check hostile/mod_subprocess.py:save load --old '{"a": 1}' --new '{"a": 2}'   # exit 2
$ python -m blackoutpy check hostile/lazy_sqlite.py:save load --old 1 --new 2   # exit 2
$ python -m blackoutpy check hostile/in_place_rplus.py:save load --old 1 --new 2   # exit 0
```

The README lists every `hostile/` file. For your own saver, copy `examples/swallow_eio.py` and run it as above.

## Where each scoring area is evidenced

| Area | What to look at | Where |
| --- | --- | --- |
| Functionality | One command, four exit codes (0, 1, 2, 3), no tracebacks | README, `hostile/` |
| Discipline Mastery (Precision) | Hostile cases with exact messages; limits | `hostile/`, `docs/LIMITS.md` |
| | Two enumerators, real-OS comparison, checks that must fail | `docs/VERIFICATION.md` |
| | Blind sets: `python tools/blind_eval.py --out evidence/blind_sets.json` | `blindsets/README.md` |
| Code Quality | Stdlib only, module map, rejected alternatives | `docs/ARCHITECTURE.md`, `DECISIONS.md` |
| | Specification written before the code | `docs/MODEL.md` |
| Innovation | Failed fsync, barrier necessity, torn writes, replay | README, the three extras above |

## Platform notes
- **Windows:** directory sync follows POSIX; NTFS differences are in `evidence/conformance_full_nt.json`.
- **macOS and Linux:** `tools/kill_crosscheck.py` checks real `SIGKILL`;
  POSIX conformance is in `evidence/conformance_full_posix.json`.

## Where to look in the code

- `docs/MODEL.md`: the specification (micro-operations, barriers, worlds, pruning, verdicts).
- `blackoutpy/model.py`, `worlds.py`, `enumerate.py`: rules, worlds, enumeration, pruning.
- `blackoutpy/vfs.py`, `fds.py`, `rawio.py`, `patch.py`: virtual disk and I/O layer.
- `blackoutpy/barriers.py`, `faults.py`, `replay.py`, `shrink.py`, `materialize.py`: the analysis tools.
- `blackoutpy/sweep.py`, `session.py`, `tripwire.py`, `classification.py`: guards around the run.
- `tools/ref_enumerator.py`, `diff_reference.py`, `conformance.py`: second enumerator and real-OS checks.

## What is not claimed

See [What it does not do](README.md#what-it-does-not-do) and the full list in [docs/LIMITS.md](docs/LIMITS.md).
