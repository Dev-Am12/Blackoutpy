"""CPython C-buffered VirtualRaw and open_virtual matching io.FileIO / io.open."""

import errno
import io
import os
import warnings

from blackoutpy.errors import raise_tool_error
from blackoutpy.vfs import VfsUnsupportedError


VIRTUAL_BUFFER_SIZE = 8192


def _parse_mode(mode):
    """Validate an open() mode string using CPython's exact rules and messages."""
    if not isinstance(mode, str):
        raise TypeError(f"open() argument 'mode' must be str, not {type(mode).__name__}")
    creating = reading = writing = appending = updating = text = binary = False
    for ch in mode:
        if ch == "x":
            if creating:
                raise ValueError(f"invalid mode: {mode!r}")
            creating = True
        elif ch == "r":
            if reading:
                raise ValueError(f"invalid mode: {mode!r}")
            reading = True
        elif ch == "w":
            if writing:
                raise ValueError(f"invalid mode: {mode!r}")
            writing = True
        elif ch == "a":
            if appending:
                raise ValueError(f"invalid mode: {mode!r}")
            appending = True
        elif ch == "+":
            if updating:
                raise ValueError(f"invalid mode: {mode!r}")
            updating = True
        elif ch == "t":
            if text:
                raise ValueError(f"invalid mode: {mode!r}")
            text = True
        elif ch == "b":
            if binary:
                raise ValueError(f"invalid mode: {mode!r}")
            binary = True
        else:
            raise ValueError(f"invalid mode: {mode!r}")

    if text and binary:
        raise ValueError("can't have text and binary mode at once")
    count = creating + reading + writing + appending
    if count > 1:
        raise ValueError("must have exactly one of create/read/write/append mode")
    if count == 0:
        raise ValueError(
            "Must have exactly one of create/read/write/append mode and at most one plus"
        )
    return creating, reading, writing, appending, updating, text, binary


def _flags_for_mode(creating, reading, writing, appending, updating=False):
    """Compute platform open flags matching CPython's FileIO."""
    if updating or (reading and (writing or appending or creating)):
        flags = os.O_RDWR
    elif writing or appending or creating:
        flags = os.O_WRONLY
    else:
        flags = os.O_RDONLY

    if creating:
        flags |= os.O_CREAT | os.O_EXCL
    elif writing and not reading:
        flags |= os.O_CREAT | os.O_TRUNC
    elif appending and not reading:
        flags |= os.O_CREAT | os.O_APPEND

    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOINHERIT", 0)
    return flags


def _raw_mode_string(creating, reading, writing, appending, updating):
    """Return io.FileIO's canonical .mode string for the given mode flags."""
    if creating:
        return "xb+" if updating else "xb"
    if reading:
        return "rb+" if updating else "rb"
    if writing:
        return "rb+" if updating else "wb"
    return "ab+" if updating else "ab"


def _close_quietly(fds, fd):
    try:
        fds.close(fd)
    except OSError:
        pass


class VirtualRaw(io.RawIOBase):
    """Raw binary stream over a simulated FakeFds descriptor (FileIO contract)."""

    def __init__(self, fds, fd, mode="rb", closefd=True):
        """Wrap an open simulated descriptor using a FileIO-compatible mode string."""
        self._fds = fds
        self._fd = fd
        self._closefd = bool(closefd)
        self._readable = False
        self._writable = False
        self._mode = ""
        self.name = fd

        try:
            creating, reading, writing, appending, updating, text, _ = _parse_mode(mode)
            if text:
                raise ValueError(f"invalid mode: {mode!r}")
            if not fds.is_fake(fd):
                raise_tool_error(VfsUnsupportedError("expected a simulated descriptor"))
            self._readable = reading or updating
            self._writable = creating or writing or appending or updating
            self._mode = _raw_mode_string(creating, reading, writing, appending, updating)
            is_dir, _ = fds.stat_info(fd)
            if is_dir:
                raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), fd)
            if appending:
                fds.lseek(fd, 0, os.SEEK_END)
        except BaseException:
            if self._closefd and fds.is_fake(fd):
                _close_quietly(fds, fd)
            super().close()
            raise

    def _check_closed(self):
        if self.closed:
            raise ValueError("I/O operation on closed file")

    @property
    def mode(self):
        """Return io.FileIO's canonical mode string."""
        return self._mode

    @property
    def closefd(self):
        """Return whether close() closes the underlying simulated descriptor."""
        return self._closefd

    def readable(self):
        """Return True if this stream supports reading."""
        self._check_closed()
        return self._readable

    def writable(self):
        """Return True if this stream supports writing."""
        self._check_closed()
        return self._writable

    def seekable(self):
        """Return True (virtual regular files are always seekable)."""
        self._check_closed()
        return True

    def isatty(self):
        """Return False (virtual files are not terminals)."""
        self._check_closed()
        return False

    def fileno(self):
        """Return the underlying simulated descriptor integer."""
        self._check_closed()
        return self._fd

    def readinto(self, b):
        """Read bytes into writable buffer b and return the byte count read."""
        self._check_closed()
        if not self._readable:
            raise io.UnsupportedOperation("File not open for reading")
        view = memoryview(b).cast("B")
        data = self._fds.read(self._fd, len(view))
        count = len(data)
        view[:count] = data
        return count

    def write(self, b):
        """Write bytes-like object b and return the number of bytes written."""
        self._check_closed()
        if not self._writable:
            raise io.UnsupportedOperation("File not open for writing")
        view = memoryview(b).cast("B")
        return self._fds.write(self._fd, bytes(view))

    def seek(self, pos, whence=io.SEEK_SET):
        """Seek to pos relative to whence and return the new position."""
        self._check_closed()
        return self._fds.lseek(self._fd, pos, whence)

    def tell(self):
        """Return the current byte position."""
        self._check_closed()
        return self._fds.lseek(self._fd, 0, os.SEEK_CUR)

    def truncate(self, size=None):
        """Truncate the file to size (default current position) and return size."""
        self._check_closed()
        if not self._writable:
            raise io.UnsupportedOperation("File not open for writing")
        if size is None:
            size = self._fds.lseek(self._fd, 0, os.SEEK_CUR)
        self._fds.ftruncate(self._fd, size)
        return size

    def close(self):
        """Close the stream, closing the underlying descriptor only if closefd is True."""
        if not self.closed:
            try:
                if self._closefd:
                    self._fds.close(self._fd)
            finally:
                super().close()


def _validate_open_args(mode, buffering, encoding, errors, newline, closefd, is_fd):
    creating, reading, writing, appending, updating, text, binary = _parse_mode(mode)
    if binary:
        if encoding is not None:
            raise ValueError("binary mode doesn't take an encoding argument")
        if errors is not None:
            raise ValueError("binary mode doesn't take an errors argument")
        if newline is not None:
            raise ValueError("binary mode doesn't take a newline argument")
    if not is_fd and not closefd:
        raise ValueError("Cannot use closefd=False with file name")
    if buffering == 0 and not binary:
        raise ValueError("can't have unbuffered text I/O")
    if isinstance(buffering, bool) or not isinstance(buffering, int):
        raise TypeError(f"buffering must be an int, not {type(buffering).__name__}")
    return creating, reading, writing, appending, updating, text, binary


def open_virtual(
    fds,
    file,
    mode="r",
    buffering=-1,
    encoding=None,
    errors=None,
    newline=None,
    closefd=True,
    opener=None,
    resolve=None,
):
    """Open a virtual path or simulated descriptor using CPython's C _io stack."""
    is_fd = isinstance(file, int) and not isinstance(file, bool)
    creating, reading, writing, appending, updating, _, binary = _validate_open_args(
        mode, buffering, encoding, errors, newline, closefd, is_fd
    )
    if is_fd:
        if not fds.is_fake(file):
            raise_tool_error(VfsUnsupportedError("expected a simulated descriptor"))
        fd = file
        opened_here = False
    else:
        flags = _flags_for_mode(creating, reading, writing, appending, updating)
        if opener is not None:
            fd = opener(file, flags)
            if isinstance(fd, bool) or not isinstance(fd, int) or not fds.is_fake(fd):
                raise_tool_error(VfsUnsupportedError("opener returned a real descriptor"))
        else:
            relpath = resolve(file) if resolve is not None else os.fspath(file)
            fd = fds.open_path(relpath, flags)
        opened_here = True

    raw = None
    try:
        is_dir, _ = fds.stat_info(fd)
        if is_dir:
            raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), file)
        raw_mode = _raw_mode_string(creating, reading, writing, appending, updating)
        raw = VirtualRaw(fds, fd, raw_mode, closefd=closefd)
        raw.name = file
        line_buffering = False
        if buffering == 1 and binary:
            warnings.warn(
                "line buffering (buffering=1) isn't supported in binary mode, "
                "the default buffer size will be used",
                RuntimeWarning,
                stacklevel=2,
            )
            buffering = -1
        elif buffering == 1:
            line_buffering = True
            buffering = -1
        if buffering == 0:
            return raw

        buffer_size = VIRTUAL_BUFFER_SIZE if buffering < 0 else buffering
        if updating:
            buf = io.BufferedRandom(raw, buffer_size)
        elif writing or appending or creating:
            buf = io.BufferedWriter(raw, buffer_size)
        else:
            buf = io.BufferedReader(raw, buffer_size)

        if binary:
            return buf
        text_stream = io.TextIOWrapper(
            buf,
            encoding=io.text_encoding(encoding),
            errors=errors,
            newline=newline,
            line_buffering=line_buffering,
        )
        text_stream.mode = mode
        return text_stream
    except BaseException:
        if raw is not None:
            if opened_here and not closefd:
                _close_quietly(fds, fd)
            raw.close()
        elif opened_here:
            _close_quietly(fds, fd)
        raise
