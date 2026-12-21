"""Default-deny classification table for os, posix/nt, io, fcntl, and builtins.open."""

import re


CLASS_MODELLED = "MODELLED"
CLASS_PURE = "PURE"
CLASS_PASSTHROUGH_READONLY = "PASSTHROUGH_READONLY"
CLASS_ACCEPTED = "ACCEPTED"
CLASS_REFUSED = "REFUSED"

_OS_MODELLED = (
    "access", "close", "fdatasync", "fdopen", "fstat", "fsync", "ftruncate",
    "getpid", "listdir", "lseek", "lstat", "makedirs", "mkdir", "open", "pread",
    "pwrite", "read", "remove", "rename", "replace", "rmdir", "scandir",
    "stat", "truncate", "unlink", "urandom", "walk", "write",
)

# Honest ENOSYS/ENOTSUP stubs so stdlib fast-copy/xattr fallbacks run through open().
_OS_ERRNO_STUBS = ("chflags", "copy_file_range", "lchflags", "listxattr", "sendfile")

_OS_ACCEPTED = ("chmod", "fchmod", "umask", "utime")

_OS_PURE = (
    "DirEntry", "GenericAlias", "Mapping", "MutableMapping", "PathLike",
    "cpu_count", "device_encoding", "error", "fsdecode", "fsencode", "fspath",
    "get_exec_path", "get_terminal_size", "getcwd", "getcwdb", "getenv",
    "getenvb", "getlogin", "getppid", "isatty", "process_cpu_count",
    "sched_param", "stat_result", "statvfs_result", "strerror", "terminal_size",
    "reload_environ", "times", "times_result", "uname_result",
    "waitstatus_to_exitcode",
)

_OS_REFUSED = {
    "_exit": "it would end the run before any verdict; raise an exception instead",
    "abort": "aborts are not modelled",
    "add_dll_directory": "dynamic library loading is not modelled",
    "chdir": "changing working directory changes relative path mapping; pass full paths",
    "chown": "ownership is not modelled",
    "chroot": "chroot is not modelled",
    "close_range": "bulk descriptor closing is not modelled; call os.close(fd)",
    "closerange": "bulk descriptor closing is not modelled; call os.close(fd)",
    "confstr": "system configuration queries are not modelled",
    "ctermid": "terminal control is not modelled",
    "dup": "descriptor duplication is not modelled",
    "dup2": "descriptor duplication is not modelled",
    "fchdir": "changing working directory changes relative path mapping; pass full paths",
    "fchmodat": "dir_fd variants are not modelled; pass a path to os.chmod",
    "fchown": "ownership is not modelled",
    "fexecve": "subprocesses are not modelled",
    "fork": "processes are not modelled",
    "forkpty": "processes and pseudo-terminals are not modelled",
    "fpathconf": "filesystem configuration queries are not modelled",
    "fstatvfs": "filesystem capacity queries are not modelled",
    "fwalk": "use os.walk(top) instead",
    "get_blocking": "non-blocking I/O is not modelled",
    "get_handle_inheritable": "handle inheritance is not modelled",
    "get_inheritable": "descriptor inheritance is not modelled",
    "getloadavg": "system load queries are not modelled",
    "getrandom": "use os.urandom(n) instead",
    "grantpt": "pseudo-terminals are not modelled",
    "initgroups": "process identity is not modelled",
    "lchmod": "modes of symlinks are not modelled; use os.chmod on a regular file path",
    "lchown": "ownership is not modelled",
    "link": "hard links are not modelled; copy or use os.replace",
    "listdrives": "host drive enumeration is not modelled",
    "listmounts": "host mount enumeration is not modelled",
    "listvolumes": "host volume enumeration is not modelled",
    "lockf": "use fcntl.lockf(fd, cmd) instead",
    "login_tty": "terminal control is not modelled",
    "major": "device numbers are not modelled",
    "makedev": "device numbers are not modelled",
    "minor": "device numbers are not modelled",
    "mkfifo": "named pipes are not modelled",
    "mknod": "device nodes are not modelled",
    "nice": "process scheduling is not modelled",
    "openpty": "pseudo-terminals are not modelled",
    "pathconf": "filesystem configuration queries are not modelled",
    "pipe": "pipes are not modelled",
    "pipe2": "pipes are not modelled",
    "popen": "subprocesses are not modelled",
    "posix_fadvise": "advisory caching hints are not modelled",
    "posix_fallocate": "use f.truncate(size) to extend a file with zeros",
    "posix_openpt": "pseudo-terminals are not modelled",
    "preadv": "vectored I/O is not modelled; use os.pread",
    "ptsname": "pseudo-terminals are not modelled",
    "putenv": "mutating process environment is not modelled",
    "pwritev": "vectored I/O is not modelled; use os.pwrite",
    "readinto": "use os.read(fd, n) instead of os.readinto",
    "readlink": "symlinks are not modelled; use a regular file path",
    "readv": "vectored I/O is not modelled; use os.read",
    "register_at_fork": "processes are not modelled",
    "removedirs": "use os.rmdir on explicit directories",
    "renames": "use os.rename or os.replace on explicit paths",
    "set_blocking": "non-blocking I/O is not modelled",
    "set_handle_inheritable": "handle inheritance is not modelled",
    "set_inheritable": "descriptor inheritance is not modelled",
    "setfsgid": "process identity is not modelled",
    "setfsuid": "process identity is not modelled",
    "setns": "namespaces are not modelled",
    "splice": "kernel pipe splicing is not modelled",
    "startfile": "subprocesses are not modelled",
    "statvfs": "filesystem capacity queries are not modelled",
    "symlink": "symlinks are not modelled; use a regular file path",
    "sync": "call os.fsync(fd) on each file and directory descriptor",
    "syncfs": "call os.fsync(fd) on each file and directory descriptor",
    "sysconf": "system configuration queries are not modelled",
    "system": "subprocesses are not modelled",
    "tcgetpgrp": "terminal control is not modelled",
    "tcsetpgrp": "terminal control is not modelled",
    "ttyname": "terminal control is not modelled",
    "uname": "host kernel queries are not modelled",
    "unlockpt": "pseudo-terminals are not modelled",
    "unsetenv": "mutating process environment is not modelled",
    "unshare": "namespaces are not modelled",
    "writev": "vectored I/O is not modelled; use os.write",
    "statx": "use os.stat instead",
    "memfd_create": "memory descriptors are not modelled",
    "timerfd_create": "timer descriptors are not modelled",
    "timerfd_settime": "timer descriptors are not modelled",
    "timerfd_gettime": "timer descriptors are not modelled",
    "eventfd": "event descriptors are not modelled",
    "eventfd_read": "event descriptors are not modelled",
    "eventfd_write": "event descriptors are not modelled",
}

_IO_PURE = (
    "BlockingIOError", "BufferedIOBase", "BufferedRWPair", "BufferedRandom",
    "BufferedReader", "BufferedWriter", "BytesIO", "IOBase",
    "GenericAlias", "IncrementalNewlineDecoder", "RawIOBase", "Reader", "StringIO",
    "TextIOBase",
    "TextIOWrapper", "UnsupportedOperation", "Writer", "text_encoding",
)

_IO_REFUSED = {
    "FileIO": "use open() instead of io.FileIO",
    "open_code": "use open() instead of io.open_code",
}

_FCNTL_ACCEPTED = ("flock", "lockf")
_FCNTL_REFUSED = {
    "fcntl": "raw fcntl operations are not modelled",
    "ioctl": "device ioctl operations are not modelled",
}

# Refusals installed for modules preloaded by session.py (or already in sys.modules at install time).
MODULE_REFUSALS = {
    "shutil.copytree": (
        "is not supported inside a checked save (needs directory traversal and metadata copying): "
        "use os.listdir with explicit open()/os.mkdir instead"
    ),
    "shutil.rmtree": (
        "is not supported inside a checked save: "
        "remove files with os.unlink and empty directories with os.rmdir instead"
    ),
    "subprocess.Popen": (
        "is not supported inside a checked save (subprocesses are not modelled): "
        "check pure file-saving code without launching child processes"
    ),
    "mmap.mmap": (
        "is not supported inside a checked save (memory-mapped files are not modelled): "
        "use open() with read/write/seek instead"
    ),
    "sqlite3.connect": (
        "is not supported inside a checked save (sqlite3 is not modelled): "
        "save plain files with open() and fsync instead"
    ),
    "threading.Thread.start": (
        "is not supported inside a checked save (threads are not modelled): "
        "run file-saving code on a single thread"
    ),
    "asyncio.run": (
        "is not supported inside a checked save (async event loops are not modelled): "
        "call synchronous file-saving code directly"
    ),
    "uuid.uuid1": (
        "is not supported inside a checked save (reads host clock or hardware address): "
        "use uuid.uuid4 or uuid.uuid5"
    ),
    "uuid.getnode": (
        "is not supported inside a checked save (reads host hardware address): "
        "use uuid.uuid4 or uuid.uuid5"
    ),
}


def _build_exact():
    table = {"builtins.open": (CLASS_MODELLED, None)}
    for name in _OS_MODELLED:
        table[f"os.{name}"] = (CLASS_MODELLED, None)
    for name in _OS_ERRNO_STUBS:
        table[f"os.{name}"] = (CLASS_MODELLED, None)
    for name in _OS_ACCEPTED:
        table[f"os.{name}"] = (CLASS_ACCEPTED, None)
    for name in _OS_PURE:
        table[f"os.{name}"] = (CLASS_PURE, None)
    for name, msg in _OS_REFUSED.items():
        table[f"os.{name}"] = (CLASS_REFUSED, msg)
    table["io.open"] = (CLASS_MODELLED, None)
    for name in _IO_PURE:
        table[f"io.{name}"] = (CLASS_PURE, None)
    for name, msg in _IO_REFUSED.items():
        table[f"io.{name}"] = (CLASS_REFUSED, msg)
    for name in _FCNTL_ACCEPTED:
        table[f"fcntl.{name}"] = (CLASS_ACCEPTED, None)
    for name, msg in _FCNTL_REFUSED.items():
        table[f"fcntl.{name}"] = (CLASS_REFUSED, msg)
    return table


EXACT = _build_exact()

# Pairwise-disjoint regex family rules for os/posix/nt. Exact entries always win.
FAMILY_RULES = (
    ("os", re.compile(r"^exec"), CLASS_REFUSED, "subprocesses are not modelled"),
    ("os", re.compile(r"^spawn"), CLASS_REFUSED, "subprocesses are not modelled"),
    ("os", re.compile(r"^posix_spawn"), CLASS_REFUSED, "subprocesses are not modelled"),
    ("os", re.compile(r"^wait"), CLASS_REFUSED, "subprocesses are not modelled"),
    ("os", re.compile(r"^kill"), CLASS_REFUSED, "signals and processes are not modelled"),
    ("os", re.compile(r"^sched_"), CLASS_REFUSED, "process scheduling is not modelled"),
    ("os", re.compile(r"^pidfd_"), CLASS_REFUSED, "process descriptors are not modelled"),
    ("os", re.compile(r"^eventfd"), CLASS_REFUSED, "event descriptors are not modelled"),
    ("os", re.compile(r"^timerfd_"), CLASS_REFUSED, "timer descriptors are not modelled"),
    ("os", re.compile(r"^memfd_"), CLASS_REFUSED, "memory descriptors are not modelled"),
    ("os", re.compile(r"^signalfd"), CLASS_REFUSED, "signal descriptors are not modelled"),
    ("os", re.compile(r"^W[A-Z0-9_]+$"), CLASS_PURE, None),
    (
        "os",
        re.compile(r"^(get|set)(uid|gid|euid|egid|reuid|regid|resuid|resgid|groups|pgid|pgrp|sid|priority|rlimit|ns)$"),
        CLASS_REFUSED,
        "process identity and limits are not modelled",
    ),
    ("os", re.compile(r"xattr$"), CLASS_REFUSED, "extended attributes are not modelled"),
    ("os", re.compile(r"^login_|^getgrouplist$"), CLASS_REFUSED, "process identity is not modelled"),
    ("os", re.compile(r"^(get|set)_?(cpu|affinity|console|proc)"), CLASS_REFUSED, "process configuration is not modelled"),
)


def _canonical_mod(mod_name):
    return "os" if mod_name in ("posix", "nt") else mod_name


def matching_family_rules(mod_name, attr, *, family_rules=FAMILY_RULES):
    """Return all family rules matching (mod_name, attr)."""
    canon = _canonical_mod(mod_name)
    return [
        rule for rule in family_rules if rule[0] == canon and rule[1].search(attr)
    ]


def classify(mod_name, attr, *, exact=EXACT, family_rules=FAMILY_RULES):
    """Return (class_name, message_or_None) for mod_name.attr, or None if unclassified."""
    canon = _canonical_mod(mod_name)
    entry = exact.get(f"{canon}.{attr}")
    if entry is not None:
        return entry
    matches = matching_family_rules(canon, attr, family_rules=family_rules)
    if len(matches) == 1:
        return (matches[0][2], matches[0][3])
    return None


def refusal_message(mod_name, attr, *, exact=EXACT, family_rules=FAMILY_RULES):
    """Format the refusal message for a REFUSED or unclassified callable."""
    entry = classify(mod_name, attr, exact=exact, family_rules=family_rules)
    if entry is None:
        return f"`{mod_name}.{attr}` is not classified for use inside a checked save; it is refused by default"
    _, detail = entry
    return f"`{mod_name}.{attr}` is not supported inside a checked save (not modelled yet): {detail}"
