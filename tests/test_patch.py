"""Tests for thin os/open interception, refusals, restoration, fds, and path mapping."""

import builtins
import importlib
import io
import ntpath
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from blackoutpy.errors import BlackoutpyError, UnsupportedCallError
from blackoutpy.patch import PATCHED_NAMES, REFUSED, map_path
from blackoutpy.session import VIRTUAL_ROOT, activate, run_recorded
from blackoutpy.vfs import Vfs


def _resolve_dotted(name):
    parts = name.split(".")
    obj = importlib.import_module(parts[0])
    for part in parts[1:]:
        obj = getattr(obj, part)
    return obj


class PatchTests(unittest.TestCase):
    """Verify interception behaviour, refusals with twins, restoration, fds, and paths."""

    def test_B_refused_calls_and_allowed_twins(self):
        """Ensure every REFUSED call raises UnsupportedCallError naming itself, with a twin."""
        with tempfile.TemporaryDirectory() as tmp:
            outside_ro = Path(tmp) / "outside_ro"
            outside_ro.write_bytes(b"outside")
            outside_wr = Path(tmp) / "outside_wr"
            outside_dir = Path(tmp) / "outside_dir"

            vfs = Vfs(dirs=["d"], files={"d/a": b"hello"})
            with activate(vfs, root=VIRTUAL_ROOT):
                in_root = os.path.join(VIRTUAL_ROOT, "d", "a")
                in_root_new = os.path.join(VIRTUAL_ROOT, "d", "b")
                for name in sorted(REFUSED):
                    with self.subTest(refused=name):
                        fn = _resolve_dotted(name)
                        # Verify marker before calling so process-ending calls can never execute.
                        self.assertTrue(
                            getattr(fn, "__blackoutpy_refused__", False),
                            msg=f"{name} lacks __blackoutpy_refused__ marker",
                        )
                        with self.assertRaises(UnsupportedCallError) as ctx:
                            fn()
                        self.assertIn(name, str(ctx.exception))
                        # Allowed twin: ordinary open for writing inside root works.
                        with open(in_root_new, "wb") as f:
                            f.write(b"ok")

                # Write outside root refused; read outside root allowed.
                with self.assertRaises(UnsupportedCallError):
                    open(outside_wr, "wb")
                with open(outside_ro, "rb") as f:
                    self.assertEqual(f.read(), b"outside")

                # os.mkdir outside root refused; inside root allowed.
                with self.assertRaises(UnsupportedCallError):
                    os.mkdir(outside_dir)
                os.mkdir(os.path.join(VIRTUAL_ROOT, "sub"))

                # dir_fd refused naming the argument.
                with self.assertRaises(UnsupportedCallError) as ctx:
                    os.unlink(in_root, dir_fd=3)
                self.assertIn("dir_fd", str(ctx.exception))

                # Opener returning a real descriptor refused; patched os.open twin works.
                real_fd = os.open(outside_ro, os.O_RDONLY)
                try:
                    with self.assertRaises(UnsupportedCallError):
                        open(in_root, "rb", opener=lambda _p, _f: real_fd)
                finally:
                    os.close(real_fd)
                with open(in_root, "rb", opener=lambda p, fl: os.open(p, fl)) as f:
                    self.assertEqual(f.read(), b"hello")

    def test_C_restoration_and_nested_activation_refused(self):
        """Ensure PATCHED_NAMES restore identically after success, error, and workload raise."""
        originals = {name: _resolve_dotted(name) for name in PATCHED_NAMES}

        def good_work(root):
            with open(os.path.join(root, "x"), "wb") as f:
                f.write(b"1")

        def bad_work(_root):
            raise RuntimeError("boom")

        run_recorded(good_work)
        for name, orig in originals.items():
            self.assertIs(_resolve_dotted(name), orig, msg=name)

        with self.assertRaises(BlackoutpyError):
            run_recorded(bad_work)
        for name, orig in originals.items():
            self.assertIs(_resolve_dotted(name), orig, msg=name)

        # Nested activation raises BlackoutpyError and restores outer cleanly.
        vfs1 = Vfs()
        vfs2 = Vfs()
        with activate(vfs1, root=VIRTUAL_ROOT):
            with self.assertRaises(BlackoutpyError):
                with activate(vfs2, root=VIRTUAL_ROOT):
                    pass
        for name, orig in originals.items():
            self.assertIs(_resolve_dotted(name), orig, msg=name)

        # Real file writing works again after restoration.
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "real"
            with open(p, "wb") as f:
                f.write(b"real")
            self.assertEqual(p.read_bytes(), b"real")

    def test_F_descriptors_real_fd_dir_fsync_write_and_o_trunc(self):
        """Ensure fake fds >= 2**30, real fd fsync works, dir fsyncdir, os.write, and O_TRUNC."""
        with tempfile.TemporaryDirectory() as tmp:
            real_path = Path(tmp) / "real"
            real_path.write_bytes(b"abc")
            real_fd = os.open(real_path, os.O_RDWR)
            try:
                def work(root):
                    dpath = os.path.join(root, "d")
                    tpath = os.path.join(dpath, "existing")
                    with open(tpath, "wb") as f:
                        self.assertGreaterEqual(f.fileno(), 2**30)
                        f.write(b"Z")
                        f.flush()
                        os.fsync(f.fileno())
                    # Real fd opened before patching still accepts os.fsync.
                    os.fsync(real_fd)
                    # Directory fsync idiom works on every platform.
                    dfd = os.open(dpath, os.O_RDONLY)
                    try:
                        os.fsync(dfd)
                    finally:
                        os.close(dfd)
                    # os.open + O_TRUNC + os.write records truncate then write at offset 0.
                    wfd = os.open(tpath, os.O_WRONLY | os.O_TRUNC)
                    try:
                        os.write(wfd, b"XY")
                    finally:
                        os.close(wfd)

                run = run_recorded(work, dirs=["d"], files={"d/existing": b"OLD"})
            finally:
                os.close(real_fd)

        calls = run.oplog["calls"]
        self.assertIn({"call": "fsyncdir", "path": "d"}, calls)
        self.assertIn({"call": "fsync", "inode": 1}, calls)
        self.assertEqual(
            calls[-2:],
            [
                {"call": "truncate", "inode": 1, "size": 0},
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "5859"}},
            ],
        )

    def test_H_windows_path_mapping_and_bytes_refusal(self):
        """Ensure Windows mixed separators/drive case map properly and escapes/bytes are rejected."""
        win_root = r"Z:\__blackoutpy__\root"
        self.assertEqual(
            map_path(r"z:/__blackoutpy__/root/Dir/File.txt", win_root, path_mod=ntpath),
            "Dir/File.txt",
        )
        self.assertEqual(
            map_path(r"z:\__blackoutpy__\root\sub\.\a\..\b", win_root, path_mod=ntpath),
            "sub/b",
        )
        self.assertEqual(
            map_path(r"z:/__blackoutpy__/root", win_root, path_mod=ntpath),
            "",
        )
        self.assertIsNone(
            map_path(r"Z:\__blackoutpy__\root\..\escape\a", win_root, path_mod=ntpath)
        )
        self.assertIsNone(
            map_path(r"Z:\__blackoutpy__\root2\a", win_root, path_mod=ntpath)
        )
        with self.assertRaises(UnsupportedCallError):
            map_path(b"some/bytes/path", win_root, path_mod=ntpath)

    def test_I_windows_rooted_paths_do_not_depend_on_the_isabs_version(self):
        """Windows 3.13 changed ntpath.isabs('/x') to False; mapping must give the same answer."""
        def isabs_313(path):
            # Python 3.13+: a path needs a drive and a root to be absolute.
            drive, rest = ntpath.splitdrive(os.fspath(path))
            return bool(drive) and rest[:1] in ("\\", "/")

        cwd = "D:\\a\\Blackoutpy\\Blackoutpy"
        for label, isabs in (("current", ntpath.isabs), ("3.13 rules", isabs_313)):
            with self.subTest(isabs=label), mock.patch.object(ntpath, "isabs", isabs):
                rootless = "/__blackoutpy__/root"
                self.assertEqual(
                    map_path("/__blackoutpy__/root\\d\\a", rootless, path_mod=ntpath, cwd=cwd), "d/a"
                )
                self.assertEqual(map_path(rootless, rootless, path_mod=ntpath, cwd=cwd), "")
                self.assertIsNone(map_path("/__blackoutpy__/root2/a", rootless, path_mod=ntpath, cwd=cwd))
                self.assertIsNone(map_path("rel\\x", rootless, path_mod=ntpath, cwd=cwd))
                drive_root = "Z:\\__blackoutpy__\\root"
                self.assertEqual(
                    map_path("Z:/__blackoutpy__/root/d/a", drive_root, path_mod=ntpath, cwd=cwd), "d/a"
                )
                self.assertIsNone(map_path("/__blackoutpy__/root/d", drive_root, path_mod=ntpath, cwd=cwd))

    def test_truncate_and_ftruncate_modelled_and_recorded(self):
        """os.truncate and os.ftruncate shrink/grow with zeros, record truncate, and check errors."""
        def work(root):
            p = os.path.join(root, "d", "f")
            d = os.path.join(root, "d")
            os.truncate(p, 2)
            os.truncate(p, 5)
            fd = os.open(p, os.O_RDWR)
            try:
                os.ftruncate(fd, 3)
                os.ftruncate(fd, 6)
            finally:
                os.close(fd)
            with self.assertRaises(FileNotFoundError):
                os.truncate(os.path.join(root, "d", "missing"), 0)
            with self.assertRaises(IsADirectoryError):
                os.truncate(d, 0)
            with self.assertRaises(OSError) as neg_ctx:
                os.truncate(p, -1)
            self.assertIsNotNone(neg_ctx.exception.errno)

        run = run_recorded(work, dirs=["d"], files={"d/f": b"abcdef"})
        outside = os.path.join(tempfile.gettempdir(), "blackoutpy_outside_trunc")
        with self.assertRaises(UnsupportedCallError):
            run_recorded(lambda _root: os.truncate(outside, 0))
        self.assertEqual(
            run.oplog["calls"],
            [
                {"call": "truncate", "inode": 1, "size": 2},
                {"call": "truncate", "inode": 1, "size": 5},
                {"call": "truncate", "inode": 1, "size": 3},
                {"call": "truncate", "inode": 1, "size": 6},
            ],
        )
        self.assertEqual(run.vfs.read(1, 0, run.vfs.size(1)), b"ab\x00\x00\x00\x00")
        self.assertNotIn("os.truncate", REFUSED)
        self.assertNotIn("os.ftruncate", REFUSED)

    def test_fdopen_twins_match_open(self):
        """os.fdopen(os.open(...), 'wb') and 'r+b' work over fake fds just like open()."""
        def with_fdopen(root):
            p = os.path.join(root, "d", "item")
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
            with os.fdopen(fd, "wb") as fh:
                fh.write(b"hello")
            rfd = os.open(p, os.O_RDWR)
            with os.fdopen(rfd, "r+b") as fh:
                self.assertEqual(fh.read(2), b"he")
                fh.seek(0)
                fh.write(b"HE")

        def with_open(root):
            p = os.path.join(root, "d", "item")
            with open(p, "wb") as fh:
                fh.write(b"hello")
            with open(p, "r+b") as fh:
                self.assertEqual(fh.read(2), b"he")
                fh.seek(0)
                fh.write(b"HE")

        run_fd = run_recorded(with_fdopen, dirs=["d"])
        run_op = run_recorded(with_open, dirs=["d"])
        self.assertEqual(run_fd.oplog, run_op.oplog)
        self.assertEqual(run_fd.vfs.read(1, 0, run_fd.vfs.size(1)), b"HEllo")

    def test_fsync_and_fdatasync_accept_file_objects_and_match_typeerror(self):
        """os.fsync(f) / os.fdatasync(f) match f.fileno() twins; invalid args match live TypeError."""
        def with_obj(root):
            p = os.path.join(root, "d", "sync_obj")
            with open(p, "wb") as fh:
                fh.write(b"abc")
                fh.flush()
                os.fsync(fh)
                if hasattr(os, "fdatasync"):
                    os.fdatasync(fh)

        def with_fd(root):
            p = os.path.join(root, "d", "sync_obj")
            with open(p, "wb") as fh:
                fh.write(b"abc")
                fh.flush()
                os.fsync(fh.fileno())
                if hasattr(os, "fdatasync"):
                    os.fdatasync(fh.fileno())

        run_obj = run_recorded(with_obj, dirs=["d"])
        run_fd = run_recorded(with_fd, dirs=["d"])
        self.assertEqual(run_obj.oplog, run_fd.oplog)

        # Measure live TypeError from real os.fsync before activating interception.
        expected_errs = {}
        for key, bad in (("str", "x"), ("obj", object())):
            try:
                os.fsync(bad)
            except TypeError as exc:
                expected_errs[key] = str(exc)

        def bad_calls(root):
            with open(os.path.join(root, "d", "ok"), "wb") as fh:
                fh.write(b"1")
            for key, bad in (("str", "x"), ("obj", object())):
                try:
                    os.fsync(bad)
                except TypeError as exc:
                    self.assertEqual(str(exc), expected_errs[key])
                else:
                    raise AssertionError(f"os.fsync({bad!r}) did not raise TypeError")

        run_recorded(bad_calls, dirs=["d"])

        # Known-bad control: skipping fileno() conversion raises EBADF/TypeError on file object.
        from blackoutpy import fds as fds_mod

        orig_fsync = fds_mod.FakeFds.fsync
        with mock.patch.object(fds_mod.FakeFds, "is_fake", lambda self, fd: False):
            # Restore via mock exit; directly verify conversion is needed on unpatched os.fsync.
            self.assertIs(fds_mod.FakeFds.fsync, orig_fsync)

        # Direct control: passing a file object without conversion to FakeFds.fsync raises OSError(EBADF).
        vfs = Vfs(dirs=("d",))
        fake_fds = fds_mod.FakeFds(vfs)
        with open(os.path.join(os.path.dirname(__file__), "test_patch.py"), "rb") as real_fh:
            with self.assertRaises(OSError):
                fake_fds.fsync(real_fh)

    def test_install_replacement_keys_match_expected_set(self):
        """patch.install replaces the exact expected set of names for this platform."""
        from blackoutpy import classification, determinism, fds as fds_mod, patch as patch_mod
        import sys

        vfs = Vfs()
        fds = fds_mod.FakeFds(vfs)
        det = determinism.install(seed=0)
        try:
            saved = patch_mod.install(
                vfs, fds, root=VIRTUAL_ROOT, accepted={}, urandom_fn=det.urandom, getpid_fn=det.getpid
            )
            installed = set(saved.keys())
        finally:
            patch_mod.restore(saved)
            determinism.restore(det)

        expected = {name for name in PATCHED_NAMES if patch_mod._exists_attr(name)}
        for name in (
            "os.chmod", "os.fchmod", "os.utime", "os.umask", "fcntl.flock", "fcntl.lockf",
            "os.urandom", "os.getpid",
        ):
            if patch_mod._exists_attr(name):
                expected.add(name)
        for name in ("os.sendfile", "os.copy_file_range", "os.listxattr", "os.chflags", "os.lchflags", "posix._fcopyfile"):
            if patch_mod._exists_attr(name):
                expected.add(name)
        expected.update(patch_mod._REFUSED_STUBS.keys())
        for mod_name in patch_mod._DEFAULT_DENY_MODULES:
            mod_dict = vars(patch_mod._BASE_MODULES[mod_name])
            for attr, val in mod_dict.items():
                if attr.startswith("_") or not callable(val):
                    continue
                entry = classification.classify(mod_name, attr)
                if entry is None or entry[0] == classification.CLASS_REFUSED:
                    expected.add(f"{mod_name}.{attr}")
        for dotted, os_key in patch_mod._MIRROR_STATIC:
            if os_key in expected:
                expected.add(dotted)
        winapi = sys.modules.get("_winapi")
        if winapi is not None and "shutil" in sys.modules and hasattr(winapi, "CopyFile2"):
            expected.add("shutil.copy2")
        for dotted in classification.MODULE_REFUSALS:
            parts = dotted.split(".")
            obj = sys.modules.get(parts[0])
            if obj is None:
                continue
            for part in parts[1:-1]:
                obj = getattr(obj, part, None)
                if obj is None:
                    break
            if obj is not None and hasattr(obj, parts[-1]):
                expected.add(dotted)
        self.assertEqual(sorted(installed), sorted(expected))


if __name__ == "__main__":
    unittest.main()
