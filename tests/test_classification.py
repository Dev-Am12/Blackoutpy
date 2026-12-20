"""Tests for classification table, runtime default-deny, and ACCEPTED calls (step 3.2a)."""

import importlib
import importlib.util
import io
import json
import os
import unittest

from blackoutpy import check_saver, classification, run_recorded
from blackoutpy.errors import UnsupportedCallError
from blackoutpy.session import VIRTUAL_ROOT, activate
from blackoutpy.vfs import Vfs


def _load_modules():
    mods = {"os": os, "io": io}
    for name in ("posix", "nt", "fcntl"):
        try:
            mods[name] = importlib.import_module(name)
        except ImportError:
            pass
    return mods


def _public_callables(mod):
    return sorted(
        name
        for name in vars(mod)
        if not name.startswith("_") and callable(getattr(mod, name))
    )


class ClassificationTests(unittest.TestCase):
    """Acceptance A to F for blackoutpy.classification and runtime default-deny."""

    def test_A_every_public_callable_is_classified_with_control(self):
        """Every public callable in os, posix/nt, io, and fcntl is classified; drop-one fails."""
        mods = _load_modules()
        missing = []
        for mod_name, mod in mods.items():
            for attr in _public_callables(mod):
                if classification.classify(mod_name, attr) is None:
                    missing.append(f"{mod_name}.{attr}")
        self.assertEqual(missing, [], msg=f"unclassified callables: {missing}")

        # Known-bad control: removing one exact entry (with no family match) makes it fail.
        victim = "os.chmod"
        self.assertIn(victim, classification.EXACT)
        copy_exact = dict(classification.EXACT)
        del copy_exact[victim]
        self.assertIsNone(
            classification.classify("os", "chmod", exact=copy_exact, family_rules=classification.FAMILY_RULES),
            msg=f"control failed: {victim} was still classified after removal",
        )

    def test_B_no_name_has_two_classes(self):
        """No name on this interpreter or in synthetic cross-platform list matches two families."""
        mods = _load_modules()
        candidates = []
        for mod_name, mod in mods.items():
            for attr in _public_callables(mod):
                candidates.append((mod_name, attr))
        candidates.extend([
            ("os", "fork"),
            ("os", "execve"),
            ("os", "spawnl"),
            ("os", "posix_spawn"),
            ("os", "wait4"),
            ("os", "killpg"),
            ("os", "sched_getaffinity"),
            ("os", "pidfd_open"),
            ("os", "eventfd"),
            ("os", "timerfd_create"),
            ("os", "getxattr"),
            ("os", "setxattr"),
            ("os", "WIFEXITED"),
            ("os", "getuid"),
            ("os", "setgid"),
        ])
        for mod_name, attr in candidates:
            matches = classification.matching_family_rules(mod_name, attr)
            self.assertLessEqual(
                len(matches),
                1,
                msg=f"{mod_name}.{attr} matched multiple family rules: {matches}",
            )

    def test_C_fake_name_injection_refused_and_restored(self):
        """Unclassified fake callables added to os and io are refused by default and restored."""
        fake_os = lambda *a, **kw: 1  # noqa: E731
        fake_io = lambda *a, **kw: 2  # noqa: E731
        os.zzz_blackoutpy_fake = fake_os
        io.zzz_blackoutpy_fake = fake_io
        try:
            with self.assertRaises(UnsupportedCallError) as ctx_os:
                run_recorded(lambda _root: os.zzz_blackoutpy_fake())
            self.assertIn("os.zzz_blackoutpy_fake", str(ctx_os.exception))
            self.assertIn("refused by default", str(ctx_os.exception))
            self.assertIs(os.zzz_blackoutpy_fake, fake_os)

            with self.assertRaises(UnsupportedCallError) as ctx_io:
                run_recorded(lambda _root: io.zzz_blackoutpy_fake())
            self.assertIn("io.zzz_blackoutpy_fake", str(ctx_io.exception))
            self.assertIn("refused by default", str(ctx_io.exception))
            self.assertIs(io.zzz_blackoutpy_fake, fake_io)
        finally:
            delattr(os, "zzz_blackoutpy_fake")
            delattr(io, "zzz_blackoutpy_fake")

    def test_D_pure_names_untouched_by_identity(self):
        """PURE callables keep object identity inside an active session."""
        orig_getcwd = os.getcwd
        orig_fspath = os.fspath
        orig_bytesio = io.BytesIO
        vfs = Vfs(dirs=("d",), files={"d/a": b"1"})
        with activate(vfs, root=VIRTUAL_ROOT):
            self.assertIs(os.getcwd, orig_getcwd)
            self.assertIs(os.fspath, orig_fspath)
            self.assertIs(io.BytesIO, orig_bytesio)

    def test_E_accepted_calls_run_counted_and_reported(self):
        """os.chmod is accepted and reported; missing raises ENOENT; outside root refused."""
        def load_json(path):
            with open(path, "rb") as fh:
                return json.loads(fh.read().decode("utf-8"))

        def save_plain(path, value):
            dirpath = os.path.dirname(path)
            tmp = os.path.join(dirpath, "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(json.dumps(value).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        def save_with_chmod(path, value):
            dirpath = os.path.dirname(path)
            tmp = os.path.join(dirpath, "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(json.dumps(value).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        rep_plain = check_saver(save_plain, load_json, {"k": 1}, {"k": 2})
        rep_chmod = check_saver(save_with_chmod, load_json, {"k": 1}, {"k": 2})
        self.assertEqual(rep_chmod.verdicts["ATOMICITY"].text, rep_plain.verdicts["ATOMICITY"].text)
        self.assertEqual(rep_chmod.verdicts["DURABILITY"].text, rep_plain.verdicts["DURABILITY"].text)
        self.assertNotIn("accepted:", rep_plain.text)
        self.assertIn("accepted:   chmod x1 (run, not modelled)", rep_chmod.text)

        # Missing file raises FileNotFoundError; outside root raises UnsupportedCallError.
        vfs = Vfs(dirs=("d",), files={"d/f": b"x"})
        with activate(vfs, root=VIRTUAL_ROOT):
            with self.assertRaises(FileNotFoundError):
                os.chmod(os.path.join(VIRTUAL_ROOT, "d", "missing"), 0o600)
            with self.assertRaises(UnsupportedCallError):
                os.chmod(os.path.join(os.path.dirname(VIRTUAL_ROOT), "outside_chmod"), 0o600)

        # POSIX flock/lockf accepted on fake descriptors (skipped on Windows where fcntl absent).
        if importlib.util.find_spec("fcntl") is not None:
            fcntl_mod = importlib.import_module("fcntl")

            def use_flock(root):
                p = os.path.join(root, "f")
                with open(p, "wb") as fh:
                    fcntl_mod.flock(fh.fileno(), fcntl_mod.LOCK_EX)
                    fcntl_mod.lockf(fh.fileno(), fcntl_mod.LOCK_EX)
                    fh.write(b"ok")

            run_fl = run_recorded(use_flock)
            self.assertEqual(run_fl.accepted.get("flock"), 1)
            self.assertEqual(run_fl.accepted.get("lockf"), 1)

        # F-38: os.umask is accepted (starts at 0o022, returns previous, restores after run/error).
        self.assertEqual(classification.classify("os", "umask")[0], classification.CLASS_ACCEPTED)
        self.assertEqual(classification.classify("os", "register_at_fork")[0], classification.CLASS_REFUSED)
        real_umask = os.umask(0o022)
        os.umask(real_umask)
        orig_umask_fn = os.umask

        def save_with_umask(path, value):
            m1 = os.umask(0o077)
            m2 = os.umask(0o027)
            if (m1, m2) != (0o022, 0o077):
                raise AssertionError(f"unexpected umask sequence: {(m1, m2)!r}")
            save_plain(path, value)

        rep_umask = check_saver(save_with_umask, load_json, {"k": 1}, {"k": 2})
        self.assertIn("accepted:   umask x2 (run, not modelled)", rep_umask.text)
        self.assertIs(os.umask, orig_umask_fn)
        after_umask = os.umask(0o022)
        os.umask(after_umask)
        self.assertEqual(after_umask, real_umask)

        # Error inside session still restores os.umask identically.
        vfs_err = Vfs(dirs=("d",), files={"d/f": b"x"})
        with self.assertRaises(RuntimeError):
            with activate(vfs_err, root=VIRTUAL_ROOT):
                self.assertEqual(os.umask(0o077), 0o022)
                raise RuntimeError("boom")
        self.assertIs(os.umask, orig_umask_fn)
        after_err_umask = os.umask(0o022)
        os.umask(after_err_umask)
        self.assertEqual(after_err_umask, real_umask)

    def test_F_every_refused_callable_has_marker_before_call(self):
        """Every REFUSED callable on this interpreter carries __blackoutpy_refused__ and raises."""
        mods = _load_modules()
        vfs = Vfs(dirs=("d",), files={"d/f": b"x"})
        with activate(vfs, root=VIRTUAL_ROOT):
            for mod_name, mod in mods.items():
                for attr in _public_callables(mod):
                    entry = classification.classify(mod_name, attr)
                    if entry is None or entry[0] != classification.CLASS_REFUSED:
                        continue
                    obj = getattr(mod, attr)
                    # Check marker BEFORE calling so os._exit/kill/fork can never run!
                    self.assertTrue(
                        getattr(obj, "__blackoutpy_refused__", False),
                        msg=f"{mod_name}.{attr} lacks __blackoutpy_refused__ marker",
                    )
                    with self.subTest(refused=f"{mod_name}.{attr}"):
                        with self.assertRaises(UnsupportedCallError) as ctx:
                            obj()
                        self.assertIn(f"{mod_name}.{attr}", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
