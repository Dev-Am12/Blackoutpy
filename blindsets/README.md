# Blind sets

Independent saver functions evaluated through `tools/blind_eval.py` and refereed against `tools/ref_enumerator.py`.
The saver files under this directory are unchanged apart from line endings; do not edit them.

## Provenance

- `set1/savers.py`: written by a different model family from the planner, with one shared `load()` function.
- `set2_chatgpt/`: written by ChatGPT (`saver_01.py` through `saver_10.py`).
- `set2_gemini/`: written by Gemini (`saver_01.py` through `saver_10.py`). This set shares a model family with one of
  the coding agents used on this repository.

No author of any set saw this repository.

## Inputs and command

Every saver is checked with:

- `OLD = {"theme": "dark", "volume": 3}`
- `NEW = {"theme": "light", "volume": 7}`

Run both evaluations from the repository root:

```text
python tools/blind_eval.py --out evidence/blind_sets.json
python tools/blind_eval.py --torn --out evidence/blind_sets_torn.json
```

Committed outputs live in `evidence/blind_sets.json` and `evidence/blind_sets_torn.json`. Measured counts are
generated into the `Blind sets` section of `README.md` by `tools/gen_readme_tables.py`.

## How the referee works

For each saver, `tools/blind_eval.py` records the operation log of `save(NEW)` on the state left by `save(OLD)`,
generates every crash image via `tools/ref_enumerator.py`, writes each image into a real temporary directory, and
calls the saver's own `load()` on it. The referee shares no enumeration or verdict code with `blackoutpy.check_saver()`.
Any disagreement causes `tools/blind_eval.py` to exit `1`.

## Limits

- `set1` shares one `load()` function across all its savers.
- Most savers write small JSON payloads, so torn-write failures rarely trigger on those payloads.
- `set1` was first run during the build, so these committed outputs are re-runs on the final code.
- If `tools/ref_enumerator.py` raises `TooManyWorlds` for a saver, that saver is marked `not run: too many worlds`
  rather than guessed.
