"""Scoped one-level alias sweeper rebinding captured originals during a session."""

import shutil
import sys
import tempfile


_SKIP_EXACT = frozenset((
    "blackoutpy", "importlib", "unittest",
    "sys", "os", "posix", "nt", "io", "fcntl", "builtins", "tempfile", "shutil",
))
_SKIP_PREFIXES = ("blackoutpy.", "importlib.", "unittest.")

_TEMPDIR_REGISTRY_ATTRS = (
    ("gettempdir", tempfile, "gettempdir"),
    ("mkstemp", tempfile, "mkstemp"),
    ("mkdtemp", tempfile, "mkdtemp"),
    ("NamedTemporaryFile", tempfile, "NamedTemporaryFile"),
    ("TemporaryFile", tempfile, "TemporaryFile"),
    ("TemporaryDirectory.cleanup", tempfile.TemporaryDirectory, "cleanup"),
    ("shutil.rmtree", shutil, "rmtree"),
)


def _is_skipped_module(mod_name):
    if not mod_name or mod_name in _SKIP_EXACT:
        return True
    return mod_name.startswith(_SKIP_PREFIXES)


def build_registry(saved_patch, saved_temp):
    """Build id(orig) -> (orig, repl) from patch and tempdir installed state."""
    registry = {}
    for parent, attr, orig in saved_patch.values():
        repl = getattr(parent, attr)
        if repl is not orig and callable(orig):
            registry[id(orig)] = (orig, repl)
    for key, owner, attr in _TEMPDIR_REGISTRY_ATTRS:
        if key not in saved_temp:
            continue
        orig = saved_temp[key]
        repl = getattr(owner, attr)
        # On Windows, tempfile.TemporaryFile aliases NamedTemporaryFile; keep the first
        # entry (NamedTemporaryFile) so aliased imports are not mapped to the refusal stub.
        if repl is not orig and callable(orig) and id(orig) not in registry:
            registry[id(orig)] = (orig, repl)
    return registry


def _lookup(registry, value):
    pair = registry.get(id(value))
    if pair is not None and value is pair[0]:
        return pair[1]
    return None


def _unwrap_callable(obj):
    if hasattr(obj, "__func__"):
        return obj.__func__
    return obj


def _sweep_class(cls, registry, undo):
    for attr, raw in list(cls.__dict__.items()):
        if isinstance(raw, staticmethod):
            repl = _lookup(registry, raw.__func__)
            if repl is not None:
                undo.append(("cls", cls, attr, raw))
                setattr(cls, attr, staticmethod(repl))
        elif isinstance(raw, classmethod):
            repl = _lookup(registry, raw.__func__)
            if repl is not None:
                undo.append(("cls", cls, attr, raw))
                setattr(cls, attr, classmethod(repl))
        else:
            repl = _lookup(registry, raw)
            if repl is not None:
                undo.append(("cls", cls, attr, raw))
                setattr(cls, attr, repl)


def _sweep_function(fn, registry, undo):
    target = _unwrap_callable(fn)
    defaults = getattr(target, "__defaults__", None)
    if defaults:
        new_defaults = list(defaults)
        changed = False
        for idx, val in enumerate(defaults):
            repl = _lookup(registry, val)
            if repl is not None:
                new_defaults[idx] = repl
                changed = True
        if changed:
            undo.append(("defaults", target, defaults))
            target.__defaults__ = tuple(new_defaults)

    kwdefaults = getattr(target, "__kwdefaults__", None)
    if kwdefaults:
        for key, val in list(kwdefaults.items()):
            repl = _lookup(registry, val)
            if repl is not None:
                undo.append(("kwdefault", kwdefaults, key, val))
                kwdefaults[key] = repl

    closure = getattr(target, "__closure__", None)
    if closure:
        for cell in closure:
            try:
                val = cell.cell_contents
            except ValueError:
                continue
            repl = _lookup(registry, val)
            if repl is not None:
                undo.append(("cell", cell, val))
                cell.cell_contents = repl


def install(funcs, registry):
    """Rebind one-level references to originals in funcs and their defining modules."""
    undo = []
    if not funcs or not registry:
        return undo
    seen_mods = set()
    seen_classes = set()
    seen_funcs = set()
    for fn in funcs:
        if fn is None or id(fn) in seen_funcs:
            continue
        seen_funcs.add(id(fn))
        target = _unwrap_callable(fn)
        _sweep_function(target, registry, undo)
        mod_name = getattr(target, "__module__", None)
        if _is_skipped_module(mod_name) or mod_name in seen_mods:
            continue
        seen_mods.add(mod_name)
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        mod_globals = vars(mod)
        for key, val in list(mod_globals.items()):
            repl = _lookup(registry, val)
            if repl is not None:
                undo.append(("global", mod_globals, key, val))
                mod_globals[key] = repl
            elif isinstance(val, type) and getattr(val, "__module__", None) == mod_name:
                if id(val) not in seen_classes:
                    seen_classes.add(id(val))
                    _sweep_class(val, registry, undo)
    return undo


# Stdlib classes that capture os.scandir (and os.path.lexists) in a class attribute when the
# module is imported (glob and pathlib on Python 3.13), so the session patch never reaches them.
_STDLIB_CAPTURE_MODULES = ("glob", "pathlib", "pathlib._local")


def install_stdlib(registry):
    """Rebind originals captured in class attributes of glob and pathlib (one level)."""
    undo = []
    if not registry:
        return undo
    for mod_name in _STDLIB_CAPTURE_MODULES:
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        for val in list(vars(mod).values()):
            if isinstance(val, type) and getattr(val, "__module__", None) in _STDLIB_CAPTURE_MODULES:
                _sweep_class(val, registry, undo)
    return undo


def restore(undo):
    """Restore every rebound reference in reverse order."""
    for item in reversed(undo):
        kind = item[0]
        if kind == "global":
            _, mod_globals, key, val = item
            mod_globals[key] = val
        elif kind == "cls":
            _, cls, attr, raw = item
            setattr(cls, attr, raw)
        elif kind == "defaults":
            _, target, defaults = item
            target.__defaults__ = defaults
        elif kind == "kwdefault":
            _, kwdefaults, key, val = item
            kwdefaults[key] = val
        elif kind == "cell":
            _, cell, val = item
            cell.cell_contents = val
