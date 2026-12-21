"""Deterministic session-scoped tempfile redirection and lazy <root>/tmp setup."""

import os
import random
import shutil
import tempfile

from blackoutpy.errors import UnsupportedCallError, raise_tool_error


DEFAULT_TEMPDIR_SEED = 0


class _DeterministicNameSequence:
    """Seeded replacement for tempfile._name_sequence yielding 8-char names."""

    def __init__(self, seed=DEFAULT_TEMPDIR_SEED):
        self.characters = tempfile._RandomNameSequence.characters  # noqa: SLF001
        self._rng = random.Random(seed)

    def __iter__(self):
        return self

    def __next__(self):
        return "".join(self._rng.choice(self.characters) for _ in range(8))


def _ensure_lazy_tmpdir(vfs):
    """Add durable empty 'tmp' to vfs setup without emitting any mkdir call."""
    if vfs.lookup("tmp") is not None:
        return
    # vfs.py exposes no setup-dir mutator; append directly so oplog calls stay untouched.
    vfs._setup_dirs = vfs._setup_dirs + ("tmp",)  # noqa: SLF001
    vfs._entries[("", "tmp")] = ("dir", None)  # noqa: SLF001


class _DeleteOnCloseWrapper:
    """Wrapper ensuring NamedTemporaryFile(delete=True) unlinks via patched os.unlink."""

    def __init__(self, inner, *, delete_on_close=True):
        self._inner = inner
        self._name = inner.name
        self._delete_on_close = delete_on_close
        self._unlinked = False

    def _unlink_once(self):
        if self._unlinked:
            return
        self._unlinked = True
        try:
            os.unlink(self._name)
        except FileNotFoundError:
            pass

    def close(self):
        try:
            self._inner.close()
        finally:
            if self._delete_on_close:
                self._unlink_once()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            return self._inner.__exit__(exc_type, exc, tb)
        finally:
            self._unlink_once()

    def __iter__(self):
        return iter(self._inner)

    def __getattr__(self, attr):
        return getattr(self._inner, attr)


def _refuse_temporary_file(*_args, **_kwargs):
    raise_tool_error(UnsupportedCallError(
        "`tempfile.TemporaryFile` is not supported inside a checked save "
        "(needs O_TMPFILE or unlinked-at-open semantics): "
        "use tempfile.NamedTemporaryFile(delete=False) or tempfile.mkstemp instead"
    ))


def _refuse_tempdir_cleanup(self, *_args, **_kwargs):
    finalizer = getattr(self, "_finalizer", None)
    if finalizer is not None:
        finalizer.detach()
    raise_tool_error(UnsupportedCallError(
        "`tempfile.TemporaryDirectory.cleanup` is not supported inside a checked save "
        "(needs shutil.rmtree): use tempfile.mkdtemp and explicit os.rmdir instead"
    ))


def _refuse_rmtree(*_args, **_kwargs):
    raise_tool_error(UnsupportedCallError(
        "`shutil.rmtree` is not supported inside a checked save: "
        "remove files with os.unlink and empty directories with os.rmdir instead"
    ))


def _make_named_temp_file(vfs, orig_ntf):
    def _named_temp_file(
        mode="w+b",
        buffering=-1,
        encoding=None,
        newline=None,
        suffix=None,
        prefix=None,
        dir=None,
        delete=True,
        *,
        errors=None,
        **extra,
    ):
        if dir is None:
            _ensure_lazy_tmpdir(vfs)
        delete_on_close = extra.pop("delete_on_close", True)
        # Create with delete=False so Windows skips O_TEMPORARY and POSIX does not bypass
        # patched os.unlink via _TemporaryFileCloser's default unlink argument.
        inner = orig_ntf(
            mode=mode, buffering=buffering, encoding=encoding, newline=newline,
            suffix=suffix, prefix=prefix, dir=dir, delete=False, errors=errors, **extra,
        )
        return _DeleteOnCloseWrapper(inner, delete_on_close=delete_on_close) if delete else inner

    return _named_temp_file


def _make_temp_wrappers(vfs, saved):
    orig_gettempdir = saved["gettempdir"]
    orig_mkstemp = saved["mkstemp"]
    orig_mkdtemp = saved["mkdtemp"]

    def _gettempdir():
        _ensure_lazy_tmpdir(vfs)
        return orig_gettempdir()

    def _mkstemp(suffix=None, prefix=None, dir=None, text=False):
        if dir is None:
            _ensure_lazy_tmpdir(vfs)
        return orig_mkstemp(suffix=suffix, prefix=prefix, dir=dir, text=text)

    def _mkdtemp(suffix=None, prefix=None, dir=None):
        if dir is None:
            _ensure_lazy_tmpdir(vfs)
        return orig_mkdtemp(suffix=suffix, prefix=prefix, dir=dir)

    return _gettempdir, _mkstemp, _mkdtemp, _make_named_temp_file(vfs, saved["NamedTemporaryFile"])


def install(vfs, root, seed=DEFAULT_TEMPDIR_SEED):
    """Patch tempfile globals for a session and return saved original state."""
    saved = {
        "tempdir": tempfile.tempdir,
        "_name_sequence": tempfile._name_sequence,  # noqa: SLF001
        "gettempdir": tempfile.gettempdir,
        "mkstemp": tempfile.mkstemp,
        "mkdtemp": tempfile.mkdtemp,
        "NamedTemporaryFile": tempfile.NamedTemporaryFile,
        "TemporaryFile": tempfile.TemporaryFile,
        "TemporaryDirectory.cleanup": tempfile.TemporaryDirectory.cleanup,
        "shutil.rmtree": shutil.rmtree,
    }
    gettempdir_fn, mkstemp_fn, mkdtemp_fn, ntf_fn = _make_temp_wrappers(vfs, saved)
    tempfile.tempdir = os.path.join(root, "tmp")
    tempfile._name_sequence = _DeterministicNameSequence(seed)  # noqa: SLF001
    tempfile.gettempdir = gettempdir_fn
    tempfile.mkstemp = mkstemp_fn
    tempfile.mkdtemp = mkdtemp_fn
    tempfile.NamedTemporaryFile = ntf_fn
    tempfile.TemporaryFile = _refuse_temporary_file
    tempfile.TemporaryDirectory.cleanup = _refuse_tempdir_cleanup
    shutil.rmtree = _refuse_rmtree
    return saved


def restore(saved):
    """Restore every saved tempfile and shutil attribute by identity."""
    tempfile.tempdir = saved["tempdir"]
    tempfile._name_sequence = saved["_name_sequence"]  # noqa: SLF001
    tempfile.gettempdir = saved["gettempdir"]
    tempfile.mkstemp = saved["mkstemp"]
    tempfile.mkdtemp = saved["mkdtemp"]
    tempfile.NamedTemporaryFile = saved["NamedTemporaryFile"]
    tempfile.TemporaryFile = saved["TemporaryFile"]
    tempfile.TemporaryDirectory.cleanup = saved["TemporaryDirectory.cleanup"]
    shutil.rmtree = saved["shutil.rmtree"]
