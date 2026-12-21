"""Simulated POSIX-style file descriptors layered on blackoutpy.vfs.Vfs."""

from dataclasses import dataclass
import errno
import os

from blackoutpy.errors import raise_tool_error
from blackoutpy.model import is_nonneg_int, split_path, validate_path
from blackoutpy.vfs import VfsUnsupportedError


FD_BASE = 2 ** 30
REFUSED_FLAG_NAMES = (
    "O_SYNC",
    "O_DSYNC",
    "O_RSYNC",
    "O_DIRECT",
    "O_NONBLOCK",
    "O_TMPFILE",
)
HARMLESS_FLAG_NAMES = (
    "O_CLOEXEC",
    "O_BINARY",
    "O_NOINHERIT",
    "O_NOCTTY",
    "O_NOFOLLOW",
    "O_LARGEFILE",
)


@dataclass
class _FdEntry:
    """Open descriptor state pointing at a Vfs inode or directory path."""

    is_dir: bool
    path: str
    inode: int | None
    readable: bool
    writable: bool
    append: bool
    position: int = 0


def _os_error(code, path=None):
    return OSError(code, os.strerror(code), path)


def _flag_bit(name):
    return getattr(os, name, 0)


def _validate_open_flags(flags):
    """Validate open flags and return (readable, writable, access_mode)."""
    if isinstance(flags, bool) or not isinstance(flags, int):
        raise TypeError(f"flags must be an int, got {type(flags).__name__}")

    matched = []
    for name in REFUSED_FLAG_NAMES:
        bit = _flag_bit(name)
        if bit and (flags & bit) == bit:
            matched.append(name)
    if matched:
        raise_tool_error(VfsUnsupportedError(
            f"open flag {', '.join(matched)} is not supported: it changes durability "
            "semantics or is unmodelled"
        ))

    harmless_mask = 0
    for name in HARMLESS_FLAG_NAMES:
        harmless_mask |= _flag_bit(name)

    supported_mask = (
        os.O_RDONLY
        | os.O_WRONLY
        | os.O_RDWR
        | os.O_CREAT
        | os.O_EXCL
        | os.O_TRUNC
        | os.O_APPEND
        | _flag_bit("O_DIRECTORY")
        | harmless_mask
    )
    unknown = flags & ~supported_mask
    if unknown:
        raise_tool_error(VfsUnsupportedError(f"unsupported open flag bits: {unknown:#x}"))

    access = flags & (os.O_RDONLY | os.O_WRONLY | os.O_RDWR)
    if access == os.O_RDONLY:
        readable, writable = True, False
    elif access == os.O_WRONLY:
        readable, writable = False, True
    elif access == os.O_RDWR:
        readable, writable = True, True
    else:
        raise_tool_error(VfsUnsupportedError(f"unsupported access mode flags: {access:#x}"))

    if (flags & os.O_TRUNC) and not writable:
        raise_tool_error(VfsUnsupportedError("O_TRUNC cannot be combined with O_RDONLY"))
    return readable, writable, access


class FakeFds:
    """Table of simulated descriptors allocated lowest-free starting at 2**30."""

    def __init__(self, vfs, fault=None):
        """Attach this descriptor table to a Vfs instance and optional FsyncFault."""
        self._vfs = vfs
        self._entries = {}
        self._fault = fault

    def is_fake(self, fd):
        """Return True if fd is an integer simulated descriptor allocated by this table."""
        return not isinstance(fd, bool) and isinstance(fd, int) and fd >= FD_BASE

    def _alloc_fd(self):
        fd = FD_BASE
        while fd in self._entries:
            fd += 1
        return fd

    def _get(self, fd):
        if isinstance(fd, bool) or not isinstance(fd, int):
            raise _os_error(errno.EBADF)
        entry = self._entries.get(fd)
        if entry is None:
            raise _os_error(errno.EBADF)
        return entry

    def _check_parent_exists(self, relpath):
        parent, _ = split_path(relpath)
        if parent == "":
            return
        cur = ""
        for part in parent.split("/"):
            cur = part if cur == "" else f"{cur}/{part}"
            found = self._vfs.lookup(cur)
            if found is None:
                raise _os_error(errno.ENOENT, relpath)
            if found[0] != "dir":
                raise _os_error(errno.ENOTDIR, relpath)

    def _open_existing(self, relpath, entry_info, flags, readable, writable):
        kind, inode = entry_info
        o_dir = _flag_bit("O_DIRECTORY")
        if kind == "dir":
            if writable:
                raise _os_error(errno.EISDIR, relpath)
            fd = self._alloc_fd()
            self._entries[fd] = _FdEntry(
                is_dir=True, path=relpath, inode=None, readable=True, writable=False, append=False
            )
            return fd

        if o_dir and (flags & o_dir):
            raise _os_error(errno.ENOTDIR, relpath)
        if (flags & os.O_CREAT) and (flags & os.O_EXCL):
            raise _os_error(errno.EEXIST, relpath)
        if flags & os.O_TRUNC:
            self._vfs.truncate(inode, 0)
        fd = self._alloc_fd()
        self._entries[fd] = _FdEntry(
            is_dir=False,
            path=relpath,
            inode=inode,
            readable=readable,
            writable=writable,
            append=bool(flags & os.O_APPEND),
        )
        return fd

    def open_path(self, relpath, flags):
        """Open a Vfs path (M3.1 form; '' for root) with POSIX flags and return its fake fd."""
        validate_path(relpath, allow_root=True, label="path")
        readable, writable, _ = _validate_open_flags(flags)
        existing = self._vfs.lookup(relpath)
        if existing is not None:
            return self._open_existing(relpath, existing, flags, readable, writable)

        self._check_parent_exists(relpath)
        o_dir = _flag_bit("O_DIRECTORY")
        if o_dir and (flags & o_dir):
            raise _os_error(errno.ENOENT, relpath)
        if not (flags & os.O_CREAT):
            raise _os_error(errno.ENOENT, relpath)

        inode = self._vfs.create(relpath)
        fd = self._alloc_fd()
        self._entries[fd] = _FdEntry(
            is_dir=False,
            path=relpath,
            inode=inode,
            readable=readable,
            writable=writable,
            append=bool(flags & os.O_APPEND),
        )
        return fd

    def read(self, fd, n):
        """Read up to n bytes from file descriptor fd and advance its position."""
        entry = self._get(fd)
        if entry.is_dir:
            raise _os_error(errno.EISDIR, entry.path)
        if not entry.readable:
            raise _os_error(errno.EBADF)
        if not is_nonneg_int(n):
            raise ValueError(f"n must be a non-negative int, got {n!r}")
        data = self._vfs.read(entry.inode, entry.position, n)
        entry.position += len(data)
        return data

    def write(self, fd, data):
        """Write bytes-like data to file descriptor fd (at EOF in append mode)."""
        entry = self._get(fd)
        if not entry.writable:
            raise _os_error(errno.EBADF)
        offset = self._vfs.size(entry.inode) if entry.append else entry.position
        written = self._vfs.write(entry.inode, offset, data)
        if written > 0:
            entry.position = offset + written
        return written

    def lseek(self, fd, pos, whence):
        """Move fd's position relative to SEEK_SET, SEEK_CUR, or SEEK_END."""
        entry = self._get(fd)
        if entry.is_dir:
            raise_tool_error(VfsUnsupportedError(
                "lseek on a directory descriptor is not supported: real systems return a "
                "position or EINVAL depending on the filesystem; fsync the directory instead"
            ))
        if isinstance(pos, bool) or not isinstance(pos, int):
            raise TypeError(f"pos must be an int, got {type(pos).__name__}")
        if whence == os.SEEK_SET:
            target = pos
        elif whence == os.SEEK_CUR:
            target = entry.position + pos
        elif whence == os.SEEK_END:
            target = self._vfs.size(entry.inode) + pos
        else:
            raise _os_error(errno.EINVAL)
        if target < 0:
            raise _os_error(errno.EINVAL)
        entry.position = target
        return target

    def ftruncate(self, fd, size):
        """Truncate fd's inode to size bytes without moving fd's position."""
        entry = self._get(fd)
        if entry.is_dir:
            raise _os_error(errno.EISDIR, entry.path)
        if not entry.writable:
            raise _os_error(errno.EBADF)
        self._vfs.truncate(entry.inode, size)

    def truncate(self, fd, length):
        """OS-level ftruncate/truncate on fd, matching host errno for read-only and negative."""
        entry = self._get(fd)
        if isinstance(length, bool) or not isinstance(length, int):
            raise TypeError(f"length must be an int, got {type(length).__name__}")
        if length < 0:
            raise _os_error(errno.EINVAL)
        if not entry.writable:
            ro_errno = errno.EACCES if os.name == "nt" else errno.EINVAL
            raise _os_error(ro_errno)
        if entry.is_dir:
            raise _os_error(errno.EISDIR, entry.path)
        self._vfs.truncate(entry.inode, length)

    def pread(self, fd, n, offset):
        """Read up to n bytes at offset without moving fd's position (POSIX semantics)."""
        entry = self._get(fd)
        if isinstance(offset, bool) or not isinstance(offset, int):
            raise TypeError(f"offset must be an int, got {type(offset).__name__}")
        if offset < 0:
            raise _os_error(errno.EINVAL)
        if entry.is_dir:
            raise _os_error(errno.EISDIR, entry.path)
        if not entry.readable:
            raise _os_error(errno.EBADF)
        if not is_nonneg_int(n):
            raise ValueError(f"n must be a non-negative int, got {n!r}")
        return self._vfs.read(entry.inode, offset, n)

    def pwrite(self, fd, data, offset):
        """Write data at offset without moving fd's position (ignores O_APPEND like Linux)."""
        entry = self._get(fd)
        if isinstance(offset, bool) or not isinstance(offset, int):
            raise TypeError(f"offset must be an int, got {type(offset).__name__}")
        if offset < 0:
            raise _os_error(errno.EINVAL)
        if not entry.writable:
            raise _os_error(errno.EBADF)
        if entry.append:
            raise_tool_error(VfsUnsupportedError("`os.pwrite` on a descriptor opened with O_APPEND is not supported inside a checked save: Linux appends and ignores the offset, other systems write at the offset; use os.write, or open the file without O_APPEND"))
        return self._vfs.write(entry.inode, offset, data)

    def fsync(self, fd):
        """Record fsync for a file descriptor or fsyncdir for a directory descriptor."""
        entry = self._get(fd)
        if entry.is_dir:
            self._vfs.fsyncdir(entry.path)
            return
        if self._fault is not None and self._fault.should_fail_next(entry.inode, entry.path):
            self._vfs.fsync(entry.inode, fail=True)
            raise self._fault.make_error()
        self._vfs.fsync(entry.inode)

    def fdatasync(self, fd):
        """Record fdatasync for a file descriptor or fsyncdir for a directory descriptor."""
        entry = self._get(fd)
        if entry.is_dir:
            self._vfs.fsyncdir(entry.path)
            return
        if self._fault is not None and self._fault.should_fail_next(entry.inode, entry.path):
            self._vfs.fdatasync(entry.inode, fail=True)
            raise self._fault.make_error()
        self._vfs.fdatasync(entry.inode)

    def close(self, fd):
        """Close simulated descriptor fd (EBADF if unknown or already closed)."""
        self._get(fd)
        del self._entries[fd]

    def size_of(self, fd):
        """Return the current volatile size in bytes of file descriptor fd."""
        entry = self._get(fd)
        if entry.is_dir:
            raise _os_error(errno.EISDIR, entry.path)
        return self._vfs.size(entry.inode)

    def check_open(self, fd):
        """Validate that fd is an open simulated descriptor, raising EBADF otherwise."""
        self._get(fd)

    def stat_info(self, fd):
        """Return (is_dir, inode) for open simulated descriptor fd, raising EBADF otherwise."""
        entry = self._get(fd)
        return entry.is_dir, entry.inode
