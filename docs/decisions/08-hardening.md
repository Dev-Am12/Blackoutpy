# Hardening decisions

Judgment calls from the last hardening pass. Back to the [index](../../DECISIONS.md).

## D-75: Preload refused modules and guard them with the audit hook

- **Decision:** Import the top-level module of every `MODULE_REFUSALS` key once when `session.py` is imported, and refuse the `sqlite3.connect` and `subprocess.Popen` audit events with the same message text.
- **Context:** Stubs were installed only for modules already imported, so `import sqlite3` inside `save()` created a real database on the first recording run.
- **Alternatives rejected:**
  - Importing inside `activate()` or `patch.install()`: the determinism shims are active by then, and modules capture shimmed functions.
  - Preloading alone: `import _sqlite3` goes around the stub.
- **Consequences:** Lazy imports are refused on the first run with the named message.

## D-76: Build the old state for in-place savers by retrying from an empty file

- **Decision:** If `save(old)` raises `FileNotFoundError` on the empty disk, retry once from an empty `data/state.json`, call `save(old)` twice, and print a `setup:` line. `replay` shares the same code.
- **Context:** Savers that open with `r+b` or rename the old file first could not be checked at all.
- **Alternatives rejected:**
  - A `--setup-file` option: a first-time user would have to discover it.
  - Calling `save(old)` once: a saver that renames to `.bak` first would leave the empty placeholder there.
- **Consequences:** Savers that work on an empty disk behave exactly as before. A saver that needs real earlier content exits 2 and says so.

## D-77: Record tear points only for large torn worlds; materialize with fsync-fail

- **Decision:** A replay token gets a `tears` key only when the search without it would exceed the candidate cap. `--fsync-fail each` uses the same report finalization as a normal run.
- **Context:** `check` could print a token that `replay` rejected, and `--fsync-fail each --materialize` wrote nothing.
- **Alternatives rejected:**
  - Always writing `tears`: existing tokens would change.
  - Raising the cap: the search grows exponentially.
- **Consequences:** Existing tokens are byte-identical.

## D-78: Escape user text, bound echoed values, handle interrupts and closed pipes

- **Decision:** Escape everything outside printable ASCII in reports and error lines, shorten the old value on the `scenario:` line, exit 130 on Ctrl-C and exit quietly when stdout is closed.
- **Context:** An exception message containing newlines could imitate a verdict line.
- **Alternatives rejected:**
  - `repr()` for escaping: it doubles backslashes and adds quotes.
- **Consequences:** Ordinary ASCII reports are unchanged.

## D-79: One timeout injection, then a hard exit on the command line only

- **Decision:** The watchdog raises `TimeLimitError` in the checked code once. If the block is still running after a grace period, the command line tool writes one line and ends the process with exit 2. Library callers are never killed.
- **Context:** A loop with a bare `except:` caught the single timeout and ran forever.
- **Alternatives rejected:**
  - Raising the error repeatedly: it could interrupt the watchdog's own cleanup, and where it landed differed between Python versions.
  - Hard exit for library callers: `check_saver()` must not end its host process.
- **Consequences:** A library caller cannot stop code that swallows the timeout and loops.

## D-80: Generate the measured-evidence table and pin quoted output

- **Decision:** `tools/gen_readme_tables.py` renders the stats table from the tests, hostile files, golden file, evidence files and CI workflow; a test checks the README's quoted report lines against real output.
- **Context:** Hand-typed numbers went stale as soon as tests were added.
- **Alternatives rejected:**
  - Running the suite to count tests: slow and recursive; counting `test*` methods with `ast` is enough.
- **Consequences:** Adding a test or hostile case requires `gen_readme_tables.py --write`.

## D-81: Machine-readable --json output for check and replay

- **Decision:** Add `blackoutpy/jsonout.py` and a `--json` flag on `check` and `replay` that writes one sorted-key, ASCII JSON object with schema version `1` and one trailing newline on stdout (and the same content to `--out`). On errors (including argument-parsing errors), keep the existing stderr line and also write `{"error": ..., "exit_code": ..., "schema": 1}` to stdout. Leave non-`--json` output unchanged.
- **Context:** CI jobs needed to read verdicts, failure details, and replay tokens without scraping prose reports.
- **Alternatives rejected:**
  - Changing the default output to JSON: rejected because human judges read the text report directly.
  - Emitting JSON errors only on stderr: rejected because CI consumers parse stdout with a single schema regardless of exit status.
  - Embedding JSON formatting directly inside `blackoutpy/cli.py`: rejected to keep CLI orchestration separate from serialization and avoid growing `cli.py`.
- **Consequences:** CI consumers get a stable ASCII JSON contract across success, failure, and error paths, while human text output remains byte-identical.
