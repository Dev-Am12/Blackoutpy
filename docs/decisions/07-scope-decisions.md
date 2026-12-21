# Decisions: Scope decisions

What was deliberately left out or fixed in place, so a reader can see where the boundary of the project sits and why. Part of the [decision index](../../DECISIONS.md).

## Contents

- [D-67: Decline the stretch litmus test (NO-GO)](#d-67-decline-the-stretch-litmus-test-no-go)
- [D-68: Lock the feature cut list to preserve soundness and shipping quality](#d-68-lock-the-feature-cut-list-to-preserve-soundness-and-shipping-quality)
- [D-69: Inject fsync failures as EIO on file barriers with an optional replay key](#d-69-inject-fsync-failures-as-eio-on-file-barriers-with-an-optional-replay-key)
- [D-70: Evaluate barrier necessity per recorded non-failed sync call and redundant pairs](#d-70-evaluate-barrier-necessity-per-recorded-non-failed-sync-call-and-redundant-pairs)
- [D-71: Materialize failing worlds as full trees under atomicity/ and durability/](#d-71-materialize-failing-worlds-as-full-trees-under-atomicity-and-durability)
- [D-72: Cut the speculative patch.py refactor](#d-72-cut-the-speculative-patchpy-refactor)

## D-67: Decline the stretch litmus test (NO-GO)

- **Decision:** Do not build the optional stretch litmus experiment comparing Blackoutpy against real filesystem power-cut tooling inside this release.
- **Context:** Time and portability constraints favour keeping the repository self-contained, standard-library-only, and runnable without kernel tools, virtual machines, or container setup across Windows, macOS, and Linux.
- **Alternatives rejected:**
  - Running an external crash-testing harness or VM-based disk logger: rejected because it requires privileged tooling and non-portable setup that violates the zero-dependency, no-Docker design.
  - Shipping a synthetic substitute labelled as a real power-cut test: rejected because `docs/MODEL.md` section 9 states that real power loss cannot be tested without a virtual machine.
- **Consequences:** Validation relies on the independent reference enumerator (`evidence/ref_diff_full.json`), real-OS conformance (`evidence/conformance_full_nt.json`, `evidence/conformance_full_posix.json`), and POSIX `SIGKILL` process-crash cross-checks (`tools/kill_crosscheck.py`).

## D-68: Lock the feature cut list to preserve soundness and shipping quality

- **Decision:** Defer non-essential scope (including `mmap`, threads, subprocesses, `sqlite3`, hard links, symlinks, extended attributes, directory renames, and recovery-crash enumeration) and keep them explicitly refused or documented as not modelled.
- **Context:** Expanding into unmodelled kernel or concurrency primitives would risk silent approximations and weaken the core soundness guarantees under time pressure.
- **Alternatives rejected:**
  - Partial best-effort shims for unmodelled features: rejected because silent approximation violates the default-deny rule and produces misleading `SAFE` verdicts.
  - Leaving excluded calls undocumented: rejected because judges and users need an explicit boundary between modelled, accepted-not-modelled, and refused behaviour.
- **Consequences:** Every excluded call is refused loudly by `blackoutpy/classification.py` and `blackoutpy/patch.py`, and the README edge-case table stays generated from `hostile/`.

## D-69: Inject fsync failures as EIO on file barriers with an optional replay key

- **Decision:** Model `--fsync-fail` (`fsync_fail` API argument) as `None`, a positive integer `N`, or `"each"`, injecting `OSError(errno.EIO, ...)` on file `fsync`/`fdatasync` calls (never directory barriers), recording `"fail": true` in the operation log so `docs/MODEL.md` section 6 marks covered unforced operations lost, and storing the optional `ff` key in `bp1.` replay tokens only when `fsync_fail` is set.
- **Context:** Applications must handle failed `fsync` calls without assuming a retry flushes previously failed dirty pages. Recording the failure in the existing log schema lets the enumerator and reference oracle stay aligned.
- **Alternatives rejected:**
  - Failing directory barriers with the same counter: rejected because file and directory barrier retries behave differently in the gallery `S9` scenario and user code.
  - Always including `"ff": null` in `bp1.` tokens: rejected because existing tokens generated without `fsync_fail` must stay byte-identical and valid.
- **Consequences:** `S9` reproduces the golden verdicts under `fsync_fail=1`, letting `EIO` escape ends the run without an `ack` and reports an `escaped` note, and existing `bp1.` tokens remain valid.

## D-70: Evaluate barrier necessity per recorded non-failed sync call and redundant pairs

- **Decision:** Analyse barrier necessity in `blackoutpy/barriers.py` over each recorded non-failed `fsync`, `fdatasync`, or `fsyncdir` call (up to the configured cap), classifying each as `LOAD-BEARING` if removing it alone raises any property's verdict rank (`SAFE` < `NO FAILURE FOUND` < `DEPENDS ON FILESYSTEM` < `UNSAFE`), `REDUNDANT ALONE` otherwise, and testing pairs of `REDUNDANT ALONE` calls (up to the pair cap) for `NEEDED TOGETHER`. Keep call sites out of the operation log in a side list on `RecordedRun`.
- **Context:** Users need actionable feedback on which sync calls actually protect their invariants without altering operation-log fingerprints, determinism checks, or `bp1.` replay tokens.
- **Alternatives rejected:**
  - Grouping barriers by file path or call site before removal: rejected because two calls on the same file can play different roles around a rename or intermediate write.
  - Storing source file/line metadata inside the operation log: rejected because line edits would perturb fingerprints and replay tokens.
- **Consequences:** Removing a barrier re-explores the recorded log without rerunning the saver; when no sync call is recorded, the report prints a single explicit line under `barriers:`.

## D-71: Materialize failing worlds as full trees under atomicity/ and durability/

- **Decision:** Implement `--materialize DIR` (`blackoutpy/materialize.py`) to refuse non-empty or non-directory targets, leave `DIR` uncreated when nothing fails, and write each failing property's full virtual tree (not only observed paths) under `DIR/atomicity/` or `DIR/durability/` alongside `TIMELINE.txt`.
- **Context:** Inspecting a failing crash state with ordinary tools requires real files, empty directories, and exact byte contents matching `apply_world()`.
- **Alternatives rejected:**
  - Materializing only `observes` items: rejected because unobserved files and empty directories are part of the real disk state that recovery code may encounter.
  - Overwriting an existing non-empty directory: rejected to prevent accidental data loss.
- **Consequences:** Real loaders can inspect materialized directories directly, unsafe path segments from operation logs are rejected before writing, and passing runs leave the filesystem untouched.

## D-72: Cut the speculative patch.py refactor

- **Decision:** Keep `blackoutpy/patch.py` in its current working structure instead of splitting or rewriting it late in the cycle.
- **Context:** `blackoutpy/patch.py` already passes the default-deny classification checks, conformance suites (`evidence/conformance_full_nt.json`, `evidence/conformance_full_posix.json`), and hostile tests; a large structural refactor without a behaviour change carries regression risk with no user-facing benefit.
- **Alternatives rejected:**
  - Splitting `patch.py` into multiple submodules during final hardening: rejected because moving tightly coupled descriptor, read-trap, and restore hooks risks subtle state-restoration bugs.
  - Leaving the trade-off unrecorded: rejected because the project rules flag large modules and call for documenting the decision.
- **Consequences:** Maintenance risk stays contained while all public interfaces, classification tables, and restoration invariants remain covered by existing tests.
