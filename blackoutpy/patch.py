"""Single-threaded os/open interception over the virtual filesystem.

The simulator allows directory descriptors (`os.open` of a directory with `O_RDONLY`)
on every platform, even though real Windows does not. Interception is single-threaded
and installs no locks.
"""

import builtins
import errno
import importlib
import io
import ntpath
import os
import sys

from blackoutpy import classification
from blackoutpy.errors import (
    BlackoutpyError,
    UnsupportedCallError,
    is_absolute_path,
    raise_tool_error,
    record_tool_error,
    reject_outside_root,
)
from blackoutpy.model import split_path
from blackoutpy.rawio import open_virtual
from blackoutpy.readcalls import (
    READ_MODELED_NAMES,
    build_accepted_replacements,
    build_read_replacements,
)
from blackoutpy.vfs import VfsUnsupportedError


DEFAULT_ROOT = r"Z:\__blackoutpy__\root" if os.name == "nt" else "/__blackoutpy__/root"

_OS_PATH_REFUSED = (
    ("os.path.getmtime", "timestamps are not modelled"),
    ("os.path.getatime", "timestamps are not modelled"),
    ("os.path.getctime", "timestamps are not modelled"),
)


def _try_import(name):
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


_BASE_MODULES = {"builtins": builtins, "io": io, "os": os}
for _opt_name in ("posix", "nt", "fcntl"):
    _opt_mod = _try_import(_opt_name)
    if _opt_mod is not None:
        _BASE_MODULES[_opt_name] = _opt_mod

_DEFAULT_DENY_MODULES = tuple(
    name for name in ("os", "posix", "nt", "io", "fcntl") if name in _BASE_MODULES
)


def _resolve_parent_and_attr(dotted):
    parts = dotted.split(".")
    target = _BASE_MODULES[parts[0]]
    for part in parts[1:-1]:
        target = getattr(target, part)
    return target, parts[-1]


def _exists_attr(dotted):
    parts = dotted.split(".")
    if parts[0] not in _BASE_MODULES:
        return False
    target = _BASE_MODULES[parts[0]]
    for part in parts[1:]:
        if not hasattr(target, part):
            return False
        target = getattr(target, part)
    return True


def _build_refused_table():
    table = {}
    for dotted, (cls_name, detail) in classification.EXACT.items():
        if cls_name == classification.CLASS_REFUSED and _exists_attr(dotted):
            table[dotted] = detail
    for dotted, detail in _OS_PATH_REFUSED:
        if _exists_attr(dotted):
            table[dotted] = detail
    for mod_name in _DEFAULT_DENY_MODULES:
        mod = _BASE_MODULES[mod_name]
        for attr in vars(mod):
            if attr.startswith("_"):
                continue
            obj = getattr(mod, attr)
            if not callable(obj):
                continue
            dotted = f"{mod_name}.{attr}"
            entry = classification.classify(mod_name, attr)
            if entry is not None and entry[0] == classification.CLASS_REFUSED:
                table[dotted] = entry[1]
    return table


REFUSED = _build_refused_table()


def _precompute_module_scan():
    known_keys = {}
    refused_static = {}
    mirror_static = []
    for mod_name in _DEFAULT_DENY_MODULES:
        mod = _BASE_MODULES[mod_name]
        keys = set()
        for attr in vars(mod):
            keys.add(attr)
            if attr.startswith("_"):
                continue
            if not callable(getattr(mod, attr)):
                continue
            dotted = f"{mod_name}.{attr}"
            entry = classification.classify(mod_name, attr)
            if entry is None:
                refused_static[dotted] = None
            elif entry[0] == classification.CLASS_REFUSED:
                refused_static[dotted] = entry[1]
            elif mod_name in ("posix", "nt") and entry[0] in (
                classification.CLASS_MODELLED,
                classification.CLASS_ACCEPTED,
            ):
                mirror_static.append((dotted, f"os.{attr}"))
        known_keys[mod_name] = frozenset(keys)
    return known_keys, refused_static, tuple(mirror_static)


_KNOWN_MOD_KEYS, _REFUSED_STATIC, _MIRROR_STATIC = _precompute_module_scan()

_MODELED_NAMES = (
    "builtins.open",
    "io.open",
    "os.open",
    "os.close",
    "os.read",
    "os.write",
    "os.lseek",
    "os.fsync",
    *(("os.fdatasync",) if hasattr(os, "fdatasync") else ()),
    "os.ftruncate",
    "os.truncate",
    *(("os.pread",) if hasattr(os, "pread") else ()),
    *(("os.pwrite",) if hasattr(os, "pwrite") else ()),
    "os.replace",
    "os.rename",
    "os.unlink",
    "os.remove",
    "os.mkdir",
    "os.rmdir",
) + READ_MODELED_NAMES

PATCHED_NAMES = _MODELED_NAMES + tuple(REFUSED.keys())

_ACTIVE = False


def _is_absolute(mod, raw, is_win):
    """Version-independent isabs: ntpath.isabs changed in 3.13 for rooted paths without a drive."""
    del is_win
    return is_absolute_path(raw, path_mod=mod)


def map_path(path, root=DEFAULT_ROOT, *, path_mod=None, cwd=None):
    """Map path inside root to its M3.1 relative form ('' for root), or None if outside."""
    raw = os.fspath(path)
    if isinstance(raw, (bytes, bytearray)):
        raise_tool_error(UnsupportedCallError(
            f"bytes path {raw!r} is not supported inside a checked save: pass a str path instead"
        ))
    if not isinstance(raw, str):
        raise TypeError(f"path must be str or PathLike[str], got {type(raw).__name__}")

    mod = os.path if path_mod is None else path_mod
    is_win = mod is ntpath or getattr(mod, "sep", "/") == "\\"
    if not _is_absolute(mod, raw, is_win):
        base = os.getcwd() if cwd is None else cwd
        raw = mod.join(base, raw)

    if is_win:
        norm_path = mod.normpath(raw.replace("/", "\\"))
        norm_root = mod.normpath(root.replace("/", "\\")).rstrip("\\")
        if len(norm_root) == 2 and norm_root[1] == ":":
            norm_root += "\\"
        p_low = norm_path.lower()
        r_low = norm_root.lower()
        if p_low == r_low:
            return ""
        prefix = r_low if r_low.endswith("\\") else r_low + "\\"
        if p_low.startswith(prefix):
            return norm_path[len(prefix):].replace("\\", "/")
        return None

    norm_path = mod.normpath(raw)
    norm_root = mod.normpath(root).rstrip("/") or "/"
    if norm_path == norm_root:
        return ""
    prefix = norm_root if norm_root == "/" else norm_root + "/"
    if norm_path.startswith(prefix):
        return norm_path[len(prefix):]
    return None


def _reject_outside(path, root):
    reject_outside_root(path, root)


def _reject_dir_fd(call_name, arg_name):
    raise_tool_error(UnsupportedCallError(
        f"`{call_name}` argument {arg_name} is not supported inside a checked save: "
        "pass a full path under the virtual root instead"
    ))


def _reraise_with_path(exc, caller_path):
    raise OSError(exc.errno, exc.strerror, caller_path) from None


def _make_refused(dotted, message=None):
    if message is None:
        mod_name, attr = dotted.rsplit(".", 1)
        full_msg = classification.refusal_message(mod_name, attr)
    else:
        full_msg = f"`{dotted}` is not supported inside a checked save (not modelled yet): {message}"

    def refused(*_args, **_kwargs):
        raise_tool_error(UnsupportedCallError(full_msg))

    refused.__name__ = dotted.split(".")[-1]
    refused.__blackoutpy_refused__ = True
    return refused


def _enosys(*_args, **_kwargs):
    raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))


def _fcopyfile_enotsup(*_args, **_kwargs):
    raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))


def _listxattr_enotsup(path=None, *, follow_symlinks=True):
    del follow_symlinks
    filename = None
    if path is not None and not (isinstance(path, int) and not isinstance(path, bool)):
        try:
            filename = os.fspath(path)
        except TypeError:
            filename = path
    raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP), filename)


def _chflags_enotsup(path=None, flags=None, *, follow_symlinks=True):
    """macOS shutil.copystat calls chflags and tolerates ENOTSUP; file flags are not modelled."""
    del flags, follow_symlinks
    filename = None
    if path is not None and not (isinstance(path, int) and not isinstance(path, bool)):
        try:
            filename = os.fspath(path)
        except TypeError:
            filename = path
    raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP), filename)


def _make_module_refusal(dotted, detail):
    full_msg = f"`{dotted}` {detail}"

    def refused(*_args, **_kwargs):
        raise_tool_error(UnsupportedCallError(full_msg))

    refused.__name__ = dotted.rsplit(".", 1)[-1]
    refused.__blackoutpy_refused__ = True
    return refused


def _install_module_refusals(saved):
    for dotted, detail in classification.MODULE_REFUSALS.items():
        parts = dotted.split(".")
        target = sys.modules.get(parts[0])
        if target is None:
            continue
        for part in parts[1:-1]:
            target = getattr(target, part, None)
            if target is None:
                break
        if target is None or not hasattr(target, parts[-1]):
            continue
        attr = parts[-1]
        orig = getattr(target, attr)
        saved[dotted] = (target, attr, orig)
        if dotted == "threading.Thread.start":
            def _guarded_start(self, *args, _orig=orig, _msg=f"`{dotted}` {detail}", **kwargs):
                if getattr(self, "_blackoutpy_internal", False):
                    return _orig(self, *args, **kwargs)
                raise_tool_error(UnsupportedCallError(_msg))

            _guarded_start.__name__ = "start"
            setattr(target, attr, _guarded_start)
        else:
            setattr(target, attr, _make_module_refusal(dotted, detail))


def _install_shutil_copy2_fallback(saved):
    winapi = sys.modules.get("_winapi")
    shutil_mod = sys.modules.get("shutil")
    if winapi is None or shutil_mod is None or not hasattr(winapi, "CopyFile2"):
        return
    orig_copy2 = getattr(shutil_mod, "copy2", None)
    if orig_copy2 is None:
        return
    saved["shutil.copy2"] = (shutil_mod, "copy2", orig_copy2)

    def _copy2_via_copyfile(src, dst, *, follow_symlinks=True):
        if os.path.isdir(dst):
            dst = os.path.join(dst, os.path.basename(src))
        shutil_mod.copyfile(src, dst, follow_symlinks=follow_symlinks)
        shutil_mod.copystat(src, dst, follow_symlinks=follow_symlinks)
        return dst

    _copy2_via_copyfile.__name__ = "copy2"
    setattr(shutil_mod, "copy2", _copy2_via_copyfile)


_REFUSED_STUBS = {
    dotted: _make_refused(dotted, detail) for dotted, detail in _REFUSED_STATIC.items()
}
for _dotted, _detail in REFUSED.items():
    if _dotted not in _REFUSED_STUBS:
        _REFUSED_STUBS[_dotted] = _make_refused(_dotted, _detail)


def _make_open_replacements(fds, root, orig):
    def _open_impl(
        file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None
    ):
        if isinstance(file, int) and not isinstance(file, bool):
            if fds.is_fake(file):
                return open_virtual(fds, file, mode, buffering, encoding, errors, newline, closefd, opener)
            return orig["builtins.open"](file, mode, buffering, encoding, errors, newline, closefd, opener)
        rel = map_path(file, root)
        if rel is not None:
            return open_virtual(
                fds, file, mode=mode, buffering=buffering, encoding=encoding, errors=errors,
                newline=newline, closefd=closefd, opener=opener, resolve=lambda p: map_path(p, root),
            )
        if mode in ("r", "rb", "rt") and opener is None:
            return orig["builtins.open"](file, mode, buffering, encoding, errors, newline, closefd, opener)
        _reject_outside(file, root)

    def _io_open_impl(
        file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None
    ):
        if isinstance(file, int) and not isinstance(file, bool):
            if fds.is_fake(file):
                return open_virtual(fds, file, mode, buffering, encoding, errors, newline, closefd, opener)
            return orig["io.open"](file, mode, buffering, encoding, errors, newline, closefd, opener)
        return _open_impl(file, mode, buffering, encoding, errors, newline, closefd, opener)

    def _os_open(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            _reject_dir_fd("os.open", "dir_fd")
        rel = map_path(path, root)
        if rel is not None:
            try:
                return fds.open_path(rel, flags)
            except OSError as exc:
                _reraise_with_path(exc, os.fspath(path))
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            _reject_outside(path, root)
        return orig["os.open"](path, flags, mode)

    return {"builtins.open": _open_impl, "io.open": _io_open_impl, "os.open": _os_open}


def _to_sync_fd(fd_or_obj, orig_fn):
    if isinstance(fd_or_obj, int):
        return fd_or_obj
    fileno = getattr(fd_or_obj, "fileno", None)
    if not callable(fileno):
        return orig_fn(fd_or_obj)
    return fileno()


def _make_fd_replacements(fds, orig):
    def _os_fsync(fd):
        raw_fd = _to_sync_fd(fd, orig["os.fsync"])
        return fds.fsync(raw_fd) if fds.is_fake(raw_fd) else orig["os.fsync"](raw_fd)

    def _os_fdatasync(fd):
        raw_fd = _to_sync_fd(fd, orig["os.fdatasync"])
        return fds.fdatasync(raw_fd) if fds.is_fake(raw_fd) else orig["os.fdatasync"](raw_fd)

    repl = {
        "os.close": lambda fd: fds.close(fd) if fds.is_fake(fd) else orig["os.close"](fd),
        "os.read": lambda fd, n: fds.read(fd, n) if fds.is_fake(fd) else orig["os.read"](fd, n),
        "os.write": lambda fd, data: fds.write(fd, data) if fds.is_fake(fd) else orig["os.write"](fd, data),
        "os.lseek": lambda fd, pos, whence: fds.lseek(fd, pos, whence) if fds.is_fake(fd) else orig["os.lseek"](fd, pos, whence),
        "os.fsync": _os_fsync,
        "os.ftruncate": lambda fd, length: fds.truncate(fd, length) if fds.is_fake(fd) else orig["os.ftruncate"](fd, length),
    }
    optional = {
        "os.fdatasync": _os_fdatasync,
        "os.pread": lambda fd, n, offset: fds.pread(fd, n, offset) if fds.is_fake(fd) else orig["os.pread"](fd, n, offset),
        "os.pwrite": lambda fd, data, offset: fds.pwrite(fd, data, offset) if fds.is_fake(fd) else orig["os.pwrite"](fd, data, offset),
    }
    return repl, optional


def _make_os_truncate(vfs, fds, root, orig):
    def _os_truncate(path, length):
        if isinstance(path, int) and not isinstance(path, bool):
            return fds.truncate(path, length) if fds.is_fake(path) else orig["os.truncate"](path, length)
        rel = map_path(path, root)
        if rel is None:
            _reject_outside(path, root)
        caller = os.fspath(path)
        if isinstance(length, bool) or not isinstance(length, int):
            raise TypeError(f"length must be an int, got {type(length).__name__}")
        if length < 0:
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL), caller)
        if rel == "":
            raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), caller)
        parent, _ = split_path(rel)
        if parent != "":
            cur = ""
            for part in parent.split("/"):
                cur = part if cur == "" else f"{cur}/{part}"
                found = vfs.lookup(cur)
                if found is None:
                    raise OSError(errno.ENOENT, os.strerror(errno.ENOENT), caller)
                if found[0] != "dir":
                    raise OSError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), caller)
        entry = vfs.lookup(rel)
        if entry is None:
            raise OSError(errno.ENOENT, os.strerror(errno.ENOENT), caller)
        if entry[0] == "dir":
            raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), caller)
        vfs.truncate(entry[1], length)

    return _os_truncate


def _make_namespace_replacements(vfs, root):
    def _make_rename(call_name):
        def _rename(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
            if src_dir_fd is not None:
                _reject_dir_fd(call_name, "src_dir_fd")
            if dst_dir_fd is not None:
                _reject_dir_fd(call_name, "dst_dir_fd")
            rel_src, rel_dst = map_path(src, root), map_path(dst, root)
            if rel_src is None:
                _reject_outside(src, root)
            if rel_dst is None:
                _reject_outside(dst, root)
            try:
                vfs.rename(rel_src, rel_dst)
            except VfsUnsupportedError as exc:
                record_tool_error(exc)
                raise
            except OSError as exc:
                _reraise_with_path(exc, os.fspath(src) if exc.filename == rel_src else os.fspath(dst))

        return _rename

    def _make_single_path(call_name, method_name):
        def _fn(path, *, dir_fd=None):
            if dir_fd is not None:
                _reject_dir_fd(call_name, "dir_fd")
            rel = map_path(path, root)
            if rel is None:
                _reject_outside(path, root)
            try:
                getattr(vfs, method_name)(rel)
            except OSError as exc:
                _reraise_with_path(exc, os.fspath(path))

        return _fn

    def _os_mkdir(path, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            _reject_dir_fd("os.mkdir", "dir_fd")
        rel = map_path(path, root)
        if rel is None:
            _reject_outside(path, root)
        try:
            vfs.mkdir(rel)
        except OSError as exc:
            _reraise_with_path(exc, os.fspath(path))

    return {
        "os.replace": _make_rename("os.replace"),
        "os.rename": _make_rename("os.rename"),
        "os.unlink": _make_single_path("os.unlink", "unlink"),
        "os.remove": _make_single_path("os.remove", "unlink"),
        "os.mkdir": _os_mkdir,
        "os.rmdir": _make_single_path("os.rmdir", "rmdir"),
    }


def _make_umask_replacement(accepted):
    umask_state = [0o022]

    def _os_umask(mask):
        if isinstance(mask, bool) or not isinstance(mask, int):
            raise TypeError(f"'{type(mask).__name__}' object cannot be interpreted as an integer")
        prev = umask_state[0]
        umask_state[0] = mask & 0o777
        accepted["umask"] = accepted.get("umask", 0) + 1
        return prev

    return _os_umask


def _apply_determinism_and_metadata(replacements, vfs, fds, root, orig, accepted, urandom_fn, getpid_fn):
    if urandom_fn is not None and _exists_attr("os.urandom"):
        replacements["os.urandom"] = urandom_fn
    if getpid_fn is not None and _exists_attr("os.getpid"):
        replacements["os.getpid"] = getpid_fn
    for name in ("os.sendfile", "os.copy_file_range"):
        if _exists_attr(name):
            replacements[name] = _enosys
    if _exists_attr("os.listxattr"):
        replacements["os.listxattr"] = _listxattr_enotsup
    for name in ("os.chflags", "os.lchflags"):
        if _exists_attr(name):
            replacements[name] = _chflags_enotsup
    if _exists_attr("posix._fcopyfile"):
        # macOS shutil.copyfile calls posix._fcopyfile on descriptors; ENOTSUP makes it fall back to read and write.
        replacements["posix._fcopyfile"] = _fcopyfile_enotsup
    replacements.update(build_read_replacements(vfs, fds, root, orig, map_path))
    accepted_repl = build_accepted_replacements(vfs, fds, root, map_path, accepted)
    if _exists_attr("os.umask"):
        accepted_repl["os.umask"] = _make_umask_replacement(accepted)
    for name, fn in accepted_repl.items():
        if _exists_attr(name):
            replacements[name] = fn


def _apply_refusals_and_default_deny(replacements):
    for name, stub in _REFUSED_STUBS.items():
        if name not in replacements:
            replacements[name] = stub
    for dotted, os_key in _MIRROR_STATIC:
        if dotted not in replacements and os_key in replacements:
            replacements[dotted] = replacements[os_key]
    # Fast zero-allocation check: dict_keys == frozenset skips scanning unchanged modules.
    for mod_name in _DEFAULT_DENY_MODULES:
        mod_dict = vars(_BASE_MODULES[mod_name])
        known = _KNOWN_MOD_KEYS[mod_name]
        if mod_dict.keys() == known:
            continue
        for attr in mod_dict.keys() - known:
            if attr.startswith("_") or not callable(mod_dict[attr]):
                continue
            dotted = f"{mod_name}.{attr}"
            if dotted in replacements:
                continue
            entry = classification.classify(mod_name, attr)
            if entry is None:
                replacements[dotted] = _make_refused(dotted)
            elif entry[0] == classification.CLASS_REFUSED:
                replacements[dotted] = _make_refused(dotted, entry[1])


def _build_replacements(vfs, fds, root, orig, accepted, urandom_fn=None, getpid_fn=None):
    replacements = {}
    replacements.update(_make_open_replacements(fds, root, orig))
    fd_repl, optional_fd = _make_fd_replacements(fds, orig)
    replacements.update(fd_repl)
    replacements["os.truncate"] = _make_os_truncate(vfs, fds, root, orig)
    replacements.update(_make_namespace_replacements(vfs, root))
    for name, fn in optional_fd.items():
        if name in orig:
            replacements[name] = fn
    _apply_determinism_and_metadata(
        replacements, vfs, fds, root, orig, accepted, urandom_fn, getpid_fn
    )
    _apply_refusals_and_default_deny(replacements)
    return replacements


_PATCHED_TARGETS = tuple(
    (name, *_resolve_parent_and_attr(name)) for name in PATCHED_NAMES if _exists_attr(name)
)
_TARGET_CACHE = {name: (parent, attr) for name, parent, attr in _PATCHED_TARGETS}


def install(vfs, fds, root=DEFAULT_ROOT, accepted=None, *, urandom_fn=None, getpid_fn=None):
    """Install interception replacements and return saved original callables."""
    global _ACTIVE
    if _ACTIVE:
        raise_tool_error(BlackoutpyError(
            "Blackoutpy interception is already active; nested activation is not allowed"
        ))
    accepted_counts = {} if accepted is None else accepted
    # Snapshot originals for PATCHED_NAMES first so modelled wrappers see real functions.
    orig_base = {name: getattr(parent, attr) for name, parent, attr in _PATCHED_TARGETS}
    replacements = _build_replacements(
        vfs, fds, root, orig_base, accepted_counts, urandom_fn=urandom_fn, getpid_fn=getpid_fn
    )
    saved = {}
    for name, func in replacements.items():
        target = _TARGET_CACHE.get(name)
        if target is None:
            target = _resolve_parent_and_attr(name)
            _TARGET_CACHE[name] = target
        parent, attr = target
        saved[name] = (parent, attr, getattr(parent, attr))
        setattr(parent, attr, func)
    _install_shutil_copy2_fallback(saved)
    _install_module_refusals(saved)
    _ACTIVE = True
    return saved


def restore(saved):
    """Restore every saved original callable by identity and mark interception inactive."""
    global _ACTIVE
    try:
        for parent, attr, func in saved.values():
            setattr(parent, attr, func)
    finally:
        _ACTIVE = False
