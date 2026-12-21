# Evidence

Every file in this directory is produced by a tool in `tools/` and committed unchanged. Nothing here is typed or
edited by hand. Numbers quoted in the documentation come from these files.

## Contents

- [Files](#files)
- [Reading a file](#reading-a-file)
- [Regenerating](#regenerating)

## Files

| File | What it records | Produced by |
| --- | --- | --- |
| `ref_diff_full.json` | Random logs compared between the production and the second enumerator | `python tools/diff_reference.py --full` |
| `conformance_full_nt.json` | Simulator against the real OS on Windows | `python tools/conformance.py --programs 5000 --out evidence/conformance_full_nt.json` |
| `conformance_full_posix.json` | Simulator against the real OS on Linux | `python tools/conformance.py --programs 5000 --out evidence/conformance_full_posix.json` |
| `blind_sets.json` | Blind-set savers checked and refereed (torn off) | `python tools/blind_eval.py --out evidence/blind_sets.json` |
| `blind_sets_torn.json` | Blind-set savers checked and refereed (torn on) | `python tools/blind_eval.py --torn --out evidence/blind_sets_torn.json` |

## Reading a file

Each file records the seed and the Python version it was produced with. In the conformance files, `known_divergences`
counts named, tested differences between the simulator and that operating system, and `unexpected_divergences` must be
empty. In `ref_diff_full.json`, `differences` must be `0`. `python tools/claim_check.py` checks these against the tables
in the README, and `python tools/gen_readme_tables.py --check` checks the generated tables.

## Regenerating

Run the command in the table on the platform named by the file. The output is written as UTF-8 with LF line endings.
A file is committed only from a run with no unexpected divergence.
