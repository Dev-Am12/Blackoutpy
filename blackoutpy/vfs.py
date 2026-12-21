"""Volatile in-memory virtual disk and operation-log recorder (docs/MODEL.md 3.1-3.2)."""

import copy
import errno
import ntpath
import os
import sys
import sysconfig

from blackoutpy.errors import UnsupportedCallError, raise_tool_error
from blackoutpy.model import OpLogError, is_nonneg_int, split_path, validate_path


MAX_FILE_SIZE = 64 * 1024 * 1024
MAX_TOTAL_WRITTEN = 16 * 1024 * 1024
MAX_RECORDED_CALLS = 100_000

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))


def _stdlib_dirs():
    paths = sysconfig.get_paths()
    found = []
    for candidate in (paths.get("stdlib"), paths.get("platstdlib"), sys.prefix):
        if candidate and candidate not in found:
            found.append(candidate)
    return tuple(found)


_STDLIB_DIRS = _stdlib_dirs()


def _normalize_dir_prefix(raw, mod, is_win):
    text = raw.replace("/", "\\") if is_win else raw.replace("\\", "/")
    norm = mod.normpath(text)
    return norm.lower() if is_win else norm


def _is_skipped_frame(filename, *, path_mod=None, pkg_dir=None, stdlib_dirs=None):
    """Return True if filename belongs to blackoutpy, the stdlib, or frozen import frames."""
    if not filename or filename.startswith("<frozen "):
        return True
    mod = os.path if path_mod is None else path_mod
    is_win = mod is ntpath or getattr(mod, "sep", "/") == "\\"
    sep = "\\" if is_win else "/"
    norm_file = _normalize_dir_prefix(filename, mod, is_win)
    roots = (_PKG_DIR if pkg_dir is None else pkg_dir,) + (
        _STDLIB_DIRS if stdlib_dirs is None else tuple(stdlib_dirs)
    )
    for root in roots:
        norm_root = _normalize_dir_prefix(root, mod, is_win)
        prefix = norm_root if norm_root.endswith(sep) else norm_root + sep
        if norm_file == norm_root or norm_file.startswith(prefix):
            return True
    return False


def _capture_call_site():
    """Return (basename, lineno, funcname) of the first frame outside blackoutpy and stdlib."""
    frame = sys._getframe(1)
    while frame is not None:
        filename = frame.f_code.co_filename
        if not _is_skipped_frame(filename):
            return (os.path.basename(filename), frame.f_lineno, frame.f_code.co_name)
        frame = frame.f_back
    return ("<unknown>", 0, "<unknown>")


class VfsUnsupportedError(UnsupportedCallError):
    """Raised for operations outside the persistence model (for example directory rename)."""


def _os_error(code, path=None):
    return OSError(code, os.strerror(code), path)


def _require_nonneg_int(value, label):
    if not is_nonneg_int(value):
        raise ValueError(f"{label} must be a non-negative int, got {value!r}")
    return value


def _to_bytes(data, label):
    if isinstance(data, bytes):
        return data
    if isinstance(data, (bytearray, memoryview)):
        return bytes(data)
    raise TypeError(f"{label} must be bytes-like, got {type(data).__name__}")


def _init_setup(dirs, files):
    """Validate setup dirs and files per M3.1 and M3.3, returning initial Vfs state."""
    seen_dirs = set()
    setup_dirs = []
    entries = {}
    for raw_dir in dirs:
        dpath = validate_path(raw_dir, allow_root=False, label="setup.dirs entry")
        if dpath in seen_dirs:
            raise OpLogError(f"duplicate directory {dpath!r} in setup.dirs (M3.3)")
        parent, name = split_path(dpath)
        if parent != "" and parent not in seen_dirs:
            raise OpLogError(
                f"directory {dpath!r} listed before parent {parent!r} in setup.dirs (M3.3)"
            )
        seen_dirs.add(dpath)
        setup_dirs.append(dpath)
        entries[(parent, name)] = ("dir", None)

    raw_files = {} if files is None else dict(files)
    inodes = {}
    setup_files = []
    for inode_id, path in enumerate(sorted(raw_files.keys()), start=1):
        validate_path(path, allow_root=False, label="setup.files path")
        if path in seen_dirs:
            raise OpLogError(f"setup.files path {path!r} collides with a directory (M3.3)")
        parent, name = split_path(path)
        if parent != "" and parent not in seen_dirs:
            raise OpLogError(
                f"setup.files path {path!r} missing parent dir {parent!r} (M3.3)"
            )
        content = _to_bytes(raw_files[path], f"setup.files[{path!r}]")
        entries[(parent, name)] = ("file", inode_id)
        inodes[inode_id] = bytearray(content)
        setup_files.append((path, content))

    return tuple(setup_dirs), tuple(setup_files), entries, inodes


class Vfs:
    """Volatile POSIX-style virtual filesystem that records a MODEL.md 3.1 operation log."""

    def __init__(self, dirs=(), files=None):
        """Initialise the durable setup and volatile view using M3.3 inode numbering."""
        setup_dirs, setup_files, entries, inodes = _init_setup(dirs, files)
        self._setup_dirs = setup_dirs
        self._setup_files = setup_files
        self._entries = entries
        self._inodes = inodes
        self._next_inode = len(setup_files) + 1
        self._total_written = 0
        self._calls = []
        self._sites = {}
        self._read_trap = None

    def set_read_trap(self, trap):
        """Attach or clear a ReadTrap notified on read, size, lookup, and listdir."""
        self._read_trap = trap

    def ensure_setup_dir(self, name):
        """Add a durable empty top-level directory to setup without emitting a mkdir call."""
        validate_path(name, allow_root=False, label="setup.dirs entry")
        parent, entry_name = split_path(name)
        if parent != "":
            raise OpLogError(f"ensure_setup_dir requires a top-level directory, got {name!r}")
        if (parent, entry_name) in self._entries:
            return False
        self._setup_dirs = self._setup_dirs + (name,)
        self._entries[(parent, entry_name)] = ("dir", None)
        return True

    def _check_call_cap(self):
        if len(self._calls) >= MAX_RECORDED_CALLS:
            raise_tool_error(VfsUnsupportedError(
                f"the code under test recorded more than {MAX_RECORDED_CALLS} calls in one run; "
                "reduce the number of operations"
            ))

    def _require_inode(self, inode):
        if isinstance(inode, bool) or not isinstance(inode, int) or inode not in self._inodes:
            raise _os_error(errno.EBADF)
        return self._inodes[inode]

    def _walk_parent(self, path):
        parent, name = split_path(path)
        if parent == "":
            return parent, name
        cur_dir = ""
        for part in parent.split("/"):
            entry = self._entries.get((cur_dir, part))
            if entry is None:
                raise _os_error(errno.ENOENT, path)
            if entry[0] != "dir":
                raise _os_error(errno.ENOTDIR, path)
            cur_dir = part if cur_dir == "" else f"{cur_dir}/{part}"
        return parent, name

    def _require_dir(self, dpath):
        if dpath == "":
            return
        parent, name = self._walk_parent(dpath)
        entry = self._entries.get((parent, name))
        if entry is None:
            raise _os_error(errno.ENOENT, dpath)
        if entry[0] != "dir":
            raise _os_error(errno.ENOTDIR, dpath)

    def _append_call(self, call):
        self._check_call_cap()
        self._calls.append(call)

    def create(self, path):
        """Create an empty regular file at path and return its new inode id."""
        validate_path(path, allow_root=False, label="path")
        parent, name = self._walk_parent(path)
        if (parent, name) in self._entries:
            raise _os_error(errno.EEXIST, path)
        self._check_call_cap()
        inode = self._next_inode
        self._next_inode += 1
        self._entries[(parent, name)] = ("file", inode)
        self._inodes[inode] = bytearray()
        self._calls.append({"call": "create", "path": path, "inode": inode})
        return inode

    def mkdir(self, path):
        """Create an empty directory at path."""
        if path == "":
            raise _os_error(errno.EEXIST, path)
        validate_path(path, allow_root=False, label="path")
        parent, name = self._walk_parent(path)
        if (parent, name) in self._entries:
            raise _os_error(errno.EEXIST, path)
        self._check_call_cap()
        self._entries[(parent, name)] = ("dir", None)
        self._calls.append({"call": "mkdir", "path": path})

    def unlink(self, path):
        """Remove a regular file name without deleting its inode data."""
        if path == "":
            raise _os_error(errno.EISDIR, path)
        validate_path(path, allow_root=False, label="path")
        parent, name = self._walk_parent(path)
        entry = self._entries.get((parent, name))
        if entry is None:
            raise _os_error(errno.ENOENT, path)
        if entry[0] == "dir":
            raise _os_error(errno.EISDIR, path)
        self._check_call_cap()
        del self._entries[(parent, name)]
        self._calls.append({"call": "unlink", "path": path})

    def rmdir(self, path):
        """Remove an empty directory at path."""
        if path == "":
            if any(d == "" for d, _ in self._entries):
                raise _os_error(errno.ENOTEMPTY, path)
            raise _os_error(errno.EBUSY, path)
        validate_path(path, allow_root=False, label="path")
        parent, name = self._walk_parent(path)
        entry = self._entries.get((parent, name))
        if entry is None:
            raise _os_error(errno.ENOENT, path)
        if entry[0] != "dir":
            raise _os_error(errno.ENOTDIR, path)
        if any(d == path for d, _ in self._entries):
            raise _os_error(errno.ENOTEMPTY, path)
        self._check_call_cap()
        del self._entries[(parent, name)]
        self._calls.append({"call": "rmdir", "path": path})

    def rename(self, src, dst):
        """Atomically rename a regular file from src to dst (M3.5)."""
        if src == "":
            raise VfsUnsupportedError(
                f"rename of a directory ({src!r} to {dst!r}) is not supported: "
                "directory renames are not modelled"
            )
        validate_path(src, allow_root=False, label="src")
        if dst != "":
            validate_path(dst, allow_root=False, label="dst")
        src_parent, src_name = self._walk_parent(src)
        src_entry = self._entries.get((src_parent, src_name))
        if src_entry is None:
            raise _os_error(errno.ENOENT, src)
        if src_entry[0] == "dir":
            raise VfsUnsupportedError(
                f"rename of a directory ({src!r} to {dst!r}) is not supported: "
                "directory renames are not modelled"
            )
        if dst == "":
            raise _os_error(errno.EISDIR, dst)
        dst_parent, dst_name = self._walk_parent(dst)
        dst_entry = self._entries.get((dst_parent, dst_name))
        if dst_entry is not None and dst_entry[0] == "dir":
            raise _os_error(errno.EISDIR, dst)
        self._check_call_cap()
        del self._entries[(src_parent, src_name)]
        self._entries[(dst_parent, dst_name)] = src_entry
        self._calls.append({"call": "rename", "src": src, "dst": dst})

    def write(self, inode, offset, data):
        """Write bytes to inode at offset, zero-padding any gap (M3.6)."""
        buf = self._require_inode(inode)
        _require_nonneg_int(offset, "offset")
        payload = _to_bytes(data, "data")
        if not payload:
            return 0
        end = offset + len(payload)
        if end > MAX_FILE_SIZE:
            raise_tool_error(VfsUnsupportedError(
                f"the code under test exceeded the maximum file size of 64 MiB "
                f"(offset {offset}, length {len(payload)}); use a smaller file or offset"
            ))
        if self._total_written + len(payload) > MAX_TOTAL_WRITTEN:
            raise_tool_error(VfsUnsupportedError(
                "the code under test wrote more than 16 MiB in one run; "
                "use a smaller value in old and new"
            ))
        self._check_call_cap()
        if len(buf) < offset:
            buf.extend(b"\x00" * (offset - len(buf)))
        if len(buf) < end:
            buf.extend(b"\x00" * (end - len(buf)))
        buf[offset:end] = payload
        self._total_written += len(payload)
        self._calls.append({
            "call": "write",
            "inode": inode,
            "offset": offset,
            "data": {"hex": payload.hex()},
        })
        return len(payload)

    def truncate(self, inode, size):
        """Resize inode to size bytes (shrinking or zero-extending); always recorded."""
        buf = self._require_inode(inode)
        _require_nonneg_int(size, "size")
        if size > MAX_FILE_SIZE:
            raise_tool_error(VfsUnsupportedError(
                f"the code under test exceeded the maximum file size of 64 MiB "
                f"(truncate size {size}); use a smaller size"
            ))
        self._check_call_cap()
        if size < len(buf):
            del buf[size:]
        elif size > len(buf):
            buf.extend(b"\x00" * (size - len(buf)))
        self._calls.append({"call": "truncate", "inode": inode, "size": size})

    def read(self, inode, offset, n):
        """Read up to n bytes from inode starting at offset."""
        buf = self._require_inode(inode)
        _require_nonneg_int(offset, "offset")
        _require_nonneg_int(n, "n")
        if self._read_trap is not None:
            self._read_trap.on_inode_read(inode)
        return bytes(buf[offset : offset + n])

    def size(self, inode):
        """Return the current volatile size in bytes of inode."""
        buf = self._require_inode(inode)
        if self._read_trap is not None:
            self._read_trap.on_inode_read(inode)
        return len(buf)

    def _record_sync(self, kind, inode, fail):
        self._require_inode(inode)
        if not isinstance(fail, bool):
            raise ValueError(f"fail must be a bool, got {fail!r}")
        call = {"call": kind, "inode": inode}
        if fail:
            call["fail"] = True
        idx = len(self._calls)
        self._append_call(call)
        self._sites[idx] = _capture_call_site()

    def fsync(self, inode, fail=False):
        """Record an fsync barrier on inode (never raises for fail=True)."""
        self._record_sync("fsync", inode, fail)

    def fdatasync(self, inode, fail=False):
        """Record an fdatasync barrier on inode (never raises for fail=True)."""
        self._record_sync("fdatasync", inode, fail)

    def fsyncdir(self, path):
        """Record a directory barrier on path (root is '')."""
        validate_path(path, allow_root=True, label="path")
        self._require_dir(path)
        idx = len(self._calls)
        self._append_call({"call": "fsyncdir", "path": path})
        self._sites[idx] = _capture_call_site()

    def ack(self, token):
        """Record an acknowledgement marker with a non-empty string token (M3.20)."""
        if not isinstance(token, str) or not token:
            raise ValueError(f"ack token must be a non-empty string, got {token!r}")
        self._append_call({"call": "ack", "token": token})

    def lookup(self, path):
        """Return ('file', inode), ('dir', None), or None for path."""
        validate_path(path, allow_root=True, label="path")
        if path == "":
            return ("dir", None)
        parent, name = split_path(path)
        cur_dir = ""
        if parent != "":
            for part in parent.split("/"):
                entry = self._entries.get((cur_dir, part))
                if entry is None or entry[0] != "dir":
                    if self._read_trap is not None:
                        self._read_trap.on_lookup(path, None)
                    return None
                cur_dir = part if cur_dir == "" else f"{cur_dir}/{part}"
        entry = self._entries.get((parent, name))
        if self._read_trap is not None:
            self._read_trap.on_lookup(path, entry[0] if entry is not None else None)
        return entry

    def listdir(self, path):
        """Return the sorted list of entry names inside directory path (root is '')."""
        validate_path(path, allow_root=True, label="path")
        self._require_dir(path)
        if self._read_trap is not None:
            self._read_trap.on_listdir(path)
        return sorted(name for d, name in self._entries if d == path)

    def oplog(self):
        """Return a fresh, independent MODEL.md 3.1 operation-log dict."""
        return {
            "setup": {
                "dirs": list(self._setup_dirs),
                "files": {path: {"hex": data.hex()} for path, data in self._setup_files},
            },
            "calls": [copy.deepcopy(call) for call in self._calls],
        }

    def sites(self):
        """Return a tuple aligned with oplog()['calls'] holding barrier call sites or None."""
        return tuple(self._sites.get(i) for i in range(len(self._calls)))
