# AGENTS.md: rules for AI coding agents working on Blackoutpy

This repository is built with AI coding agents working under written rules, as disclosed in the README. These are those rules. They are short on purpose. If a rule and a task prompt conflict, stop and ask before acting.

## 1. What this project is

Blackoutpy is a standard-library-only Python tool. It pretends the power was cut at every moment of a program's file-saving code, enumerates the disk states its stated model allows, runs the user's check on each one, and reports the smallest failing timeline with a replay token. The authoritative specification is `docs/MODEL.md`.

Non-goals: it is not a real-disk or kernel tester; it does not model threads, mmap, subprocesses or sqlite3; it has no third-party dependencies.

## 2. Hard invariants (never break these; if a task seems to require it, stop and ask)

1. **Standard library only.** Python 3.11 or newer. The version guard at the top of `blackoutpy/__init__.py` must stay parseable by old Pythons: no new syntax in it.
2. **Never use `_pyio`.** File objects are built from our own raw class under CPython's C `BufferedReader/Writer/Random` and `TextIOWrapper`. Our `open` must support the `opener=` argument, and the raw object's `.name` must be assignable.
3. **A false SAFE is the worst bug.** `SAFE` may be printed only after an exhaustive search. A sampled search that finds nothing prints `NO FAILURE FOUND in N sampled worlds (not a proof)`. Every verdict path needs a test that can fail.
4. **Default-deny.** Any callable that is not in the classification table is refused at runtime with a message naming it. Never approximate an unsupported call silently. The accepted-but-not-modelled list is fixed, disclosed in every report, and can never touch content, size, names or barriers.
5. **Observation contract.** Pruning is only valid for the declared observation set. Every check and `load` runs under the read trap; a read outside the set, or of a tainted inode, expands the set or exits with code 2 and names the fix. Pruning is off when `recover` is set or `observes` is None.
6. **No real writes during exploration.** The virtual root is a path that does not exist on disk. Real file writes are allowed only in the explicitly exempt code paths (materialize, the real backend, evidence tools).
7. **Determinism.** Seeded randomness only; stable ordering (sort anything derived from sets or dicts before output); no timestamps, absolute paths or process ids in reports.
8. **No `eval`, `exec`, `pickle` or `shell=True` on any input.**
9. **Portability.** Must run on Windows, Linux and macOS. Use `os.path` or `pathlib`; open text files with `encoding='utf-8'` and `newline='\n'` when writing; never depend on `os.linesep` in outputs or expected results.
10. **Exit codes:** 0 no failing world found; 1 a failing world found; 2 tool, workload or usage error. Judge mistakes never produce a traceback.
11. **The spec wins.** If code and `docs/MODEL.md` disagree, the code is wrong unless the task explicitly says to change the spec. Never change the meaning of the model unprompted.
12. **Independence of the reference.** `tools/ref_enumerator.py` is written from `docs/MODEL.md` alone. While writing it, do not read, import or copy from `blackoutpy/enumerate.py` or `blackoutpy/observe.py`. The production enumerator never imports the reference.

## 3. Integrity rules

- All code is written for this repository. Do not copy or adapt code from other projects, snippets, question-and-answer sites, or other crash-testing tools. Do not read other tools' source in order to implement a feature. Standard library documentation is fine.
- No comments, strings or files addressed to reviewers or models; no hidden text; no claim the code does not support. Every README claim must have a command that checks it.
- Do not mention planning documents or any private working file in a committed file.

## 4. How to work on a task

- Do only the step in the task prompt: one behaviour change.
- **Environment.** Run every Python command through the project's virtual environment (`.venv`) and install nothing. Do not run docker or any other container tool. Do not use the network unless the task says so.
- **Red first.** Write or adjust the acceptance test, watch it fail for the right reason, then implement.
- Run the quick tier before reporting: `python -m unittest discover -s tests`. State exactly what you ran and the result. If you could not run something (another OS, another Python), say so.
- **Never weaken, skip, delete or mark as expected-failure a test to make it pass.** If a test is wrong, say why and fix it in a clearly labelled change.
- Touch only the files the task allows. No refactors, renames or improvements outside the task; list them as suggestions instead.
- No TODO or FIXME markers, debug prints, commented-out code or dead code.
- Keep modules small. A function over about 40 lines or a module over about 500 lines is a flag: split it or say why not.
- Error messages name the offending call, path or value, say what is supported, and suggest the nearest alternative.
- Comments explain why, not what. Public functions get a short docstring.
- Tests use `unittest` only, are deterministic (seeded), use no network and no wall clock, and each has a one-line purpose. Hostile cases are files in `hostile/` with their expected messages. Every refusal case has an allowed twin.
- Numbers in documentation come from scripts in `tools/` and committed output in `evidence/`; never type a measured number by hand.
- **DECISIONS.md.** Every task that makes a judgment call (a choice between alternatives, a reading of an ambiguous rule, a deviation from the task text) adds an entry to `DECISIONS.md` in its template format, with the rejected alternatives. If the task made none, the report says `DECISIONS: none needed because ...`.

## 5. Git rules

- One branch: `main`. Pull before editing. Small commits that each pass the quick tier. Commit message: `area: what and why` in the imperative.
- No force-push, no history rewriting, no unmerged branches.
- Commit only when the task says so. Otherwise stage nothing and leave the working tree as it is; either way the report gives a suggested commit title.
- Commit only the files your task changed. No caches, generated junk or large binaries. Evidence files come only from the tool that generates them.
- Text files use LF line endings (see `.gitattributes`).

## 6. When to stop and ask

Stop and report instead of guessing when: the task conflicts with an invariant or with `docs/MODEL.md`; the spec is ambiguous; a user-facing choice is unspecified (CLI flags, verdict wording, defaults, output format, anything a judge will see); a new dependency seems needed; a test cannot pass without being weakened; platform behaviour is unknown; or the same check has failed twice.

## 7. Report format (end of every task)

```text
DONE:            what changed, in plain words
NOT DONE:        anything in the task you did not do, and why
ASSUMPTIONS:     every assumption you made
SURPRISES:       anything unexpected, including things that look like bugs elsewhere
TESTS RUN:       exact command and result, per OS and Python you could run
FILES CHANGED:   list
DECISIONS:       the DECISIONS.md entries you added, or why none were needed
COMMIT TITLE:    suggested commit title (area: what and why, imperative), ready to paste
OPEN QUESTIONS:  anything the reviewer must decide, including every place the specification was ambiguous
```
Keep it honest and short. Mark anything you did not verify as unverified.

## 8. What the reviewer checks

- The quick tier takes under 60 seconds and CI is green on every cell of the matrix.
- Each README claim has a command that checks it, and generated tables match committed evidence.
- Each verdict path has a test that can fail; each refusal has an allowed twin.
- The change matches the task and nothing else.

## 9. Repository map

```text
blackoutpy/   the package (standard library only)
examples/     the saver gallery, re-implemented from scratch
hostile/      one file per hostile case with its expected message
tests/        unittest suite (quick tier)
tools/        conformance, kill cross-check, reference enumerator, mutation, README and claim tools
evidence/     committed outputs of the full-tier runs
docs/MODEL.md the specification
```
