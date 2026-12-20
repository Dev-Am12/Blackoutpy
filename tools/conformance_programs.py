"""Program generator, dual executor, tree comparator, and shrinker for conformance."""

import builtins
import os
import stat
import tempfile

from blackoutpy import session
from blackoutpy.vfs import Vfs


NAMES = ("a", "b", "c", "d/x", "d/y", "e/z", "d/sub/p", "d/sub/q", "e/sub/r")
DIR_NAMES = ("", "d", "e", "d/sub", "e/sub")
OPEN_MODES = (
    "w", "wb", "a", "ab", "x", "xb",
    "r", "rb", "r+", "r+b", "w+", "w+b", "a+b",
)
BUFFERINGS_BIN = (-1, 0, 7, 512)
BUFFERINGS_TXT = (-1, 1, 7, 512)
OS_OPEN_FLAG_RECIPES = (
    ("O_RDONLY",),
    ("O_WRONLY", "O_CREAT"),
    ("O_WRONLY", "O_CREAT", "O_TRUNC"),
    ("O_WRONLY", "O_CREAT", "O_APPEND"),
    ("O_RDWR", "O_CREAT"),
    ("O_RDWR", "O_CREAT", "O_EXCL"),
    ("O_RDWR", "O_CREAT", "O_TRUNC"),
    ("O_RDWR", "O_CREAT", "O_APPEND"),
)
TEXT_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789 \n"
BYTE_SAMPLES = (1, 3, 7, 8, 32, 512, 600)


def _join_root(root, relpath):
    if relpath == "":
        return root
    return os.path.join(root, *relpath.split("/"))


def _flags_from_names(flag_names):
    flags = getattr(os, "O_BINARY", 0)
    for name in flag_names:
        flags |= getattr(os, name, 0)
    return flags


def _make_bytes(rng, n):
    return bytes(rng.randrange(256) for _ in range(n))


def _make_text(rng, n):
    return "".join(rng.choice(TEXT_ALPHABET) for _ in range(n))


def _has_open_handle(path, open_streams, open_fds):
    return any(p == path for p, _ in open_streams.values()) or any(
        p == path for p in open_fds.values()
    )


def _is_step_excluded_windows(step, known_files, open_streams, open_fds):
    op = step["op"]
    if op == "fsyncdir":
        return True
    if op == "rename" and step["dst"] in known_files:
        return True
    if op in ("rename", "replace"):
        if _has_open_handle(step["src"], open_streams, open_fds):
            return True
        if _has_open_handle(step["dst"], open_streams, open_fds):
            return True
    if op == "unlink" and _has_open_handle(step["path"], open_streams, open_fds):
        return True
    if op in ("open", "os_open") and step["path"] in DIR_NAMES:
        return True
    if op in ("os_pread", "os_pwrite"):
        return True
    return False


def _pick_name(rng, known_files, *, prefer_existing=False):
    if prefer_existing and known_files:
        return rng.choice(sorted(known_files))
    return rng.choice(NAMES)


def _gen_open_step(rng, slot, known_files):
    mode = rng.choice(OPEN_MODES)
    is_bin = "b" in mode
    buffering = rng.choice(BUFFERINGS_BIN if is_bin else BUFFERINGS_TXT)
    prefer = mode in ("w", "wb", "r", "rb", "r+", "r+b", "w+", "w+b", "a", "ab", "a+b")
    path = _pick_name(rng, known_files, prefer_existing=prefer and rng.random() < 0.7)
    return {"op": "open", "slot": slot, "path": path, "mode": mode, "buffering": buffering}


def _gen_stream_step(rng, slot, is_bin):
    choice = rng.choices(
        ("write", "flush", "seek", "tell", "read", "readline", "truncate", "close"),
        weights=(22, 8, 16, 6, 10, 6, 8, 24),
        k=1,
    )[0]
    if choice == "write":
        n = rng.choice(BYTE_SAMPLES)
        if is_bin:
            return {"op": "write", "slot": slot, "data": {"hex": _make_bytes(rng, n).hex()}}
        return {"op": "write", "slot": slot, "text": _make_text(rng, min(n, 64))}
    if choice == "seek":
        whence = rng.choice((os.SEEK_SET, os.SEEK_CUR, os.SEEK_END))
        if not is_bin:
            whence = os.SEEK_SET
            offset = rng.choice((0, 0, 0))
        else:
            offset = rng.choice((0, 1, 5, 16, 40, 128, 600))
            if whence == os.SEEK_CUR:
                offset = rng.choice((-5, 0, 4, 20))
            elif whence == os.SEEK_END:
                offset = rng.choice((-8, 0, 5, 25))
        return {"op": "seek", "slot": slot, "offset": offset, "whence": whence}
    if choice == "read":
        return {"op": "read", "slot": slot, "n": rng.choice((-1, 0, 1, 5, 32, 600))}
    if choice == "truncate":
        size = rng.choice((None, 0, 1, 7, 32, 128))
        return {"op": "truncate", "slot": slot, "size": size}
    return {"op": choice, "slot": slot}


APPEND_FDS = set()


def _gen_fd_step(rng, fd_slot):
    choice = rng.choices(
        ("os_write", "os_read", "os_lseek", "os_fsync", "os_ftruncate", "os_pread", "os_pwrite", "os_close"),
        weights=(18, 12, 14, 10, 14, 10, 10, 30),
        k=1,
    )[0]
    if choice == "os_write":
        return {"op": "os_write", "fd": fd_slot, "data": {"hex": _make_bytes(rng, rng.choice((0, 1, 4, 16, 64, 512))).hex()}}
    if choice == "os_read":
        return {"op": "os_read", "fd": fd_slot, "n": rng.choice((0, 1, 8, 64, 512))}
    if choice == "os_ftruncate":
        return {"op": "os_ftruncate", "fd": fd_slot, "length": rng.choice((0, 1, 4, 8, 32, 128))}
    if choice == "os_pread":
        return {"op": "os_pread", "fd": fd_slot, "n": rng.choice((0, 1, 8, 64)), "offset": rng.choice((0, 1, 8, 32))}
    if choice == "os_pwrite":
        data = _make_bytes(rng, rng.choice((0, 1, 4, 16, 64))).hex()
        return {"op": "os_pwrite", "fd": fd_slot, "data": {"hex": data}, "offset": rng.choice((0, 1, 8, 32))}
    if choice == "os_lseek":
        whence = rng.choice((os.SEEK_SET, os.SEEK_CUR, os.SEEK_END))
        pos = rng.choice((0, 1, 8, 32, 100, 600))
        if whence == os.SEEK_CUR:
            pos = rng.choice((-4, 0, 5, 20))
        elif whence == os.SEEK_END:
            pos = rng.choice((-8, 0, 4, 30))
        return {"op": "os_lseek", "fd": fd_slot, "pos": pos, "whence": whence}
    return {"op": choice, "fd": fd_slot}


def _gen_namespace_step(rng, known_files):
    choice = rng.choices(
        (
            "replace", "rename", "unlink", "mkdir", "rmdir", "fsyncdir",
            "stat_size", "exists", "isdir", "isfile", "listdir", "scandir",
            "walk", "makedirs", "os_truncate",
        ),
        weights=(18, 12, 10, 12, 10, 8, 10, 10, 10, 10, 8, 10, 10, 10, 10),
        k=1,
    )[0]
    if choice in ("replace", "rename"):
        src = _pick_name(rng, known_files, prefer_existing=rng.random() < 0.85)
        if rng.random() < 0.20 and not src.startswith("d/"):
            # "d" exists at the start and is never an ancestor of src: Linux answers ENOTEMPTY for
            # an ancestor and other systems EISDIR. Not "e": it may not exist and would become a file.
            dst = "d"
        else:
            dst = _pick_name(rng, known_files, prefer_existing=rng.random() < 0.5)
            if dst == src and rng.random() < 0.85:
                dst = rng.choice([name for name in NAMES if name != src])
        return {"op": choice, "src": src, "dst": dst}
    if choice == "unlink":
        return {"op": "unlink", "path": _pick_name(rng, known_files, prefer_existing=True)}
    if choice in ("mkdir", "rmdir"):
        return {"op": choice, "path": rng.choice(("e", "d", "d/sub", "e/sub"))}
    if choice == "stat_size":
        return {"op": "stat_size", "path": rng.choice(NAMES + ("d", "e", "d/sub", "e/sub"))}
    if choice in ("exists", "isdir", "isfile"):
        return {"op": choice, "path": rng.choice(NAMES + ("d", "e", "d/sub", "e/sub"))}
    if choice == "listdir":
        return {"op": "listdir", "path": rng.choice(DIR_NAMES + ("a", "b"))}
    if choice == "scandir":
        return {"op": "scandir", "path": rng.choice(DIR_NAMES + ("a",))}
    if choice == "walk":
        return {"op": "walk", "path": rng.choice(DIR_NAMES + ("a",))}
    if choice == "makedirs":
        return {
            "op": "makedirs",
            "path": rng.choice(("e", "e/sub", "d", "d/sub")),
            "exist_ok": rng.choice((False, True)),
        }
    if choice == "os_truncate":
        return {
            "op": "os_truncate",
            "path": _pick_name(rng, known_files, prefer_existing=True),
            "length": rng.choice((0, 1, 4, 8, 32, 128)),
        }
    return {"op": "fsyncdir", "path": rng.choice(DIR_NAMES)}


def _update_model_state(step, known_files, open_streams, open_fds):
    op = step["op"]
    if op == "open":
        mode = step["mode"]
        if any(ch in mode for ch in ("w", "a", "x")):
            known_files.add(step["path"])
        open_streams[step["slot"]] = (step["path"], "b" in mode)
    elif op == "close":
        open_streams.pop(step["slot"], None)
    elif op == "os_open":
        if "O_CREAT" in step["flags"] and step["path"] not in DIR_NAMES:
            known_files.add(step["path"])
        open_fds[step["fd"]] = step["path"]
        (APPEND_FDS.add if "O_APPEND" in step["flags"] else APPEND_FDS.discard)(step["fd"])
    elif op == "os_close":
        open_fds.pop(step["fd"], None)
        APPEND_FDS.discard(step["fd"])
    elif op in ("replace", "rename"):
        if step["src"] in known_files and step["dst"] not in DIR_NAMES:
            known_files.discard(step["src"])
            known_files.add(step["dst"])
    elif op == "unlink":
        known_files.discard(step["path"])


def _candidate_step(rng, next_slot, next_fd, known_files, open_streams, open_fds, is_windows):
    kinds = ["open", "os_open", "ns"]
    weights = [28, 22, 26]
    if open_streams:
        kinds.append("stream")
        weights.append(40)
    if open_fds:
        kinds.append("fd")
        weights.append(30)
    pick = rng.choices(kinds, weights=weights, k=1)[0]
    if pick == "open":
        return _gen_open_step(rng, next_slot, known_files)
    if pick == "os_open":
        if not is_windows and rng.random() < 0.15:
            return {
                "op": "os_open",
                "fd": next_fd,
                "path": rng.choice(DIR_NAMES),
                "flags": ["O_RDONLY"],
            }
        flags = list(rng.choice(OS_OPEN_FLAG_RECIPES))
        prefer = "O_CREAT" not in flags or rng.random() < 0.65
        path = _pick_name(rng, known_files, prefer_existing=prefer)
        return {"op": "os_open", "fd": next_fd, "path": path, "flags": flags}
    if pick == "stream":
        slot = rng.choice(sorted(open_streams))
        _, is_bin = open_streams[slot]
        return _gen_stream_step(rng, slot, is_bin)
    if pick == "fd":
        fd_slot = rng.choice(sorted(open_fds))
        step = _gen_fd_step(rng, fd_slot)
        if step["op"] == "os_lseek" and open_fds[fd_slot] in DIR_NAMES:
            return {"op": "os_close", "fd": fd_slot}
        if step["op"] == "os_pwrite" and fd_slot in APPEND_FDS:
            return {"op": "os_close", "fd": fd_slot}
        return step
    return _gen_namespace_step(rng, known_files)


def generate_program(rng, *, is_windows, length=None):
    """Generate one deterministic conformance program and count Windows-excluded steps."""
    target = rng.randint(14, 24) if length is None else length
    steps = []
    excluded = 0
    next_slot = 0
    next_fd = 0
    known_files = set()
    open_streams = {}
    open_fds = {}
    attempts = 0
    while len(steps) < target and attempts < target * 6:
        attempts += 1
        step = _candidate_step(
            rng, next_slot, next_fd, known_files, open_streams, open_fds, is_windows
        )
        if is_windows and _is_step_excluded_windows(step, known_files, open_streams, open_fds):
            excluded += 1
            continue
        if step["op"] == "open":
            next_slot += 1
        elif step["op"] == "os_open":
            next_fd += 1
        _update_model_state(step, known_files, open_streams, open_fds)
        steps.append(step)
    return steps, excluded


def is_valid_for_platform(steps, *, is_windows):
    """Return True if steps obey platform exclusions (always True on POSIX)."""
    if not is_windows:
        return True
    known_files = set()
    open_streams = {}
    open_fds = {}
    for step in steps:
        if _is_step_excluded_windows(step, known_files, open_streams, open_fds):
            return False
        _update_model_state(step, known_files, open_streams, open_fds)
    return True


def _json_safe_value(value):
    if isinstance(value, (bytes, bytearray)):
        return {"hex": bytes(value).hex()}
    return value


def _exec_step(step, root, streams, fds):
    op = step["op"]
    if op == "open":
        path = _join_root(root, step["path"])
        handle = builtins.open(path, step["mode"], buffering=step["buffering"])
        streams[step["slot"]] = handle
        return "opened"
    if op == "os_open":
        path = _join_root(root, step["path"])
        flags = _flags_from_names(step["flags"])
        fd = os.open(path, flags, 0o666)
        fds[step["fd"]] = fd
        return "opened"
    if op == "fsyncdir":
        fd = os.open(_join_root(root, step["path"]), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return None
    if op in ("replace", "rename"):
        fn = os.replace if op == "replace" else os.rename
        fn(_join_root(root, step["src"]), _join_root(root, step["dst"]))
        return None
    if op in ("unlink", "mkdir", "rmdir"):
        getattr(os, op)(_join_root(root, step["path"]))
        return None
    if op == "stat_size":
        info = os.stat(_join_root(root, step["path"]))
        # A directory's size is chosen by the file system (4096, 64, 0); compare the kind only.
        return "dir" if stat.S_ISDIR(info.st_mode) else info.st_size
    if op == "exists":
        return os.path.exists(_join_root(root, step["path"]))
    if op == "isdir":
        return os.path.isdir(_join_root(root, step["path"]))
    if op == "isfile":
        return os.path.isfile(_join_root(root, step["path"]))
    if op == "listdir":
        return sorted(os.listdir(_join_root(root, step["path"])))
    if op == "walk":
        target = _join_root(root, step["path"])
        rows = []
        for dirpath, dirnames, filenames in os.walk(target):
            rel = os.path.relpath(dirpath, target)
            rel = "" if rel == "." else rel.replace(os.sep, "/")
            rows.append([rel, sorted(dirnames), sorted(filenames)])
        return sorted(rows)
    if op == "scandir":
        with os.scandir(_join_root(root, step["path"])) as it:
            items = [
                (e.name, e.is_dir(), e.is_file(), e.stat().st_size if e.is_file() else None)
                for e in it
            ]
        return sorted(items)
    if op == "makedirs":
        os.makedirs(_join_root(root, step["path"]), exist_ok=step["exist_ok"])
        return None
    if op == "os_truncate":
        os.truncate(_join_root(root, step["path"]), step["length"])
        return None
    if op.startswith("os_"):
        fd = fds.get(step["fd"])
        if fd is None:
            return "missing_fd"
        if op == "os_write":
            return os.write(fd, bytes.fromhex(step["data"]["hex"]))
        if op == "os_read":
            return os.read(fd, step["n"])
        if op == "os_ftruncate":
            return os.ftruncate(fd, step["length"])
        if op == "os_pread":
            return os.pread(fd, step["n"], step["offset"])
        if op == "os_pwrite":
            return os.pwrite(fd, bytes.fromhex(step["data"]["hex"]), step["offset"])
        if op == "os_lseek":
            return os.lseek(fd, step["pos"], step["whence"])
        if op == "os_fsync":
            os.fsync(fd)
            return None
        os.close(fd)
        del fds[step["fd"]]
        return None
    handle = streams.get(step["slot"])
    if handle is None:
        return "missing_stream"
    if op == "write":
        payload = bytes.fromhex(step["data"]["hex"]) if "data" in step else step["text"]
        return handle.write(payload)
    if op == "flush":
        handle.flush()
        return None
    if op == "seek":
        return handle.seek(step["offset"], step["whence"])
    if op == "tell":
        return handle.tell()
    if op == "read":
        return handle.read(step["n"])
    if op == "readline":
        return handle.readline()
    if op == "truncate":
        return handle.truncate(step["size"])
    handle.close()
    del streams[step["slot"]]
    return None


def _close_all(streams, fds):
    for handle in list(streams.values()):
        try:
            handle.close()
        except OSError:
            pass
    for fd in list(fds.values()):
        try:
            os.close(fd)
        except OSError:
            pass


def _real_tree(root):
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        for dname in sorted(dirnames):
            full = dname if rel_dir == "" else f"{rel_dir}/{dname}"
            entries.append((full, "dir", None))
        for fname in sorted(filenames):
            full = fname if rel_dir == "" else f"{rel_dir}/{fname}"
            with builtins.open(os.path.join(dirpath, fname), "rb") as fh:
                entries.append((full, "file", fh.read()))
    return sorted(entries)


def _vfs_tree(vfs, rel_dir=""):
    entries = []
    for name in vfs.listdir(rel_dir):
        full = name if rel_dir == "" else f"{rel_dir}/{name}"
        kind, inode = vfs.lookup(full)
        if kind == "dir":
            entries.append((full, "dir", None))
            entries.extend(_vfs_tree(vfs, full))
        else:
            entries.append((full, "file", vfs.read(inode, 0, vfs.size(inode))))
    return sorted(entries)


def _run_sequence(steps, root):
    outcomes = []
    streams = {}
    fds = {}
    try:
        for step in steps:
            try:
                value = _exec_step(step, root, streams, fds)
                outcomes.append(("ok", value))
            except Exception as exc:
                outcomes.append(("error", type(exc).__name__, getattr(exc, "errno", None)))
    finally:
        _close_all(streams, fds)
    return outcomes


def _serialize_outcome(outcome):
    if outcome[0] == "ok":
        return ["ok", _json_safe_value(outcome[1])]
    return ["error", outcome[1], outcome[2]]


def _serialize_tree(tree):
    out = []
    for path, kind, data in tree:
        out.append([path, kind, None if data is None else {"hex": data.hex()}])
    return out


def compare_program(steps):
    """Run steps on real disk and simulated Vfs; return (outcomes_count, divergence_or_None)."""
    with tempfile.TemporaryDirectory() as tmp:
        os.mkdir(os.path.join(tmp, "d"))
        real_outcomes = _run_sequence(steps, tmp)
        real_tree = _real_tree(tmp)

    vfs = Vfs(dirs=("d",))
    with session.activate(vfs, root=session.VIRTUAL_ROOT):
        sim_outcomes = _run_sequence(steps, session.VIRTUAL_ROOT)
    sim_tree = _vfs_tree(vfs)

    for idx, (r_out, s_out) in enumerate(zip(real_outcomes, sim_outcomes)):
        if r_out != s_out:
            return idx + 1, {
                "kind": "step",
                "step_index": idx,
                "step": steps[idx],
                "real": _serialize_outcome(r_out),
                "sim": _serialize_outcome(s_out),
            }
    if real_tree != sim_tree:
        return len(steps) + 1, {
            "kind": "tree",
            "step_index": len(steps),
            "step": None,
            "real": _serialize_tree(real_tree),
            "sim": _serialize_tree(sim_tree),
        }
    return len(steps) + 1, None


def shrink_program(steps, *, is_windows, keep_divergence=None):
    """Shrink a diverging program by removing steps while keeping a valid divergence."""
    current = list(steps)
    changed = True
    while changed and len(current) > 1:
        changed = False
        for idx in range(len(current)):
            candidate = current[:idx] + current[idx + 1:]
            if not is_valid_for_platform(candidate, is_windows=is_windows):
                continue
            _, div = compare_program(candidate)
            if div is None:
                continue
            if keep_divergence is not None and not keep_divergence(div, candidate):
                continue
            current = candidate
            changed = True
            break
    return current
