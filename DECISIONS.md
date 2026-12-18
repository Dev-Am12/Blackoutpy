# Decisions

This file records real judgment calls made while building Blackoutpy, along with the alternatives that were rejected and why. Entries state reasoning, not measured numbers. Changes to the meaning of a rule in `docs/MODEL.md` belong here.

## Template

```markdown
## D-NN: Short title

- **Decision:** what was chosen.
- **Context:** why a choice was needed now.
- **Alternatives rejected:** each alternative considered and why it was not chosen.
- **Consequences:** what follows from the choice, including trade-offs and obligations.
```

## D-01: Standard library only

- **Decision:** Blackoutpy and its tooling depend on the Python standard library alone, enforced by `tools/check_stdlib_only.py` in CI.
- **Context:** The tool needs deterministic file, AST, JSON, hashing, and testing primitives across Windows, macOS, and Linux without fragile installation steps.
- **Alternatives rejected:**
  - Third-party test or CLI frameworks (such as `pytest` or `click`): rejected because they add external dependencies, lockfile churn, and extra failure modes when judges or contributors run the tool on a fresh Python installation.
  - Optional third-party dependencies for extras: rejected because keeping one strict rule enforced by automation is simpler to verify than maintaining a split dependency policy.
- **Consequences:** Every feature, tool, and test must use `sys.stdlib_module_names` modules (plus `blackoutpy` itself). The trade-off is writing small focused helpers instead of pulling in external packages.

## D-02: Require Python 3.11 or newer with a version guard that exits 2

- **Decision:** Support Python 3.11 and newer, and place a version guard at the top of `blackoutpy/__init__.py` written in Python 3.8-parseable syntax that writes a clear message to `sys.stderr` and exits with code 2 on older interpreters.
- **Context:** Blackoutpy relies on standard-library features introduced in Python 3.11, including `sys.stdlib_module_names` (added in 3.10) and modern interpreter behavior covered by the CI matrix. Running on an older Python would otherwise raise obscure syntax or attribute errors instead of a clean usage error.
- **Alternatives rejected:**
  - Supporting Python 3.8 to 3.10: rejected because it widens the compatibility surface and prevents using current standard-library features directly.
  - Letting imports fail naturally with `SyntaxError` or `AttributeError`: rejected because exit code 2 with a clear message naming the running version and minimum requirement avoids confusing tracebacks.
  - Guarding with a runtime check written in 3.11+ syntax: rejected because an older interpreter would fail while parsing the guard itself before printing the message.
- **Consequences:** `blackoutpy/__init__.py` must stay parseable by Python 3.8, which `tests/test_version_guard.py` checks with `ast.parse(..., feature_version=(3, 8))`. Older interpreters exit with code 2 and a one-line message on stderr.

## D-03: Write the specification before code; treat the throwaway cross-check as non-independent

- **Decision:** Author `docs/MODEL.md` before writing production code, and treat the one-time throwaway script used to cross-check `tests/golden_verdicts.json` as non-independent because it was written with the same author's reading of the rules and is not committed to the repository.
- **Context:** A crash-consistency enumerator risks circular validation if the specification is derived from the implementation or if expected results are only checked by code sharing the same assumptions.
- **Alternatives rejected:**
  - Writing the specification after implementing the enumerator: rejected because implementation shortcuts would silently become the spec, hiding bugs.
  - Treating the throwaway script as an independent oracle: rejected because a script sharing the author's interpretation cannot reliably catch misreadings of the rules, and keeping it out of the repository makes it unrepeatable.
  - Committing the throwaway script as the reference implementation: rejected because the independent check needs to be `tools/ref_enumerator.py`, implemented from `docs/MODEL.md` alone without reading production enumerator code.
- **Consequences:** `docs/MODEL.md` is authoritative when code and spec disagree. Any true independence check waits for `tools/ref_enumerator.py` built directly from the specification.
