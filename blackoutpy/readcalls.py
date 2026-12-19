"""Modelled read-only observation calls and os.makedirs over the volatile Vfs."""

import errno
import os
import stat

from blackoutpy.errors import UnsupportedCallError, raise_tool_error
from blackoutpy.model import split_path


READ_MODELED_NAMES = (
    "os.stat",
    "os.lstat",
    "os.fstat",
    "os.listdir",
    "os.access",
    "os.makedirs",
    "os.path.exists",
    "os.path.lexists",
    "os.path.isfile",
    "os.path.isdir",
    "os.path.islink",
    "os.path.getsize",
)


def _os_error(code, path=None):
    return OSError(code, os.strerror(code), path)


def _reject_outside(path, root):
    raise_tool_error(UnsupportedCallError(
        f"write access outside the virtual root is not allowed: {path!r} "
        f"(save under {root!r} instead)"
    ))


def _reject_arg(call_name, arg_name):
    raise_tool_error(UnsupportedCallError(
        f"`{call_name}` argument {arg_name} is not supported inside a checked save: "
        "pass a plain path under the virtual root instead"
    ))


def _make_stat_result(kind, inode, size):
    if kind == "dir":
        mode = stat.S_IFDIR | 0o755
        st_ino = 0
        st_size = 0
    else:
        mode = stat.S_IFREG | 0o644
        st_ino = inode
        st_size = size
    return os.stat_result(
        (mode, st_ino, 0, 1, 0, 0, st_size, 0, 0, 0),
        {"st_atime_ns": 0, "st_mtime_ns": 0, "st_ctime_ns": 0},
    )


def _resolve_entry(vfs, rel, caller_path):
    """Return ('file', inode) or ('dir', None), raising ENOENT or ENOTDIR with caller_path."""
    if rel == "":
        return ("dir", None)
    parent, _ = split_path(rel)
    if parent != "":
        cur = ""
        for part in parent.split("/"):
            cur = part if cur == "" else f"{cur}/{part}"
            found = vfs.lookup(cur)
            if found is None:
                raise _os_error(errno.ENOENT, caller_path)
            if found[0] != "dir":
                raise _os_error(errno.ENOTDIR, caller_path)
    entry = vfs.lookup(rel)
    if entry is None:
        raise _os_error(errno.ENOENT, caller_path)
    return entry


def _lookup_quiet(vfs, rel):
    if rel == "":
        return ("dir", None)
    return vfs.lookup(rel)


def _is_int_fd(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _make_stat_fn(call_name, vfs, root, map_path, orig_fn, *, accept_follow_symlinks=False):
    def _stat(path, *, dir_fd=None, follow_symlinks=True):
        if dir_fd is not None:
            _reject_arg(call_name, "dir_fd")
        if _is_int_fd(path):
            raise_tool_error(UnsupportedCallError(
                f"`{call_name}` with a descriptor argument is not supported inside a checked save: "
                "use os.fstat(fd) or pass a path instead"
            ))
        rel = map_path(path, root)
        if rel is None:
            if accept_follow_symlinks:
                return orig_fn(path, follow_symlinks=follow_symlinks)
            return orig_fn(path)
        kind, inode = _resolve_entry(vfs, rel, os.fspath(path))
        size = 0 if kind == "dir" else vfs.size(inode)
        return _make_stat_result(kind, inode, size)

    return _stat


def _make_fstat_fn(vfs, fds, orig_fn):
    def _fstat(fd):
        if not fds.is_fake(fd):
            return orig_fn(fd)
        # FakeFds has no public stat accessor yet; _get validates liveness and returns _FdEntry.
        entry = fds._get(fd)  # noqa: SLF001
        if entry.is_dir:
            return _make_stat_result("dir", 0, 0)
        return _make_stat_result("file", entry.inode, vfs.size(entry.inode))

    return _fstat


def _make_listdir_fn(vfs, root, map_path, orig_fn):
    def _listdir(path="."):
        if _is_int_fd(path):
            raise_tool_error(UnsupportedCallError(
                "`os.listdir` with a descriptor argument is not supported inside a checked save: "
                "pass a directory path instead"
            ))
        target = os.getcwd() if path is None else path
        rel = map_path(target, root)
        if rel is None:
            return orig_fn(path)
        caller = os.fspath(target)
        kind, _ = _resolve_entry(vfs, rel, caller)
        if kind != "dir":
            raise _os_error(errno.ENOTDIR, caller)
        return vfs.listdir(rel)

    return _listdir


def _make_access_fn(vfs, root, map_path, orig_fn):
    def _access(path, mode, *, dir_fd=None, effective_ids=False, follow_symlinks=True):
        if dir_fd is not None:
            _reject_arg("os.access", "dir_fd")
        if effective_ids:
            _reject_arg("os.access", "effective_ids")
        if follow_symlinks is False:
            _reject_arg("os.access", "follow_symlinks=False")
        rel = map_path(path, root)
        if rel is None:
            return orig_fn(path, mode)
        entry = _lookup_quiet(vfs, rel)
        if entry is None:
            return False
        kind, _ = entry
        if (mode & os.X_OK) and kind != "dir":
            return False
        return True

    return _access


def _make_makedirs_fn(vfs, root, map_path):
    def _makedirs(name, mode=0o777, exist_ok=False):
        del mode
        rel = map_path(name, root)
        if rel is None:
            _reject_outside(name, root)
        caller = os.fspath(name)
        if rel == "":
            if exist_ok:
                return None
            raise _os_error(errno.EEXIST, caller)
        parts = rel.split("/")
        cur = ""
        for idx, part in enumerate(parts):
            cur = part if cur == "" else f"{cur}/{part}"
            is_last = idx == len(parts) - 1
            entry = vfs.lookup(cur)
            if entry is not None:
                kind, _ = entry
                if is_last:
                    if kind == "dir" and exist_ok:
                        return None
                    raise _os_error(errno.EEXIST, caller)
                if kind != "dir":
                    raise _os_error(errno.ENOTDIR, caller)
            else:
                vfs.mkdir(cur)
        return None

    return _makedirs


def _make_predicate_fn(vfs, root, map_path, orig_fn, check):
    def _pred(path):
        if _is_int_fd(path):
            return orig_fn(path)
        rel = map_path(path, root)
        if rel is None:
            return orig_fn(path)
        return check(_lookup_quiet(vfs, rel))

    return _pred


def _make_getsize_fn(vfs, root, map_path, orig_fn):
    def _getsize(path):
        if _is_int_fd(path):
            return orig_fn(path)
        rel = map_path(path, root)
        if rel is None:
            return orig_fn(path)
        kind, inode = _resolve_entry(vfs, rel, os.fspath(path))
        return 0 if kind == "dir" else vfs.size(inode)

    return _getsize


def build_read_replacements(vfs, fds, root, orig, map_path):
    """Build replacements for modelled read-only observation calls and os.makedirs."""
    return {
        "os.stat": _make_stat_fn(
            "os.stat", vfs, root, map_path, orig["os.stat"], accept_follow_symlinks=True
        ),
        "os.lstat": _make_stat_fn("os.lstat", vfs, root, map_path, orig["os.lstat"]),
        "os.fstat": _make_fstat_fn(vfs, fds, orig["os.fstat"]),
        "os.listdir": _make_listdir_fn(vfs, root, map_path, orig["os.listdir"]),
        "os.access": _make_access_fn(vfs, root, map_path, orig["os.access"]),
        "os.makedirs": _make_makedirs_fn(vfs, root, map_path),
        "os.path.exists": _make_predicate_fn(
            vfs, root, map_path, orig["os.path.exists"], lambda e: e is not None
        ),
        "os.path.lexists": _make_predicate_fn(
            vfs, root, map_path, orig["os.path.lexists"], lambda e: e is not None
        ),
        "os.path.isfile": _make_predicate_fn(
            vfs, root, map_path, orig["os.path.isfile"], lambda e: e is not None and e[0] == "file"
        ),
        "os.path.isdir": _make_predicate_fn(
            vfs, root, map_path, orig["os.path.isdir"], lambda e: e is not None and e[0] == "dir"
        ),
        "os.path.islink": _make_predicate_fn(
            vfs, root, map_path, orig["os.path.islink"], lambda _e: False
        ),
        "os.path.getsize": _make_getsize_fn(vfs, root, map_path, orig["os.path.getsize"]),
    }
