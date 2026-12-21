# Blackoutpy persistence model

This document is the specification. If the code and this document disagree, the code is wrong. A change to the meaning of a rule here is a decision and is recorded in `DECISIONS.md`.

Rules carry ids (`M3.4` and so on) so tests, reviews and the reference enumerator can point at them.

Provenance: this model was written by the author together with an AI assistant at the start of the event window, before any code existed. The gallery verdicts in `tests/golden_verdicts.json` were cross-checked once with a throwaway brute-force script that is not part of this repository. That script shares the author's reading of the rules, so it is not an independent oracle; the independent check is `tools/ref_enumerator.py`, which is written from this document alone.

## Contents

- [1. Scope and non-goals](#1-scope-and-non-goals)
- [2. Definitions](#2-definitions)
- [3. Operation log and micro-operations](#3-operation-log-and-micro-operations)
  - [3.1 Format](#31-format)
  - [3.2 Calls](#32-calls)
  - [3.3 Micro-operations](#33-micro-operations)
  - [3.4 Translation rules](#34-translation-rules)
  - [3.5 Applying micro-operations](#35-applying-micro-operations)
  - [3.6 Observation](#36-observation)
- [4. Barriers](#4-barriers)
- [5. Worlds](#5-worlds)
  - [5.1 Strict](#51-strict)
  - [5.2 Relaxed](#52-relaxed)
  - [5.3 Torn (option; applies on top of either model)](#53-torn-option-applies-on-top-of-either-model)
  - [5.4 Worked example (naive rename, no fsync)](#54-worked-example-naive-rename-no-fsync)
- [6. fsync failure](#6-fsync-failure)
- [7. Enumeration](#7-enumeration)
  - [7.1 What is enumerated](#71-what-is-enumerated)
  - [7.2 Exhaustive and sampled](#72-exhaustive-and-sampled)
  - [7.3 Reporting a failing world](#73-reporting-a-failing-world)
  - [7.4 Pruning](#74-pruning)
  - [7.5 Observation contract](#75-observation-contract)
- [8. Verdicts](#8-verdicts)
  - [8.1 Properties and checkers](#81-properties-and-checkers)
  - [8.2 Tri-state verdicts](#82-tri-state-verdicts)
  - [8.3 Gallery checkers (used by `tests/golden_verdicts.json`)](#83-gallery-checkers-used-by-testsgolden_verdictsjson)
  - [8.4 Gallery summary](#84-gallery-summary)
- [9. Platform notes](#9-platform-notes)
- [10. What is not modelled](#10-what-is-not-modelled)
- [11. Sources](#11-sources)
- [12. Changelog](#12-changelog)

## Reading guide

Read sections 2 to 5 first; they are the whole model in about two pages.

1. The program's calls are recorded as an **operation log** (section 3).
2. Each call becomes **micro-operations**: `W` (data write), `S` (size change), `L` (link a name) and `U` (unlink a name), section 3.3.
3. A **barrier** (`fsync`, `fdatasync`, a directory `fsync`) forces the micro-operations it covers to be durable (section 4). A file barrier never covers a name, and a directory barrier never covers data.
4. For every **crash point** the model lists the possible **worlds**: the durable states the disk may be left in (section 5). Strict keeps program order; relaxed allows any subset; the torn option splits large writes at 512-byte boundaries.
5. A **check** (the user's recovery code) is run on each world and the result is combined into the verdicts of section 8.

Worked example: section 5.4.

## 1. Scope and non-goals

Blackoutpy answers one question about a program's file-saving code: if the power were cut at any moment, which states may the disk be left in, and does the user's check accept all of them?

The model is an abstraction of POSIX file semantics. It is not a real disk, a kernel or a filesystem. Real ext4 in ordered mode is stronger than the `relaxed` model below; `DEPENDS ON FILESYSTEM` means POSIX does not promise the property, not that a particular filesystem fails it. Section 10 lists what is not modelled.

## 2. Definitions

- **Regular file, directory.** The model has regular files (inodes with bytes) and directories (tables of names).
- **Volatile state.** What the running program sees: every operation so far has taken effect.
- **Durable state.** What is on disk. It starts as the **durable base** given by the setup. A crash leaves the durable base plus some set of **persisted** micro-operations (section 5).
- **Operation log.** The ordered list of calls the program made (section 3).
- **Crash point `k`.** The power is cut after the first `k` calls completed, for `k = 0 .. N` where `N` is the number of calls. Every call boundary is a crash point, including boundaries around `ack` and barrier calls.
- **World.** One possible durable state at a crash point: the durable base with a set of micro-operations applied.
- **`ack`.** A marker call `{"call": "ack", "token": T}` meaning the program now believes the data is durable. `acked(k)` is the set of tokens of `ack` calls with index below `k`.
- **Observation set `O`.** The list of things a check may look at (section 3.6). The **observed image** of a world is what those things contain in that world.
- **Atomic group.** Micro-operations that persist all together or not at all (section 3.4).
- **Forced, lost.** A micro-operation is **forced** when a successful barrier made it durable, and **lost** when a failed `fsync` made it permanently non-persistable (sections 4 and 6).
- **Tainted inode.** An inode that had at least one data or size micro-operation pruned at the current crash point (section 7.4).

## 3. Operation log and micro-operations

### 3.1 Format

An operation log is a JSON object:

```json
{
  "setup": {"dirs": ["d"], "files": {"d/settings": {"hex": "4f4c44"}}},
  "calls": [
    {"call": "create", "path": "d/tmp", "inode": 2},
    {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "4e4557"}},
    {"call": "fsync", "inode": 2},
    {"call": "rename", "src": "d/tmp", "dst": "d/settings"},
    {"call": "fsyncdir", "path": "d"},
    {"call": "ack", "token": "new"}
  ]
}
```

- **M3.1** Paths are relative to the root, use `/` as separator, have no leading or trailing `/`, and contain no `.` or `..` components. The root directory has the path `""`. The directory part of `a/b/c` is `a/b`; the name is `c`. The directory part of `c` is `""`.
- **M3.2** Binary data is `{"hex": "..."}` (lowercase or uppercase hex, even length, possibly empty).
- **M3.3** `setup.dirs` lists directories that exist durably, every parent before its children. `setup.files` maps paths to contents that exist durably. Every file's directory must be `""` or listed. Setup files get inode ids `1, 2, 3, ...` in ascending order of path (code-point order of the path string). `create` calls must use ids larger than the number of setup files and not used before.
- **M3.17** `setup` and `calls` must both be present; `setup` holds `dirs` and `files`, each of which may be empty. Unknown keys are an input error in every object of the log: the top level, `setup`, each entry of `setup.files` values and each call object, including `data` objects. An operation log that breaks any rule of this section is an **input error**: implementations reject it with a message that names the call index for a call-level error, and names the offending key path (for example `setup.files` or `calls[3].data`) for a top-level or setup error. (The reference enumerator is allowed to be lenient on malformed input; the diff harness only feeds it well-formed operation-log files.)
- **M3.18** The root path `""` is valid only as the path of `fsyncdir` and in a listing item. It is never a file path, never listed in `setup.dirs`, and never the path of `create`, `mkdir`, `unlink`, `rmdir` or either path of `rename`.
- **M3.19** The parent directory of every path that is created, made or renamed to must exist in the volatile state. `fsyncdir` takes the root or an existing directory.
- **M3.20** `write` and `truncate` are legal on an inode whose last name was removed. `ack` tokens are non-empty strings: any string of at least one character, whitespace included, is accepted. `fail` is a JSON boolean; when absent it is false.

### 3.2 Calls

| call | fields | effect on the volatile state |
|---|---|---|
| `create` | `path`, `inode` | new empty regular file with that inode id, bound to `path` (which must not exist) |
| `mkdir` | `path` | new empty directory (the parent must exist; `path` must not exist) |
| `unlink` | `path` | removes the name of a regular file |
| `rmdir` | `path` | removes the name of an empty directory |
| `rename` | `src`, `dst` | `src` must be a regular file; `dst` must not exist or be a regular file; the name `dst` now refers to the file that `src` referred to, and `src` is gone |
| `write` | `inode`, `offset`, `data` | writes `data` at `offset`; extends the file if it reaches past the end |
| `truncate` | `inode`, `size` | sets the size, shrinking or growing |
| `fsync`, `fdatasync` | `inode`, optional `"fail": true` | file barrier (section 4); `fail` makes it raise `EIO` (section 6) |
| `fsyncdir` | `path` | directory barrier (section 4) |
| `ack` | `token` | marker (section 2) |

A log that breaks a precondition above is an input error, not a question for the enumerator. A write to an inode that has been unlinked is legal. Directories are identified by their path; renaming a directory is not part of the model.

### 3.3 Micro-operations

Every call is translated, in order, into zero or more micro-operations. Each micro-operation gets an id (0, 1, 2, ... in emission order) and remembers the index of the call that emitted it.

- **`W(inode, offset, bytes)`** a data write.
- **`S(inode, size)`** a size change.
- **`L(dir, name, target)`** a link: the directory `dir` gets the entry `name`, replacing any existing entry of that name. `target` is a regular-file inode or "a directory".
- **`U(dir, name)`** an unlink: the entry is removed if present.

### 3.4 Translation rules

- **M3.4** `create` emits `L(dir, name, file inode)`. `mkdir` emits `L(dir, name, directory)`. `unlink` and `rmdir` emit `U(dir, name)`.
- **M3.5** `rename(src, dst)` emits `U(dir(src), name(src))` followed by `L(dir(dst), name(dst), the file)` as one **atomic group**. Replacing an existing `dst` is part of the `L`; the replaced file simply loses that name. A rename with `src == dst` is legal and translates the same way; its net effect is nothing.
- **M3.6** `write` with empty `data` emits nothing. Otherwise it emits `W`; and if `offset + len(data)` is larger than the file's current **volatile** size it then emits `S(inode, offset + len(data))`. Bytes between the old size and `offset` read as zeros.
- **M3.7** `truncate` emits `S(inode, size)`.
- **M3.8** `fsync`, `fdatasync`, `fsyncdir` and `ack` emit no micro-operation.

### 3.5 Applying micro-operations

A **state** is a table `(dir, name) -> file inode | directory` plus, for each inode, a byte string `data` and a `size`. The durable base is built from the setup (a setup file has `size = len(data)`).

A set of micro-operations is applied to a state **in emission order**:

- **M3.9** `L` sets the table entry. An inode that has no state yet when an `L`, `W` or `S` is applied starts with `data = b""` and `size = 0` (a world can persist a size change or a write of a file whose creation did not persist).
- **M3.10** `U` removes the table entry if present. It never touches inodes.
- **M3.11** `W` overwrites `data[offset : offset + len(bytes)]`, first padding `data` with zero bytes if it is shorter than `offset`. It does not change `size`.
- **M3.12** `S(size)` first cuts `data` to `size` bytes if `data` is longer, then sets `size`. Cut bytes do not come back: growing a file later reads zeros, not the old bytes.
- **M3.13** Reading an inode gives `data[:size]` followed by enough zero bytes to reach `size`. A data write beyond `size` that was never covered by a persisted size change is therefore invisible.

### 3.6 Observation

`O` is a list of items. A **file item** is a path string; a **listing item** is `{"list": directory-path}`.

- **M3.14** Resolving a path `a/b/c`: the directory `a` must be an entry of the root that is a directory, `a/b` an entry of `a` that is a directory, and `c` an entry of `a/b` that is a regular file. If any step fails the path is **absent**.
- **M3.15** The image of a file item is its bytes (M3.13) or `ABSENT`. The image of a listing item is the sorted tuple of names in that directory (files and subdirectories) or `ABSENT` if the directory does not resolve. A listing observes names only, never contents.
- **M3.16** The **observed image** of a world is the tuple of the images of the items of `O`, in order.

## 4. Barriers

- **M4.1** A **file barrier** is `fsync` or `fdatasync` on inode `i`. It **covers** every `W` and `S` on `i` emitted before it. `fdatasync` is treated exactly like `fsync`: size changes are always needed to read the data, and no other metadata is modelled.
- **M4.2** A **directory barrier** is `fsyncdir(p)`. It covers every `L` and `U` whose `dir` is `p` emitted before it.
- **M4.3** A file barrier does not cover `L` or `U`. A directory barrier does not cover `W` or `S`. (This is why a durable file can still be missing its name after a crash.)
- **M4.4** At crash point `k`, barrier calls with an index below `k` take effect, in program order. A successful barrier marks each micro-operation it covers as **forced**, unless it is already **lost**. A failed barrier is section 6.
- **M4.5** If any micro-operation of an atomic group is forced, the whole group is forced.
- **M4.6** Forced micro-operations are persisted in every world at that crash point.

## 5. Worlds

Let `P(k)` be the micro-operations emitted by calls with index below `k` that are not lost. Group them into **units**: an atomic group is one unit, every other micro-operation is a unit by itself. Order units by the position of their first micro-operation. A unit is **forced** if its micro-operations are (M4.5). Persisted units are applied to the durable base in emission order (M3.9 to M3.12).

### 5.1 Strict

- **M5.1** Let `f` be the position of the last forced unit (`-1` if there is none) and `m` the number of units. The worlds are `t = f + 1 .. m`: the persisted set is the first `t` units. So pending operations persist as a prefix in program order, and everything up to the last forced unit persists.

### 5.2 Relaxed

- **M5.2** The persisted set is every forced unit plus **any subset** of the other units. Data writes, size changes and directory operations are independent of each other; atomic groups stay whole. In particular a size change can persist without its data (a zero-filled tail), and a link can persist without the data of the file it names.

### 5.3 Torn (option; applies on top of either model)

- **M5.3** A **tear candidate** is a unit that is a single `W` and is not forced.
- **M5.4** The **segments** of a write at `offset` with `n` bytes are the pieces obtained by cutting `[offset, offset + n)` at every multiple of 512 in file offsets. Let `c` be the number of segments. The **tear points** are the numbers `j` in `{1, floor(c / 2), c - 1}` with `1 <= j <= c - 1` (so a write inside one sector has none).
- **M5.5** A torn persistence of a candidate applies only the bytes of its first `j` segments. The other bytes of the write are not applied: those positions keep whatever the state holds at that moment (bytes persisted earlier in the same world, otherwise the durable base, otherwise zeros past the end of the data).
- **M5.6** In **relaxed**, each candidate independently has the states "not persisted", "fully persisted" and "torn at `j`" for each tear point `j`.
- **M5.7** In **strict**, for each `t` as in M5.1 with `t < m`, if unit `t` is a candidate then there is additionally one world per tear point in which the first `t` units persist and unit `t` is torn at that point.
- **M5.8** The size change `S` that goes with an extending write is a separate unit and is not torn. That is how a torn append can leave its full size with a partly zero body.

Consequence (checked by tests): for the same log and crash point, strict worlds are a subset of relaxed worlds, relaxed worlds are a subset of relaxed-with-torn worlds, and strict worlds are a subset of strict-with-torn worlds.

### 5.4 Worked example (naive rename, no fsync)

Setup: `d/settings` holds `OLD` (inode 1). Calls: `create d/tmp` (inode 2), `write` 3 bytes `NEW` to inode 2, `rename d/tmp d/settings`, `ack new`. The micro-operations are `#0 L(d, tmp, 2)`, `#1 W(2, 0, NEW)`, `#2 S(2, 3)`, `#3 U(d, tmp)` and `#4 L(d, settings, 2)`, with `#3` and `#4` one atomic group. No barrier exists, so nothing is forced.

At crash point 3 (after the rename), strict has worlds `t = 0 .. 4`; `d/settings` is `OLD` for `t < 4` and `NEW` for `t = 4`, so atomicity holds. Relaxed also contains the world that persists only the group `{#3, #4}`: `d/settings` now names inode 2, which has no data and size 0, so it reads as the empty file, which is neither `OLD` nor `NEW`. Atomicity therefore passes strict and fails relaxed (`DEPENDS ON FILESYSTEM`). Durability fails even under strict: at crash point 4 (after `ack new`) the acknowledgement has been given, and the world `t = 0` still reads `OLD`.

## 6. fsync failure

- **M6.1** A barrier call with `"fail": true` (only `fsync` and `fdatasync` may fail) raised `EIO`. The program may catch the error and carry on, or let it escape; if it escapes, the run ends there and the rules below apply to the calls recorded so far. For every micro-operation it covers that is **not already forced**, the operation becomes **lost**.
- **M6.2** A lost micro-operation is in no persisted set at any later or equal crash point, in every model including strict and with the torn option. It stays visible in the volatile state, so later volatile-state decisions (for example whether a write extends the file) are unchanged.
- **M6.3** A later successful barrier does not force a lost operation (the failed pages were marked clean and are never written again). It still forces covered operations that are not lost, including operations emitted after the failed barrier.
- **M6.4** The rule follows Rebello et al., "Can Applications Recover from fsync Failures?" (USENIX ATC 2020): after a failed `fsync` the kernel may mark the dirty pages clean, so a retried `fsync` can succeed without the data ever reaching disk.

## 7. Enumeration

### 7.1 What is enumerated

- **M7.1** For each crash point `k` the set of worlds `W(k)` is defined by section 5 for the selected model and torn setting. The verdict looks at every world of every crash point `0 .. N`.
- **M7.2** The **world count** at a crash point is the number of persisted-set choices before deduplication: for strict, the number of `t` values plus the torn variants; for relaxed, the product over free units of `(2 + number of tear points)` for tear candidates (when torn is on) and `2` for other units.

### 7.2 Exhaustive and sampled

- **M7.3** A crash point is searched **exhaustively** when its world count is at most **16,384**. Otherwise it is **sampled**: the extremes (nothing optional persisted; everything persisted; each free unit persisted alone; each free unit missing while all others persist) plus seeded random choices, up to `max-states` worlds. The world count compared with 16,384 is the number of worlds actually enumerated, that is **after pruning** (M7.9 makes that sound); reports also give the unpruned count. For strict the extremes are, in this order, the smallest allowed `t`, the largest allowed `t`, the smallest plus one and the largest minus one, each only if it lies inside the allowed range and is not a duplicate. `max-states` is a hard cap: if it is smaller than the number of extremes, only the first `max-states` extremes, in the order listed here, are used.
- **M7.4** A run is exhaustive only if every crash point was exhaustive. Reports always say which crash points were sampled, with the counts.
- **M7.5** Worlds with equal observed images may be collapsed (deduplicated by a hash of the image). This is an optimisation and never changes a verdict.
- **M7.6** Write coalescing is not used: merging writes would remove worlds that the relaxed model allows.

### 7.3 Reporting a failing world

- **M7.7** The reported failing world is at the earliest failing crash point; among its failing worlds, the persisted set is reduced by delta debugging to a set from which no single pending unit can be removed while the world still fails. Forced units never leave the set.

### 7.4 Pruning

Pruning is an optimisation. It may skip choices that cannot change any observed image.

- **M7.8** For a crash point `k`, let `R(k)` be the set of **file inodes** that can be reached from an observed file item: every setup file whose path is an observed file item, and the target of every `L` emitted by calls below `k` whose path (`dir/name`) is an observed file item. Directory entries (`M`) have no inode in this model and never enter `R(k)`. A `W` or `S` on an inode outside `R(k)` is **prunable** at `k`. No `L` or `U` is ever prunable. An inode with a pruned micro-operation is **tainted** at `k`. A micro-operation that is already lost (section 6) is never a candidate and taints nothing.
- **M7.9 Requirement P.** For every log, every crash point, every model and torn setting, the **set of observed images** computed with pruning equals the set computed without pruning. Forced and lost classification and the strict prefix order are always computed on the full micro-operation list; pruning only removes choices.
- **M7.10 Why it holds.** The only ways to see the bytes of an inode are through a file item that resolves to it, and names are bound to inodes only by the setup and by `L` operations (there are no hard links or symlinks in the model). An inode outside `R(k)` is therefore bound to no observed name in any world of `W(k)`, so its data and size operations cannot change an image. Link, unlink and directory operations decide which inode a name resolves to and are never pruned.
- **M7.11** Pruning is off when a recovery step is configured or when `O` is not known.

### 7.5 Observation contract

A check may only look at what `O` declares. While a check or `load` runs inside the tool it is trapped:

- **M7.12** Reading a path that is not an observed file item, or reading the content or size of a tainted inode, is a **contract violation**. The tool handles it by adding the path to `O` and exploring again (at most three rounds, reported), or stops with exit code 2 and names the fix.
- **M7.13** Listing a directory reads names only. It is not a violation by itself, and it does not taint or expand anything; a listing item in `O` observes names (M3.15).

## 8. Verdicts

### 8.1 Properties and checkers

A **checker** judges one observed image and the acknowledged tokens. It yields two booleans:

- **Atomicity (A)**: the image is one the program is allowed to leave behind.
- **Durability (D)**: if the saver's acknowledgement token is in `acked(k)`, the image contains the acknowledged data. If the log has no `ack` call, durability is **not evaluated**.

### 8.2 Tri-state verdicts

- **M8.1** A property **fails under a model** if at least one world at any crash point violates it.
- **M8.2** With both models run: `UNSAFE` if it fails under strict; `DEPENDS ON FILESYSTEM` if it passes strict and fails relaxed; `SAFE` if it passes both and the search was exhaustive (M7.4). With one model run the verdict names the model: `UNSAFE under relaxed`, `SAFE under strict`.
- **M8.3** A property that passes in a sampled search is reported as `NO FAILURE FOUND in N sampled worlds (not a proof)`. It is never `SAFE`.
- **M8.4** Because strict worlds are a subset of relaxed worlds, a property that fails under strict fails under relaxed.
- **M8.5** The verdict is a statement about the model, the inputs and the observed names; it is not a statement about any real disk.
- **M8.6** With the torn option on, `strict` and `relaxed` in M8.2 mean strict-with-torn and relaxed-with-torn. The same saver can therefore read `SAFE` with torn off and `DEPENDS ON FILESYSTEM` with torn on: a torn append is visible only if its size change persists before its data, which strict forbids and relaxed allows (the S6 row).
- **M8.7** A failing world found by a sampled search proves failure, so a failure is reported as `UNSAFE` (or `UNSAFE under relaxed` when only relaxed ran), marked as found by sampling. The `N` in "N sampled worlds" counts the candidate choices examined before image deduplication (as in M7.2). If strict only passed a sampled search and relaxed fails, the report says `fails under relaxed; no failure found under strict in N sampled worlds (not a proof)`.

### 8.3 Gallery checkers (used by `tests/golden_verdicts.json`)

Each entry of the file holds an operation log, the observed item list, a checker, and the expected verdicts. For each property the expected block has `strict`, `relaxed`, `strict_torn` and `relaxed_torn` (a model name with `_torn` means that model with the torn option on), plus `verdict` (M8.2 over strict and relaxed) and `verdict_torn` (M8.2 over the two torn columns, M8.6).

- **`replace`** (`old`, `new`, `target`). The image of the target must be present. A: the image equals `old` or `new`. D: if `new` was acknowledged (token `"new"`), the image equals `new`.
- **`log6`** and **`log7`** (`target`, `records` = `[r0, r1]`). The image of the target is parsed into records and A holds iff the record list equals `[r0]` or `[r0, r1]`; D holds iff, once the token `"new"` is acknowledged, it equals `[r0, r1]`. An absent file parses as the empty list.
  - `log6` layout: a record is a 4-byte big-endian length `L` followed by `L` payload bytes. The reader starts at offset 0 and repeats: stop if fewer than 4 bytes remain; read `L`; stop if `L = 0`; stop if fewer than `L` bytes remain; otherwise take the record and move on. There is no checksum.
  - `log7` layout: a record is the 4-byte big-endian length `L`, `L` payload bytes, then a 4-byte big-endian CRC-32 (`zlib.crc32`) computed over the length field and the payload together. The reader stops if fewer than 4 bytes remain, if `L = 0`, if fewer than `L + 4` bytes remain, or if the CRC does not match; otherwise it takes the record.
  - The CRC covers the length field on purpose: the CRC-32 of the empty string is 0, so a payload-only CRC would accept a zero-filled tail as an empty record.
- **Gallery payloads.** `payload(seed)` is 1,024 bytes where byte `i` is `65 + ((seed + i) mod 26)`. `r0 = payload(0)`, `r1 = payload(7)`. In the setup the log file holds exactly one encoded record of `r0`. The saver appends one encoded record of `r1` with a **single** `write` call (header, payload and checksum together) at the offset of the old end of file, so the model sees one `W`.
- Records are at least 1,024 bytes so that a tear can fall inside a record.

### 8.4 Gallery summary

The expected verdicts in `tests/golden_verdicts.json` are authoritative. Each row has a source (the external bug class it reproduces) and was walked by hand against sections 3 to 6. Two rows exist to prove an option matters: S6 passes every model unless the torn option is on (then it reads `DEPENDS ON FILESYSTEM`), and S9 is unsafe only because of the fsync-failure rule.

## 9. Platform notes

- The model is POSIX-style on every platform. On Windows the tool runs the same model; Windows has no documented way for an ordinary program to flush a directory, so directory-durability verdicts are statements about the POSIX model only.
- Operation-log files, expected results and reports never depend on `os.linesep`. Text files the tool writes are UTF-8 with `\n` line endings.
- A process crash (`kill -9`) leaves the page cache intact. Only the process-crash worlds (every call fully applied, nothing lost) can be compared against a real kill; real power loss cannot be tested without a virtual machine.

## 10. What is not modelled

Threads and signals; `mmap`; subprocesses; `sqlite3`; hard links, symlinks and extended attributes; permissions, ownership and timestamps; directory renames; disk-full errors; crashes during recovery; reordering below the granularity of the units in section 5; sector sizes other than 512; filesystem-internal ordering behaviour (the two models bracket it). A call outside the supported set is refused with a message naming it; it is never approximated silently. A short list of calls that cannot change a crash state (`chmod`, `fchmod`, `utime`, `umask`, `flock`, `lockf`) runs unmodelled and is listed on the `accepted:` line of a report whenever one of them ran.

## 11. Sources

- Pillai et al., "All File Systems Are Not Created Equal: On the Complexity of Crafting Crash-Consistent Applications" (OSDI 2014) for the micro-operation view (ALICE).
- Dan Luu, "Files are hard" for the rename, fsync and directory-fsync pitfalls.
- Rebello et al., "Can Applications Recover from fsync Failures?" (USENIX ATC 2020) for the failed-fsync rule.
- The LazyFS paper (VLDB 2024) for filesystem-level fault injection as the stronger, heavier alternative.

## 12. Changelog

- v1.1.2: reading guide and contents list added; M6.1 states what happens when `EIO` escapes; section 10 lists `umask` and says when the accepted calls are reported. Documentation only: no rule changes meaning, no behaviour of the existing code or reference changes.
- v1.1.1: clarified M3.17 (nested objects, error naming), M3.20 (non-empty token), M7.3 (strict neighbours and order), M7.8 (file inodes only), M8.7 (what N counts). Documentation only: no behaviour of the existing code or reference changes.
