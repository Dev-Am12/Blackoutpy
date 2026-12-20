"""POSIX real-SIGKILL cross-check against simulated volatile states (V6)."""

import argparse
import builtins
import io
import json
import os
from pathlib import Path
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time


REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import blackoutpy  # noqa: E402
from blackoutpy.explore import build_full_observes  # noqa: E402
from blackoutpy.model import ABSENT, load_oplog  # noqa: E402
from blackoutpy.rawio import VIRTUAL_BUFFER_SIZE  # noqa: E402
from blackoutpy.session import run_recorded  # noqa: E402
from blackoutpy.worlds import World, build_units, observe  # noqa: E402
from examples import gallery  # noqa: E402


HANDSHAKE_TIMEOUT = 20.0
EXIT_TIMEOUT = 20.0
DEMO_OLD = {"theme": "dark", "volume": 3}
DEMO_NEW = {"theme": "light", "volume": 7}
ALL_SAVERS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")


class ToolError(Exception):
    """Raised on kill cross-check tool or timeout errors (exit code 2)."""


def _saver_spec(sid):
    if sid in gallery.GALLERY:
        _, save_fn = gallery.GALLERY[sid]
        old_bytes = json.dumps(DEMO_OLD).encode("utf-8")
        return {
            "kind": "json",
            "save": save_fn,
            "dirs": ("data",),
            "files": {"data/state.json": old_bytes},
        }
    if sid in gallery.LOG_GALLERY:
        spec = gallery.LOG_GALLERY[sid]
        return {
            "kind": "log",
            "save": spec["save"],
            "dirs": tuple(spec["setup"]["dirs"]),
            "files": dict(spec["setup"]["files"]),
        }
    raise ToolError(f"unknown saver id {sid!r}")


def _record_simulated(sid):
    spec = _saver_spec(sid)
    if spec["kind"] == "json":
        def _work(root):
            spec["save"](os.path.join(root, "data", "state.json"), DEMO_NEW)
            blackoutpy.ack("new")
    else:
        _work = spec["save"]
    return run_recorded(_work, dirs=spec["dirs"], files=spec["files"])


def simulated_volatile_image(log, k, observes):
    """Return the simulated observed image with every non-lost op before k persisted."""
    units = build_units(log, k)
    choices = tuple((op, None) for unit in units for op in unit.ops)
    return observe(log, World(crash_point=k, choices=choices), observes)


def read_real_image(real_root, observes):
    """Read real directory state for observes relative to real_root."""
    result = []
    for item in observes:
        if isinstance(item, str):
            full = os.path.join(real_root, *item.split("/"))
            if os.path.isfile(full):
                with open(full, "rb") as fh:
                    result.append(fh.read())
            else:
                result.append(ABSENT)
        else:
            dpath = item["list"]
            full = real_root if dpath == "" else os.path.join(real_root, *dpath.split("/"))
            if os.path.isdir(full):
                result.append(tuple(sorted(os.listdir(full))))
            else:
                result.append(ABSENT)
    return tuple(result)


class _RealRaw(io.RawIOBase):
    """Minimal real-fd RawIOBase invoking hook('write') before each non-empty write."""

    def __init__(self, fd, path, readable, writable, hook):
        self._fd = fd
        self.name = path
        self._readable = readable
        self._writable = writable
        self._hook = hook

    def readable(self):
        return self._readable

    def writable(self):
        return self._writable

    def seekable(self):
        return True

    def isatty(self):
        return False

    def fileno(self):
        if self._fd < 0:
            raise ValueError("I/O operation on closed file")
        return self._fd

    def write(self, b):
        data = bytes(b)
        if not data:
            return 0
        self._hook("write")
        view = memoryview(data)
        total = 0
        while total < len(data):
            written = os.write(self._fd, view[total:])
            total += written
        return total

    def readinto(self, b):
        chunk = os.read(self._fd, len(b))
        n = len(chunk)
        b[:n] = chunk
        return n

    def seek(self, offset, whence=io.SEEK_SET):
        return os.lseek(self._fd, offset, whence)

    def close(self):
        if self._fd >= 0:
            fd = self._fd
            self._fd = -1
            os.close(fd)
        super().close()


def _parse_open_mode(mode):
    if mode == "wb":
        return os.O_WRONLY | os.O_CREAT | os.O_TRUNC, False, True
    if mode == "ab":
        return os.O_WRONLY | os.O_CREAT | os.O_APPEND, False, True
    if mode == "rb":
        return os.O_RDONLY, True, False
    if mode == "xb":
        return os.O_WRONLY | os.O_CREAT | os.O_EXCL, False, True
    raise ToolError(f"unsupported child open mode {mode!r}")


def _populate_real_root(real_root, spec):
    for rel_dir in spec["dirs"]:
        os.makedirs(os.path.join(real_root, *rel_dir.split("/")), exist_ok=True)
    for rel_path, content in spec["files"].items():
        full = os.path.join(real_root, *rel_path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(content)


def _run_child(sid, real_root, target_k):
    """Execute saver sid for real inside real_root, pausing before op index target_k."""
    spec = _saver_spec(sid)
    recorded_kinds = []
    orig_open = builtins.open
    orig_io_open = io.open
    orig_fsync = os.fsync
    orig_fdatasync = getattr(os, "fdatasync", None)
    orig_replace = os.replace
    orig_rename = os.rename
    orig_unlink = os.unlink
    orig_remove = os.remove
    orig_mkdir = os.mkdir
    orig_rmdir = os.rmdir
    orig_ack_pkg = blackoutpy.ack
    orig_ack_gal = getattr(gallery, "ack", None)

    def _hook(kind):
        idx = len(recorded_kinds)
        if idx == target_k:
            os.write(1, f"at {idx}\n".encode("ascii"))
            os.read(0, 1)
        recorded_kinds.append(kind)

    def _wrapped_open(file, mode="r", buffering=-1, *args, **kwargs):
        del args, kwargs
        if isinstance(file, int) or "b" not in mode:
            return orig_open(file, mode, buffering)
        flags, can_read, can_write = _parse_open_mode(mode)
        path_str = os.fspath(file)
        existed = os.path.exists(path_str)
        if not existed and (flags & os.O_CREAT) == os.O_CREAT:
            _hook("create")
        elif existed and can_write and (flags & os.O_TRUNC) == os.O_TRUNC:
            _hook("truncate")
        fd = os.open(path_str, flags, 0o644)
        raw = _RealRaw(fd, path_str, can_read, can_write, _hook)
        if buffering == 0:
            return raw
        bufsize = VIRTUAL_BUFFER_SIZE if buffering < 0 else buffering
        if can_write and not can_read:
            return io.BufferedWriter(raw, buffer_size=bufsize)
        return io.BufferedReader(raw, buffer_size=bufsize)

    def _wrapped_fsync(fd):
        kind = "fsyncdir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "fsync"
        _hook(kind)
        return orig_fsync(fd)

    def _wrapped_fdatasync(fd):
        kind = "fsyncdir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "fdatasync"
        _hook(kind)
        return orig_fdatasync(fd)

    def _wrapped_replace(src, dst):
        _hook("rename")
        return orig_replace(src, dst)

    def _wrapped_rename(src, dst):
        _hook("rename")
        return orig_rename(src, dst)

    def _wrapped_unlink(path):
        _hook("unlink")
        return orig_unlink(path)

    def _wrapped_mkdir(path, mode=0o777):
        _hook("mkdir")
        return orig_mkdir(path, mode)

    def _wrapped_rmdir(path):
        _hook("rmdir")
        return orig_rmdir(path)

    def _wrapped_ack(_token):
        _hook("ack")

    builtins.open = _wrapped_open
    io.open = _wrapped_open
    os.fsync = _wrapped_fsync
    if orig_fdatasync is not None:
        os.fdatasync = _wrapped_fdatasync
    os.replace = _wrapped_replace
    os.rename = _wrapped_rename
    os.unlink = _wrapped_unlink
    os.remove = _wrapped_unlink
    os.mkdir = _wrapped_mkdir
    os.rmdir = _wrapped_rmdir
    blackoutpy.ack = _wrapped_ack
    if orig_ack_gal is not None:
        gallery.ack = _wrapped_ack
    try:
        if spec["kind"] == "json":
            spec["save"](os.path.join(real_root, "data", "state.json"), DEMO_NEW)
            _wrapped_ack("new")
        else:
            spec["save"](real_root)
    finally:
        builtins.open = orig_open
        io.open = orig_io_open
        os.fsync = orig_fsync
        if orig_fdatasync is not None:
            os.fdatasync = orig_fdatasync
        os.replace = orig_replace
        os.rename = orig_rename
        os.unlink = orig_unlink
        os.remove = orig_remove
        os.mkdir = orig_mkdir
        os.rmdir = orig_rmdir
        blackoutpy.ack = orig_ack_pkg
        if orig_ack_gal is not None:
            gallery.ack = orig_ack_gal

    os.write(1, f"done {json.dumps(recorded_kinds)}\n".encode("ascii"))
    return 0


def _read_line_with_timeout(stream, timeout_secs, label):
    fd = stream.fileno()
    deadline = time.monotonic() + timeout_secs
    buf = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ToolError(f"timed out waiting for child handshake ({label})")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            raise ToolError(f"timed out waiting for child handshake ({label})")
        chunk = os.read(fd, 1)
        if not chunk:
            break
        if chunk == b"\n":
            break
        buf.extend(chunk)
    return buf.decode("ascii", errors="replace")


def _cleanup_proc(proc):
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def _run_boundary(sid, spec, k, sim_kinds):
    sigkill = getattr(signal, "SIGKILL", None)
    if sigkill is None:
        raise ToolError("SIGKILL is not available on this platform (POSIX only)")
    real_root = os.path.realpath(tempfile.mkdtemp(prefix="blackoutpy_kill_"))
    proc = None
    succeeded = False
    try:
        _populate_real_root(real_root, spec)
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--child", sid, real_root, str(k)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            cwd=str(REPO_ROOT),
        )
        label = f"{sid} boundary {k}"
        line = _read_line_with_timeout(proc.stdout, HANDSHAKE_TIMEOUT, label)
        if k < len(sim_kinds):
            expected_line = f"at {k}"
            if line != expected_line:
                stderr_text = proc.stderr.read().decode("utf-8", errors="replace")
                return False, None, f"handshake mismatch at {label}: got {line!r}, stderr={stderr_text!r}"
            proc.send_signal(sigkill)
            try:
                proc.wait(timeout=EXIT_TIMEOUT)
            except subprocess.TimeoutExpired:
                raise ToolError(f"timed out waiting for child exit ({label})") from None
            succeeded = True
            return True, real_root, None

        if not line.startswith("done "):
            stderr_text = proc.stderr.read().decode("utf-8", errors="replace")
            return False, None, f"expected done line at {label}: got {line!r}, stderr={stderr_text!r}"
        try:
            rc = proc.wait(timeout=EXIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise ToolError(f"timed out waiting for child exit ({label})") from None
        if rc != 0:
            stderr_text = proc.stderr.read().decode("utf-8", errors="replace")
            return False, None, f"child exited {rc} at {label}: {stderr_text!r}"
        real_kinds = json.loads(line[5:])
        if real_kinds != sim_kinds:
            return False, None, f"sequence mismatch for {sid}: real={real_kinds} sim={sim_kinds}"
        succeeded = True
        return True, real_root, None
    finally:
        _cleanup_proc(proc)
        if not succeeded:
            shutil.rmtree(real_root, ignore_errors=True)


def crosscheck_saver(sid, *, _stale_final_image=False):
    """Run SIGKILL handshake across every boundary of sid; return (ok, report_line)."""
    spec = _saver_spec(sid)
    recorded = _record_simulated(sid)
    log = load_oplog(recorded.oplog)
    observes = build_full_observes(log)
    sim_kinds = [call["call"] for call in log.calls]
    boundaries = len(sim_kinds) + 1

    for k in range(boundaries):
        ok, real_root, err = _run_boundary(sid, spec, k, sim_kinds)
        try:
            if not ok:
                return False, f"{sid}  boundary {k}  MISMATCH {err}"
            real_img = read_real_image(real_root, observes)
            # Control only: compare the finished run with the image before any operation.
            sim_k = 0 if (_stale_final_image and k == len(sim_kinds)) else k
            sim_img = simulated_volatile_image(log, sim_k, observes)
            if real_img != sim_img:
                return (
                    False,
                    f"{sid}  boundary {k}  MISMATCH\n"
                    f"  real: {real_img!r}\n"
                    f"  sim:  {sim_img!r}",
                )
        finally:
            if real_root is not None:
                shutil.rmtree(real_root, ignore_errors=True)
    return True, f"{sid}  boundaries {boundaries}  match"


def main(argv=None):
    """CLI entrypoint for tools/kill_crosscheck.py."""
    parser = argparse.ArgumentParser(description="POSIX real-SIGKILL cross-check (V6).")
    parser.add_argument("--savers", nargs="*", default=list(ALL_SAVERS), help="Saver ids (default: S1..S8).")
    parser.add_argument("--child", nargs=3, metavar=("SID", "ROOT", "K"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.child is not None:
        sid, real_root, k_text = args.child
        return _run_child(sid, real_root, int(k_text))

    if os.name != "posix":
        sys.stderr.write("kill_crosscheck: POSIX only (SIGKILL and POSIX pipes required)\n")
        return 2

    all_ok = True
    try:
        for sid in args.savers:
            ok, line = crosscheck_saver(sid)
            stream = sys.stdout if ok else sys.stderr
            stream.write(line + "\n")
            if not ok:
                all_ok = False
    except ToolError as exc:
        sys.stderr.write(f"kill_crosscheck: error: {exc}\n")
        return 2
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
