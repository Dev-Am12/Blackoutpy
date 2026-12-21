"""Refusal stubs, ENOSYS/ENOTSUP fallbacks, and default-deny scanning for patch.py."""

import builtins
import errno
import importlib
import io
import os
import sys

from blackoutpy import classification
from blackoutpy.errors import UnsupportedCallError, raise_tool_error


OS_PATH_REFUSED = (
    ("os.path.getmtime", "timestamps are not modelled"),
    ("os.path.getatime", "timestamps are not modelled"),
    ("os.path.getctime", "timestamps are not modelled"),
)


def _try_import(name):
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


BASE_MODULES = {"builtins": builtins, "io": io, "os": os}
for _opt_name in ("posix", "nt", "fcntl"):
    _opt_mod = _try_import(_opt_name)
    if _opt_mod is not None:
        BASE_MODULES[_opt_name] = _opt_mod

DEFAULT_DENY_MODULES = tuple(
    name for name in ("os", "posix", "nt", "io", "fcntl") if name in BASE_MODULES
)


def resolve_parent_and_attr(dotted):
    """Resolve a dotted name against BASE_MODULES and return (parent_obj, attr_name)."""
    parts = dotted.split(".")
    target = BASE_MODULES[parts[0]]
    for part in parts[1:-1]:
        target = getattr(target, part)
    return target, parts[-1]


def exists_attr(dotted):
    """Return True if dotted exists under BASE_MODULES on this interpreter and platform."""
    parts = dotted.split(".")
    if parts[0] not in BASE_MODULES:
        return False
    target = BASE_MODULES[parts[0]]
    for part in parts[1:]:
        if not hasattr(target, part):
            return False
        target = getattr(target, part)
    return True


def build_refused_table():
    """Collect explicitly refused callables across classification, os.path, and base modules."""
    table = {}
    for dotted, (cls_name, detail) in classification.EXACT.items():
        if cls_name == classification.CLASS_REFUSED and exists_attr(dotted):
            table[dotted] = detail
    for dotted, detail in OS_PATH_REFUSED:
        if exists_attr(dotted):
            table[dotted] = detail
    for mod_name in DEFAULT_DENY_MODULES:
        mod = BASE_MODULES[mod_name]
        for attr in vars(mod):
            if attr.startswith("_") or not callable(getattr(mod, attr)):
                continue
            dotted = f"{mod_name}.{attr}"
            entry = classification.classify(mod_name, attr)
            if entry is not None and entry[0] == classification.CLASS_REFUSED:
                table[dotted] = entry[1]
    return table


def precompute_module_scan():
    """Snapshot module keys, static refusals, and posix/nt mirrors at import time."""
    known_keys = {}
    refused_static = {}
    mirror_static = []
    for mod_name in DEFAULT_DENY_MODULES:
        mod = BASE_MODULES[mod_name]
        keys = set()
        for attr in vars(mod):
            keys.add(attr)
            if attr.startswith("_") or not callable(getattr(mod, attr)):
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


def enosys(*_args, **_kwargs):
    """Raise OSError(ENOSYS) so stdlib fast-copy helpers fall back to read and write."""
    raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))


def fcopyfile_enotsup(*_args, **_kwargs):
    """Raise OSError(ENOTSUP) so macOS shutil.copyfile falls back to read and write."""
    raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))


def _enotsup_with_path(path=None):
    filename = None
    if path is not None and not (isinstance(path, int) and not isinstance(path, bool)):
        try:
            filename = os.fspath(path)
        except TypeError:
            filename = path
    raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP), filename)


def listxattr_enotsup(path=None, *, follow_symlinks=True):
    """Answer ENOTSUP for os.listxattr; extended attributes are not modelled."""
    del follow_symlinks
    _enotsup_with_path(path)


def chflags_enotsup(path=None, flags=None, *, follow_symlinks=True):
    """macOS shutil.copystat calls chflags and tolerates ENOTSUP; file flags are not modelled."""
    del flags, follow_symlinks
    _enotsup_with_path(path)


def make_refused(dotted, message=None):
    """Build a stub callable that records and raises UnsupportedCallError for dotted."""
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


def make_module_refusal(dotted, detail):
    """Build a refusal stub for a non-core module entry in classification.MODULE_REFUSALS."""
    full_msg = f"`{dotted}` {detail}"

    def refused(*_args, **_kwargs):
        raise_tool_error(UnsupportedCallError(full_msg))

    refused.__name__ = dotted.rsplit(".", 1)[-1]
    refused.__blackoutpy_refused__ = True
    return refused


def build_refused_stubs(refused_static, refused_table):
    """Build the static refusal stub dictionary in import order."""
    stubs = {dotted: make_refused(dotted, detail) for dotted, detail in refused_static.items()}
    for dotted, detail in refused_table.items():
        if dotted not in stubs:
            stubs[dotted] = make_refused(dotted, detail)
    return stubs


def install_module_refusals(saved):
    """Install stubs for imported MODULE_REFUSALS callables and record originals in saved."""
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
            setattr(target, attr, make_module_refusal(dotted, detail))


def install_shutil_copy2_fallback(saved):
    """Bypass Windows _winapi.CopyFile2 inside shutil.copy2 so copies use modelled calls."""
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


def apply_refusals_and_default_deny(replacements, refused_stubs, mirror_static, known_mod_keys):
    """Populate refusal stubs, mirror posix/nt aliases, and catch newly added callables."""
    for name, stub in refused_stubs.items():
        if name not in replacements:
            replacements[name] = stub
    for dotted, os_key in mirror_static:
        if dotted not in replacements and os_key in replacements:
            replacements[dotted] = replacements[os_key]
    # Fast zero-allocation check: dict_keys == frozenset skips scanning unchanged modules.
    for mod_name in DEFAULT_DENY_MODULES:
        mod_dict = vars(BASE_MODULES[mod_name])
        known = known_mod_keys[mod_name]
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
                replacements[dotted] = make_refused(dotted)
            elif entry[0] == classification.CLASS_REFUSED:
                replacements[dotted] = make_refused(dotted, entry[1])
