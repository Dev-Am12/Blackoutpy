"""Modelled read-only observation calls and os.makedirs over the volatile Vfs."""

import errno
import os
import stat

from blackoutpy.errors import UnsupportedCallError, raise_tool_error, reject_outside_root
from blackoutpy.model import split_path


READ_MODELED_NAMES = (
    "os.stat",
    "os.lstat",
    "os.fstat",
    "os.listdir",
    "os.scandir",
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
    reject_outside_root(path, root)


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
    extra = {"st_atime_ns": 0, "st_mtime_ns": 0, "st_ctime_ns": 0}
    if hasattr(os.stat_result, "st_flags"):  # macOS and BSD only; unknown keys are rejected elsewhere
        extra["st_flags"] = 0
    return os.stat_result((mode, st_ino, 0, 1, 0, 0, st_size, 0, 0, 0), extra)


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
        is_dir, inode = fds.stat_info(fd)
        if is_dir:
            return _make_stat_result("dir", 0, 0)
        return _make_stat_result("file", inode, vfs.size(inode))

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


class _VirtualDirEntry:
    """Snapshot os.DirEntry-like object returned by modelled os.scandir()."""

    def __init__(self, name, path, kind, inode, stat_result):
        self.name = name
        self.path = path
        self._kind = kind
        self._inode = inode
        self._stat = stat_result

    def __fspath__(self):
        return self.path

    def is_dir(self, *, follow_symlinks=True):
        del follow_symlinks
        return self._kind == "dir"

    def is_file(self, *, follow_symlinks=True):
        del follow_symlinks
        return self._kind == "file"

    def is_symlink(self):
        return False

    def stat(self, *, follow_symlinks=True):
        del follow_symlinks
        return self._stat

    def inode(self):
        return 0 if self._kind == "dir" else self._inode

    def __repr__(self):
        return f"<DirEntry {self.name!r}>"


class _VirtualScandirIterator:
    """Iterator and context manager over a sorted snapshot of _VirtualDirEntry items."""

    def __init__(self, entries):
        self._entries = entries
        self._index = 0
        self._closed = False

    def __iter__(self):
        return self

    def __next__(self):
        if self._closed or self._index >= len(self._entries):
            raise StopIteration
        entry = self._entries[self._index]
        self._index += 1
        return entry

    def close(self):
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
        return False


def _make_scandir_fn(vfs, root, map_path, orig_fn):
    def _scandir(path="."):
        if _is_int_fd(path):
            raise_tool_error(UnsupportedCallError(
                "`os.scandir` with a descriptor argument is not supported inside a checked save: "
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
        entries = []
        for name in vfs.listdir(rel):
            child_rel = name if rel == "" else f"{rel}/{name}"
            child = vfs.lookup(child_rel)
            if child is None:
                continue
            ckind, cinode = child
            size = 0 if ckind == "dir" else vfs.size(cinode)
            st = _make_stat_result(ckind, cinode, size)
            entries.append(_VirtualDirEntry(name, os.path.join(caller, name), ckind, cinode, st))
        return _VirtualScandirIterator(entries)

    return _scandir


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


def _lookup_fd_quiet(fds, fd):
    try:
        is_dir, inode = fds.stat_info(fd)
    except OSError:
        return None
    return ("dir" if is_dir else "file", inode)


def _real_fd_entry(orig_fstat, fd):
    try:
        st = orig_fstat(fd)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode):
        return ("dir", st.st_ino)
    if stat.S_ISREG(st.st_mode):
        return ("file", st.st_ino)
    return ("other", st.st_ino)


def _make_predicate_fn(vfs, fds, root, map_path, orig_fn, orig_fstat, check):
    def _pred(path):
        if _is_int_fd(path):
            if fds.is_fake(path):
                return check(_lookup_fd_quiet(fds, path))
            # Use orig_fstat so genericpath.exists/isfile/isdir do not hit patched os.stat(fd).
            return check(_real_fd_entry(orig_fstat, path))
        rel = map_path(path, root)
        if rel is None:
            return orig_fn(path)
        return check(_lookup_quiet(vfs, rel))

    return _pred


def _make_getsize_fn(vfs, fds, root, map_path, orig_fn, orig_fstat):
    def _getsize(path):
        if _is_int_fd(path):
            if fds.is_fake(path):
                is_dir, inode = fds.stat_info(path)
                return 0 if is_dir else vfs.size(inode)
            return orig_fstat(path).st_size
        rel = map_path(path, root)
        if rel is None:
            return orig_fn(path)
        kind, inode = _resolve_entry(vfs, rel, os.fspath(path))
        return 0 if kind == "dir" else vfs.size(inode)

    return _getsize


def build_read_replacements(vfs, fds, root, orig, map_path):
    """Build replacements for modelled read-only observation calls and os.makedirs."""
    orig_fstat = orig["os.fstat"]
    return {
        "os.stat": _make_stat_fn(
            "os.stat", vfs, root, map_path, orig["os.stat"], accept_follow_symlinks=True
        ),
        "os.lstat": _make_stat_fn("os.lstat", vfs, root, map_path, orig["os.lstat"]),
        "os.fstat": _make_fstat_fn(vfs, fds, orig_fstat),
        "os.listdir": _make_listdir_fn(vfs, root, map_path, orig["os.listdir"]),
        "os.scandir": _make_scandir_fn(vfs, root, map_path, orig["os.scandir"]),
        "os.access": _make_access_fn(vfs, root, map_path, orig["os.access"]),
        "os.makedirs": _make_makedirs_fn(vfs, root, map_path),
        "os.path.exists": _make_predicate_fn(
            vfs, fds, root, map_path, orig["os.path.exists"], orig_fstat, lambda e: e is not None
        ),
        "os.path.lexists": _make_predicate_fn(
            vfs, fds, root, map_path, orig["os.path.lexists"], orig_fstat, lambda e: e is not None
        ),
        "os.path.isfile": _make_predicate_fn(
            vfs, fds, root, map_path, orig["os.path.isfile"], orig_fstat, lambda e: e is not None and e[0] == "file"
        ),
        "os.path.isdir": _make_predicate_fn(
            vfs, fds, root, map_path, orig["os.path.isdir"], orig_fstat, lambda e: e is not None and e[0] == "dir"
        ),
        "os.path.islink": _make_predicate_fn(
            vfs, fds, root, map_path, orig["os.path.islink"], orig_fstat, lambda _e: False
        ),
        "os.path.getsize": _make_getsize_fn(vfs, fds, root, map_path, orig["os.path.getsize"], orig_fstat),
    }


def _bump_accepted(accepted, name):
    accepted[name] = accepted.get(name, 0) + 1


def _extract_fd(fd_or_obj):
    if _is_int_fd(fd_or_obj):
        return fd_or_obj
    fileno = getattr(fd_or_obj, "fileno", None)
    if callable(fileno):
        return fileno()
    return None


def build_accepted_replacements(vfs, fds, root, map_path, accepted):
    """Build no-op replacements for the fixed ACCEPTED, NOT MODELLED calls."""
    def _make_path_accepted(call_name, key):
        def _fn(path, *args, dir_fd=None, follow_symlinks=True, **kwargs):
            del args, follow_symlinks, kwargs
            if dir_fd is not None:
                _reject_arg(call_name, "dir_fd")
            if _is_int_fd(path):
                if not fds.is_fake(path):
                    _reject_outside(path, root)
                fds.check_open(path)
                _bump_accepted(accepted, key)
                return None
            rel = map_path(path, root)
            if rel is None:
                _reject_outside(path, root)
            _resolve_entry(vfs, rel, os.fspath(path))
            _bump_accepted(accepted, key)
            return None

        return _fn

    def _make_fd_accepted(call_name, key):
        def _fn(fd_or_obj, *_args, **_kwargs):
            fd_int = _extract_fd(fd_or_obj)
            if fd_int is None or not fds.is_fake(fd_int):
                raise_tool_error(UnsupportedCallError(
                    f"`{call_name}` on a real descriptor is not allowed inside a checked save"
                ))
            fds.check_open(fd_int)
            _bump_accepted(accepted, key)
            return None

        return _fn

    return {
        "os.chmod": _make_path_accepted("os.chmod", "chmod"),
        "os.fchmod": _make_fd_accepted("os.fchmod", "fchmod"),
        "os.utime": _make_path_accepted("os.utime", "utime"),
        "fcntl.flock": _make_fd_accepted("fcntl.flock", "flock"),
        "fcntl.lockf": _make_fd_accepted("fcntl.lockf", "lockf"),
    }
