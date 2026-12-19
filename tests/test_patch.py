"""Tests for thin os/open interception, refusals, restoration, fds, and path mapping."""

import builtins
import io
import ntpath
import os
from pathlib import Path
import tempfile
import unittest

from blackoutpy.errors import BlackoutpyError, UnsupportedCallError
from blackoutpy.patch import PATCHED_NAMES, REFUSED, map_path
from blackoutpy.session import VIRTUAL_ROOT, activate, run_recorded
from blackoutpy.vfs import Vfs


def _resolve_dotted(name):
    parts = name.split(".")
    obj = {"builtins": builtins, "io": io, "os": os}[parts[0]]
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
                        with self.assertRaises(UnsupportedCallError) as ctx:
                            if name in ("os.truncate", "os.link", "os.symlink"):
                                fn(in_root, in_root_new)
                            elif name == "os.ftruncate":
                                fn(2**30, 0)
                            elif name == "os.sync":
                                fn()
                            else:
                                fn(2**30, 2**30, 0, 1)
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


if __name__ == "__main__":
    unittest.main()
