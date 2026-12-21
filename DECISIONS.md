# Decisions

This index lists every real judgment call made while building Blackoutpy, with the alternatives that were rejected and why. The entries are split by area under `docs/decisions/` so that each file stays short. Entries state reasoning, not measured numbers; measured evidence lives in `evidence/`. Changes to the meaning of a rule in `docs/MODEL.md` are recorded here.

## Contents

- [Decisions that shape the project](#decisions-that-shape-the-project)
- [How to read an entry](#how-to-read-an-entry)
- [All decisions by area](#all-decisions-by-area)
  - [Specification and model](#specification-and-model)
  - [The virtual disk](#the-virtual-disk)
  - [Front door, CLI and conformance](#front-door-cli-and-conformance)
  - [Interception and refusal](#interception-and-refusal)
  - [Limits, shrinking, replay and observation](#limits-shrinking-replay-and-observation)
  - [Failure model and documentation checks](#failure-model-and-documentation-checks)
  - [Scope decisions](#scope-decisions)
  - [Hardening](#hardening)

## Decisions that shape the project

| Decision | Why it matters | Entry |
|---|---|---|
| Standard library only, checked in CI | Anyone can run the tool and its tests on a clean install; nothing to trust beyond CPython. | [D-01](docs/decisions/01-spec-and-model.md#d-01-standard-library-only) |
| Specification before code | The rules live in `docs/MODEL.md`; the second, independent enumerator was written from that text. | [D-03](docs/decisions/01-spec-and-model.md#d-03-write-the-specification-before-code-treat-the-throwaway-cross-check-as-non-independent) |
| Both models by default, torn writes opt in | Strict and relaxed ordering run on every check, so a verdict never depends on one reading of the rules. | [D-22](docs/decisions/03-front-door-and-conformance.md#d-22-default-to-both-strict-and-relaxed-with-torn-writes-off) |
| Checks run on a rebuilt disk under interception | The recovery code is judged on the same simulated disk, not on the real one. | [D-24](docs/decisions/03-front-door-and-conformance.md#d-24-run-checks-on-a-rebuilt-vfs-under-interception) |
| Compare the pretend disk with the real operating system | Seeded programs run on both; every difference is either fixed or named as a known divergence. | [D-30](docs/decisions/03-front-door-and-conformance.md#d-30-differential-conformance-compares-per-step-outcomes-and-final-trees-with-platform-aware-exclusions) |
| Default-deny classification of every public callable | A call the tool does not model is refused by name; it is never silently passed to the real disk. | [D-44](docs/decisions/04-interception-and-refusal.md#d-44-default-deny-classification-table-and-fixed-accepted-not-modelled-list) |
| Deterministic shrinker | A failure is reduced to a smallest failing timeline that a person can read. | [D-52](docs/decisions/05-limits-shrinking-replay-observation.md#d-52-deterministic-ddmin-shrinker-tear-point-shortening-cap-behavior-and-torn-cause-template) |
| Observation contract and pruning | Only the states the recovery code can observe are enumerated, with a test that pruning never changes a verdict. | [D-58](docs/decisions/05-limits-shrinking-replay-observation.md#d-58-observation-contract-vfs-readtrap-taint-aware-auto-expansion-and-pruning-in-check_saver) |
| Failed fsync modelled as EIO | `--fsync-fail` shows what a saver does when the kernel reports a failed flush. | [D-60](docs/decisions/06-failure-model-and-documentation-checks.md#d-60-file-fsync-eio-injection-escaped-fault-handling-optional-replay-ff-key-and-s9-corpus) |
| Barrier necessity without re-running save | `--barriers` ranks each fsync as load-bearing, redundant alone, or needed together. | [D-61](docs/decisions/06-failure-model-and-documentation-checks.md#d-61-side-list-barrier-call-sites-and-barrier-necessity-ranking-without-re-running-save) |

## How to read an entry

Every entry has four parts: the decision, the context that forced a choice, the alternatives rejected with a reason for each, and the consequences, including trade-offs.

```markdown
## D-NN: Short title

- **Decision:** what was chosen.
- **Context:** why a choice was needed now.
- **Alternatives rejected:** each alternative considered and why it was not chosen.
- **Consequences:** what follows from the choice, including trade-offs and obligations.
```

## All decisions by area

### Specification and model

File: [`docs/decisions/01-spec-and-model.md`](docs/decisions/01-spec-and-model.md)

| Id | Title |
|---|---|
| [D-01](docs/decisions/01-spec-and-model.md#d-01-standard-library-only) | Standard library only |
| [D-02](docs/decisions/01-spec-and-model.md#d-02-require-python-311-or-newer-with-a-version-guard-that-exits-2) | Require Python 3.11 or newer with a version guard that exits 2 |
| [D-03](docs/decisions/01-spec-and-model.md#d-03-write-the-specification-before-code-treat-the-throwaway-cross-check-as-non-independent) | Write the specification before code; treat the throwaway cross-check as non-independent |
| [D-04](docs/decisions/01-spec-and-model.md#d-04-combine-torn-verdicts-using-m86-s6-reads-depends-on-filesystem-with-torn-on) | Combine torn verdicts using M8.6 (S6 reads DEPENDS ON FILESYSTEM with torn on) |
| [D-05](docs/decisions/01-spec-and-model.md#d-05-reject-malformed-logs-strictly-in-the-tool-while-allowing-a-lenient-reference-m317) | Reject malformed logs strictly in the tool while allowing a lenient reference (M3.17) |
| [D-06](docs/decisions/01-spec-and-model.md#d-06-compare-world-counts-against-the-exhaustive-threshold-after-pruning-m73) | Compare world counts against the exhaustive threshold after pruning (M7.3) |
| [D-07](docs/decisions/01-spec-and-model.md#d-07-apply-micro-operations-in-emission-order-and-canonicalise-worldchoices) | Apply micro-operations in emission order and canonicalise World.choices |
| [D-08](docs/decisions/01-spec-and-model.md#d-08-two-profile-differential-generator-and-emission-order-control) | Two-profile differential generator and emission-order control |
| [D-09](docs/decisions/01-spec-and-model.md#d-09-allow-first-party-imports-in-toolscheck_stdlib_onlypy) | Allow first-party imports in tools/check_stdlib_only.py |

### The virtual disk

File: [`docs/decisions/02-virtual-disk.md`](docs/decisions/02-virtual-disk.md)

| Id | Title |
|---|---|
| [D-10](docs/decisions/02-virtual-disk.md#d-10-keep-vfs-volatile-only-with-an-integrated-operation-log-recorder) | Keep Vfs volatile-only with an integrated operation-log recorder |
| [D-11](docs/decisions/02-virtual-disk.md#d-11-vfs-recording-rules-for-empty-writes-truncate-failed-calls-and-failtrue-barriers) | Vfs recording rules for empty writes, truncate, failed calls, and fail=True barriers |
| [D-12](docs/decisions/02-virtual-disk.md#d-12-use-a-fixed-virtual_buffer_size--8192) | Use a fixed VIRTUAL_BUFFER_SIZE = 8192 |
| [D-13](docs/decisions/02-virtual-disk.md#d-13-allocate-simulated-descriptors-lowest-free-starting-at-230) | Allocate simulated descriptors lowest-free starting at 2**30 |
| [D-14](docs/decisions/02-virtual-disk.md#d-14-preserve-locale-default-text-encoding-via-iotext_encoding) | Preserve locale default text encoding via io.text_encoding |
| [D-15](docs/decisions/02-virtual-disk.md#d-15-refuse-durability-altering-and-unknown-open-flags-ignore-harmless-ones) | Refuse durability-altering and unknown open flags; ignore harmless ones |
| [D-16](docs/decisions/02-virtual-disk.md#d-16-use-a-nonexistent-virtual-root-checked-before-patching) | Use a nonexistent virtual root checked before patching |
| [D-17](docs/decisions/02-virtual-disk.md#d-17-case-sensitive-posix-style-model-paths-with-windows-aware-root-prefix-matching) | Case-sensitive POSIX-style model paths with Windows-aware root prefix matching |
| [D-18](docs/decisions/02-virtual-disk.md#d-18-record-only-successful-calls-and-refuse-unmodelled-calls-loudly) | Record only successful calls and refuse unmodelled calls loudly |
| [D-19](docs/decisions/02-virtual-disk.md#d-19-allow-directory-descriptors-on-every-platform-including-windows) | Allow directory descriptors on every platform, including Windows |
| [D-20](docs/decisions/02-virtual-disk.md#d-20-refused-open-flags-match-by-full-bit-containment-and-name-every-alias) | Refused open flags match by full bit containment and name every alias |
| [D-21](docs/decisions/02-virtual-disk.md#d-21-buffer-chunking-follows-the-interpreters-own-c-classes-and-tests-measure-it-live) | Buffer chunking follows the interpreter's own C classes, and tests measure it live |

### Front door, CLI and conformance

File: [`docs/decisions/03-front-door-and-conformance.md`](docs/decisions/03-front-door-and-conformance.md)

| Id | Title |
|---|---|
| [D-22](docs/decisions/03-front-door-and-conformance.md#d-22-default-to-both-strict-and-relaxed-with-torn-writes-off) | Default to both strict and relaxed with torn writes off |
| [D-23](docs/decisions/03-front-door-and-conformance.md#d-23-use-full-tree-observation-without-pruning-in-the-front-door) | Use full-tree observation without pruning in the front door |
| [D-24](docs/decisions/03-front-door-and-conformance.md#d-24-run-checks-on-a-rebuilt-vfs-under-interception) | Run checks on a rebuilt Vfs under interception |
| [D-25](docs/decisions/03-front-door-and-conformance.md#d-25-derive-check_savers-starting-durable-state-by-running-savepath-old) | Derive check_saver's starting durable state by running save(path, old) |
| [D-26](docs/decisions/03-front-door-and-conformance.md#d-26-classify-s1s-earliest-cut-after-truncate-under-cause-c) | Classify S1's earliest cut after truncate under Cause C |
| [D-27](docs/decisions/03-front-door-and-conformance.md#d-27-cli-subcommands-exit-codes-and-clean-error-reporting) | CLI subcommands, exit codes, and clean error reporting |
| [D-28](docs/decisions/03-front-door-and-conformance.md#d-28-load-user-files-via-private-module-names-and-resolve-gallerygolden-relative-to-the-package) | Load user files via private module names and resolve gallery/golden relative to the package |
| [D-29](docs/decisions/03-front-door-and-conformance.md#d-29-reconfigure-stdoutstderr-to-utf-8-with-errorsreplace-at-cli-start) | Reconfigure stdout/stderr to UTF-8 with errors="replace" at CLI start |
| [D-30](docs/decisions/03-front-door-and-conformance.md#d-30-differential-conformance-compares-per-step-outcomes-and-final-trees-with-platform-aware-exclusions) | Differential conformance compares per-step outcomes and final trees with platform-aware exclusions |
| [D-31](docs/decisions/03-front-door-and-conformance.md#d-31-record-three-windows-crt-quirks-as-platform-scoped-known_divergences) | Record three Windows CRT quirks as platform-scoped KNOWN_DIVERGENCES |
| [D-32](docs/decisions/03-front-door-and-conformance.md#d-32-raise-iounsupportedoperation-on-unbuffered-virtualraw-access-mode-mismatches) | Raise io.UnsupportedOperation on unbuffered VirtualRaw access-mode mismatches |
| [D-33](docs/decisions/03-front-door-and-conformance.md#d-33-executable-documentation-commands-in-readmemd-and-judgesmd) | Executable documentation commands in README.md and JUDGES.md |
| [D-34](docs/decisions/03-front-door-and-conformance.md#d-34-directory-descriptors-follow-posix-for-write-and-are-refused-for-lseek) | Directory descriptors follow POSIX for write and are refused for lseek |
| [D-35](docs/decisions/03-front-door-and-conformance.md#d-35-model-read-only-observation-calls-and-osmakedirs-directly-against-volatile-vfs-state) | Model read-only observation calls and os.makedirs directly against volatile Vfs state |
| [D-36](docs/decisions/03-front-door-and-conformance.md#d-36-read-fakefds_get-for-osfstat-and-keep-conformance-stat_sizemakedirs-constrained) | Read FakeFds._get for os.fstat and keep conformance stat_size/makedirs constrained |
| [D-37](docs/decisions/03-front-door-and-conformance.md#d-37-zero-byte-writes-never-move-a-descriptors-position) | Zero-byte writes never move a descriptor's position |
| [D-38](docs/decisions/03-front-door-and-conformance.md#d-38-disclose-unintercepted-direct-constructors-in-judgesmd-and-readmemd) | Disclose unintercepted direct constructors in JUDGES.md and README.md |

### Interception and refusal

File: [`docs/decisions/04-interception-and-refusal.md`](docs/decisions/04-interception-and-refusal.md)

| Id | Title |
|---|---|
| [D-39](docs/decisions/04-interception-and-refusal.md#d-39-record-deliberate-tool-errors-per-session-so-swallowed-refusals-fail-loudly) | Record deliberate tool errors per session so swallowed refusals fail loudly |
| [D-40](docs/decisions/04-interception-and-refusal.md#d-40-model-ostruncate-osftruncate-and-posix-ospreadospwrite) | Model os.truncate, os.ftruncate, and POSIX os.pread/os.pwrite |
| [D-41](docs/decisions/04-interception-and-refusal.md#d-41-refuse-ospwrite-on-append-descriptors-and-order-ftruncate-errors-by-access-mode) | Refuse os.pwrite on append descriptors and order ftruncate errors by access mode |
| [D-42](docs/decisions/04-interception-and-refusal.md#d-42-deterministic-tempfile-redirection-lazy-roottmp-and-pathlib-touchresolve-behavior) | Deterministic tempfile redirection, lazy <root>/tmp, and pathlib touch/resolve behavior |
| [D-43](docs/decisions/04-interception-and-refusal.md#d-43-model-osscandir-as-a-sorted-volatile-snapshot-and-keep-osfwalk-refused) | Model os.scandir as a sorted volatile snapshot and keep os.fwalk refused |
| [D-44](docs/decisions/04-interception-and-refusal.md#d-44-default-deny-classification-table-and-fixed-accepted-not-modelled-list) | Default-deny classification table and fixed ACCEPTED, NOT MODELLED list |
| [D-45](docs/decisions/04-interception-and-refusal.md#d-45-scoped-one-level-alias-sweep-lazy-audit-hook-tripwire-bytecode-guard-and-vfs-caps) | Scoped one-level alias sweep, lazy audit-hook tripwire, bytecode guard, and Vfs caps |
| [D-46](docs/decisions/04-interception-and-refusal.md#d-46-rebind-osscandir-captured-in-glob-and-pathlib-classes-and-classify-the-names-found-by-ci) | Rebind os.scandir captured in glob and pathlib classes, and classify the names found by CI |
| [D-47](docs/decisions/04-interception-and-refusal.md#d-47-honest-enosysenotsup-fallbacks-for-shutil-copyfile2-bypass-and-module_refusals) | Honest ENOSYS/ENOTSUP fallbacks for shutil, CopyFile2 bypass, and MODULE_REFUSALS |
| [D-48](docs/decisions/04-interception-and-refusal.md#d-48-one-line-cli-parse-errors-powershell-json-file-inputs-sysmodules-registration-and-hostile-docstring-shape) | One-line CLI parse errors, PowerShell JSON file inputs, sys.modules registration, and hostile docstring shape |

### Limits, shrinking, replay and observation

File: [`docs/decisions/05-limits-shrinking-replay-observation.md`](docs/decisions/05-limits-shrinking-replay-observation.md)

| Id | Title |
|---|---|
| [D-49](docs/decisions/05-limits-shrinking-replay-observation.md#d-49-watchdog-wall-clock-limits-via-pythreadstate_setasyncexc-and-generated-hostile-table) | Watchdog wall-clock limits via PyThreadState_SetAsyncExc and generated hostile table |
| [D-50](docs/decisions/05-limits-shrinking-replay-observation.md#d-50-built-in-check-factories-and-explore-accepting-a-dict-of-named-checks) | Built-in check factories and explore() accepting a dict of named checks |
| [D-51](docs/decisions/05-limits-shrinking-replay-observation.md#d-51-keep-demo-at-s1s5-extend-corpus-to-s1s8-with-torn-columns-and-add-multi-sector-torn-hint) | Keep demo at S1–S5, extend corpus to S1–S8 with torn columns, and add multi-sector torn hint |
| [D-52](docs/decisions/05-limits-shrinking-replay-observation.md#d-52-deterministic-ddmin-shrinker-tear-point-shortening-cap-behavior-and-torn-cause-template) | Deterministic ddmin shrinker, tear-point shortening, cap behavior, and torn cause template |
| [D-53](docs/decisions/05-limits-shrinking-replay-observation.md#d-53-answer-enotsup-from-posix_fcopyfile-so-macos-shutilcopyfile-falls-back-to-read-and-write) | Answer ENOTSUP from posix._fcopyfile so macOS shutil.copyfile falls back to read and write |
| [D-54](docs/decisions/05-limits-shrinking-replay-observation.md#d-54-stub-chflags-and-lchflags-with-enotsup-make-windows-root-mapping-independent-of-isabs-audit-shutils-source) | Stub chflags and lchflags with ENOTSUP, make Windows root mapping independent of isabs, audit shutil's source |
| [D-55](docs/decisions/05-limits-shrinking-replay-observation.md#d-55-session-scoped-determinism-shims-for-time-random-secrets-uuid4-urandom-and-getpid) | Session-scoped determinism shims for time, random, secrets, uuid4, urandom, and getpid |
| [D-56](docs/decisions/05-limits-shrinking-replay-observation.md#d-56-replay-command-unchanged-bp1-token-format-and-seed-forwarding-from-saver) | Replay command, unchanged bp1 token format, and seed forwarding from saver |
| [D-57](docs/decisions/05-limits-shrinking-replay-observation.md#d-57-posix-real-sigkill-cross-check-tool-using-a-rawiobase-wrapper-and-unbuffered-pipe-handshake) | POSIX real-SIGKILL cross-check tool using a RawIOBase wrapper and unbuffered pipe handshake |
| [D-58](docs/decisions/05-limits-shrinking-replay-observation.md#d-58-observation-contract-vfs-readtrap-taint-aware-auto-expansion-and-pruning-in-check_saver) | Observation contract, Vfs ReadTrap, taint-aware auto-expansion, and pruning in check_saver |

### Failure model and documentation checks

File: [`docs/decisions/06-failure-model-and-documentation-checks.md`](docs/decisions/06-failure-model-and-documentation-checks.md)

| Id | Title |
|---|---|
| [D-59](docs/decisions/06-failure-model-and-documentation-checks.md#d-59-refusing-equal-oldnew-shared-relative-path-error-helper-explore-seed-forwarding-and-test-speedups) | Refusing equal old/new, shared relative-path error helper, explore seed forwarding, and test speedups |
| [D-60](docs/decisions/06-failure-model-and-documentation-checks.md#d-60-file-fsync-eio-injection-escaped-fault-handling-optional-replay-ff-key-and-s9-corpus) | File fsync EIO injection, escaped fault handling, optional replay ff key, and S9 corpus |
| [D-61](docs/decisions/06-failure-model-and-documentation-checks.md#d-61-side-list-barrier-call-sites-and-barrier-necessity-ranking-without-re-running-save) | Side-list barrier call sites and barrier-necessity ranking without re-running save |
| [D-62](docs/decisions/06-failure-model-and-documentation-checks.md#d-62-materializing-full-persisted-trees-of-failing-worlds-to-an-empty-or-new-directory) | Materializing full persisted trees of failing worlds to an empty or new directory |
| [D-63](docs/decisions/06-failure-model-and-documentation-checks.md#d-63-killing-the-non-atomic-rename-mutant-via-srcdst-observation-alongside-s1s9) | Killing the non-atomic rename mutant via src+dst observation alongside S1..S9 |
| [D-64](docs/decisions/06-failure-model-and-documentation-checks.md#d-64-nested-conformance-generator-windows-file-onto-dir-divergences-and-scandir-step-index-fix) | Nested conformance generator, Windows file-onto-dir divergences, and scandir step-index fix |
| [D-65](docs/decisions/06-failure-model-and-documentation-checks.md#d-65-g2-fix-package-osfsync-file-objects-replay-candidate-cap-empty-barriers-line---order-help-accepted-osumask) | G2 fix package (os.fsync file objects, replay candidate cap, empty barriers line, --order help, accepted os.umask) |
| [D-66](docs/decisions/06-failure-model-and-documentation-checks.md#d-66-readme-truth-pass-generated-contrast-and-gallery-tables-and-backticked-path-check) | README truth pass, generated contrast and gallery tables, and backticked-path check |
| [D-73](docs/decisions/06-failure-model-and-documentation-checks.md#d-73-shared-claim_check-parser-single-source-forbidden-list-and-unweakened-docclaim-tests) | Shared claim_check parser, single-source forbidden list, and unweakened doc/claim tests |
| [D-74](docs/decisions/06-failure-model-and-documentation-checks.md#d-74-code-shape-test-covers-saverpy-barrierspy-and-materializepy) | Code-shape test covers saver.py, barriers.py, and materialize.py |

### Scope decisions

File: [`docs/decisions/07-scope-decisions.md`](docs/decisions/07-scope-decisions.md)

| Id | Title |
|---|---|
| [D-67](docs/decisions/07-scope-decisions.md#d-67-decline-the-stretch-litmus-test-no-go) | Decline the stretch litmus test (NO-GO) |
| [D-68](docs/decisions/07-scope-decisions.md#d-68-lock-the-feature-cut-list-to-preserve-soundness-and-shipping-quality) | Lock the feature cut list to preserve soundness and shipping quality |
| [D-69](docs/decisions/07-scope-decisions.md#d-69-inject-fsync-failures-as-eio-on-file-barriers-with-an-optional-replay-key) | Inject fsync failures as EIO on file barriers with an optional replay key |
| [D-70](docs/decisions/07-scope-decisions.md#d-70-evaluate-barrier-necessity-per-recorded-non-failed-sync-call-and-redundant-pairs) | Evaluate barrier necessity per recorded non-failed sync call and redundant pairs |
| [D-71](docs/decisions/07-scope-decisions.md#d-71-materialize-failing-worlds-as-full-trees-under-atomicity-and-durability) | Materialize failing worlds as full trees under atomicity/ and durability/ |
| [D-72](docs/decisions/07-scope-decisions.md#d-72-cut-the-speculative-patchpy-refactor) | Cut the speculative patch.py refactor |

### Hardening

File: [`docs/decisions/08-hardening.md`](docs/decisions/08-hardening.md)

| Id | Title |
|---|---|
| [D-75](docs/decisions/08-hardening.md#d-75-preload-refused-modules-and-guard-them-with-the-audit-hook) | Preload refused modules and guard them with the audit hook |
| [D-76](docs/decisions/08-hardening.md#d-76-build-the-old-state-for-in-place-savers-by-retrying-from-an-empty-file) | Build the old state for in-place savers by retrying from an empty file |
| [D-77](docs/decisions/08-hardening.md#d-77-record-tear-points-only-for-large-torn-worlds-materialize-with-fsync-fail) | Record tear points only for large torn worlds; materialize with fsync-fail |
| [D-78](docs/decisions/08-hardening.md#d-78-escape-user-text-bound-echoed-values-handle-interrupts-and-closed-pipes) | Escape user text, bound echoed values, handle interrupts and closed pipes |
| [D-79](docs/decisions/08-hardening.md#d-79-one-timeout-injection-then-a-hard-exit-on-the-command-line-only) | One timeout injection, then a hard exit on the command line only |
| [D-80](docs/decisions/08-hardening.md#d-80-generate-the-measured-evidence-table-and-pin-quoted-output) | Generate the measured-evidence table and pin quoted output |
| [D-81](docs/decisions/08-hardening.md#d-81-machine-readable---json-output-for-check-and-replay) | Machine-readable `--json` output for check and replay |
| [D-82](docs/decisions/08-hardening.md#d-82-repeatable---setup-file-namepath-places-initial-files-under-data-before-saveold) | Repeatable `--setup-file NAME=PATH` for initial files |
| [D-83](docs/decisions/08-hardening.md#d-83-emit-self-contained-unittest-regression-files-with---emit-test) | Emit self-contained unittest regression files with `--emit-test` |
| [D-84](docs/decisions/08-hardening.md#d-84-share-the-documented-command-cache-in-claim_check-and-test-windows-shell-quoting-in-ci) | Share `claim_check` command cache and check Windows shell quoting in CI |
| [D-85](docs/decisions/08-hardening.md#d-85-split-patchpy-and-clipy-under-500-lines-and-replace-private-vfsfakefds-accesses) | Split `patch.py`/`cli.py` under 500 lines and add public `Vfs`/`FakeFds` helpers |
| [D-86](docs/decisions/08-hardening.md#d-86-raise-posix-style-oserror-or-named-refusals-on-virtual-root-and-opendirectory) | Raise POSIX-style errors on virtual root and `open(dir)` |
| [D-87](docs/decisions/08-hardening.md#d-87-an-emitted-test-must-run-wherever-the-check-ran) | An emitted test carries setup files and is refused early across drives |
| [D-88](docs/decisions/08-hardening.md#d-88-fix-strict-shrink-monotonicity-readtrap-inode-mismatch-and-wrapped-fsync-eio) | Fix strict shrink scan, ReadTrap inode mismatch, and wrapped fsync EIO |
| [D-89](docs/decisions/08-hardening.md#d-89-small-input-output-timeout-and-tripwire-guards) | Small guards for barriers, setup-file caps, replay, sleep timeout, mmap, and read modes |
| [D-90](docs/decisions/08-hardening.md#d-90-always-emit-tears-for-torn-replay-worlds-and-preserve-best-shrink-result-at-cap) | Emit `tears` on torn worlds, keep best shrink at cap, and answer `os.path.*` for virtual fds |
| [D-91](docs/decisions/08-hardening.md#d-91-align-emit-test-wording-regular-file-setup-checks-and-api-size-caps) | Align emit-test wording, regular-file setup checks, and API size caps |
| [D-92](docs/decisions/08-hardening.md#d-92-reject-excessively-nested-cli-json-before-calling-jsonloads) | Reject excessively nested CLI JSON before calling `json.loads()` |
| [D-93](docs/decisions/08-hardening.md#d-93-exit-code-3-for-inconclusive-sampled-runs-and-clireplayemit-hardening) | Exit code `3` for inconclusive sampled runs and CLI/replay/emit hardening |
