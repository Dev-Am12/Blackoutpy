"""Tests for shutil honest ENOSYS/ENOTSUP fallbacks and module refusals (step 3.2c)."""

import asyncio
import errno
import importlib
import json
import mmap
import os
import shutil
import sqlite3
import subprocess
import threading
import unittest

from blackoutpy import check_saver, patch, run_recorded
from blackoutpy.errors import UnsupportedCallError
from blackoutpy.session import VIRTUAL_ROOT, activate
from blackoutpy.vfs import Vfs


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _save_backup_manual(path, value):
    if os.path.exists(path):
        bak = path + ".bak"
        with open(path, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def _save_backup_copy(path, value):
    if os.path.exists(path):
        shutil.copy(path, path + ".bak")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def _save_backup_copyfile(path, value):
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def _save_backup_copy2(path, value):
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def _save_with_move(path, value):
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    shutil.move(tmp, path)
    dfd = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


class ShutilAndModulesTests(unittest.TestCase):
    """Acceptance A to D for step 3.2c."""

    def test_A_shutil_copy_variants_and_move_match_twins(self):
        """shutil.copy, copyfile, copy2 match manual twin; same-dir move matches S5."""
        old = {"theme": "dark", "volume": 3}
        new = {"theme": "light", "volume": 7}

        rep_manual = check_saver(_save_backup_manual, _load_json, old, new)
        self.assertEqual(rep_manual.verdicts["ATOMICITY"].text, "UNSAFE")
        self.assertEqual(rep_manual.verdicts["DURABILITY"].text, "UNSAFE")

        for label, saver in (
            ("copy", _save_backup_copy),
            ("copyfile", _save_backup_copyfile),
            ("copy2", _save_backup_copy2),
        ):
            with self.subTest(saver=label):
                rep = check_saver(saver, _load_json, old, new)
                self.assertEqual(
                    rep.verdicts["ATOMICITY"].text,
                    rep_manual.verdicts["ATOMICITY"].text,
                )
                self.assertEqual(
                    rep.verdicts["DURABILITY"].text,
                    rep_manual.verdicts["DURABILITY"].text,
                )

        rep_move = check_saver(_save_with_move, _load_json, old, new)
        self.assertEqual(rep_move.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep_move.verdicts["DURABILITY"].text, "SAFE")

    @unittest.skipUnless(
        hasattr(os, "sendfile") or hasattr(os, "copy_file_range"),
        "POSIX-only: os.sendfile and os.copy_file_range do not exist on Windows",
    )
    def test_B_direct_sendfile_and_copy_file_range_raise_enosys(self):
        """Direct os.sendfile and os.copy_file_range raise OSError(errno.ENOSYS)."""
        vfs = Vfs(dirs=("d",), files={"d/a": b"abc", "d/b": b""})
        with activate(vfs, root=VIRTUAL_ROOT):
            if hasattr(os, "sendfile"):
                with self.assertRaises(OSError) as ctx:
                    os.sendfile(0, 1, 0, 1)
                self.assertEqual(ctx.exception.errno, errno.ENOSYS)
            if hasattr(os, "copy_file_range"):
                with self.assertRaises(OSError) as ctx:
                    os.copy_file_range(0, 1, 1)
                self.assertEqual(ctx.exception.errno, errno.ENOSYS)

    @unittest.skipUnless(
        hasattr(os, "listxattr"),
        "POSIX-only: os.listxattr does not exist on Windows",
    )
    def test_B_direct_listxattr_raises_enotsup(self):
        """Direct os.listxattr raises OSError(errno.ENOTSUP) with path as filename."""
        vfs = Vfs(dirs=("d",), files={"d/a": b"abc"})
        with activate(vfs, root=VIRTUAL_ROOT):
            target = os.path.join(VIRTUAL_ROOT, "d", "a")
            with self.assertRaises(OSError) as ctx:
                os.listxattr(target)
            self.assertEqual(ctx.exception.errno, errno.ENOTSUP)
            self.assertEqual(ctx.exception.filename, target)

    def test_B_errno_stub_helpers_direct(self):
        """Errno stub helpers raise ENOSYS and ENOTSUP with path preserved."""
        with self.assertRaises(OSError) as ctx_sys:
            patch._enosys(0, 1, 0, 1)  # noqa: SLF001
        self.assertEqual(ctx_sys.exception.errno, errno.ENOSYS)
        with self.assertRaises(OSError) as ctx_sup:
            patch._listxattr_enotsup("d/a", follow_symlinks=True)  # noqa: SLF001
        self.assertEqual(ctx_sup.exception.errno, errno.ENOTSUP)
        self.assertEqual(ctx_sup.exception.filename, "d/a")

    def test_C_module_refusals_and_internal_thread_twin(self):
        """Named module calls are refused with alternatives; internal thread runs."""
        def _run_case(fn):
            return run_recorded(fn, dirs=("d",), files={"d/a": b"1"})

        def _call_asyncio_run(_r):
            coro = asyncio.sleep(0)
            try:
                asyncio.run(coro)
            finally:
                coro.close()

        cases = (
            (
                "shutil.copytree",
                lambda r: shutil.copytree(os.path.join(r, "d"), os.path.join(r, "d2")),
                "shutil.copytree",
            ),
            (
                "shutil.rmtree",
                lambda r: shutil.rmtree(os.path.join(r, "d")),
                "shutil.rmtree",
            ),
            (
                "subprocess.run",
                lambda _r: subprocess.run(["echo", "hi"], check=False),
                "subprocess.Popen",
            ),
            (
                "subprocess.Popen",
                lambda _r: subprocess.Popen(["echo", "hi"]),
                "subprocess.Popen",
            ),
            (
                "mmap.mmap",
                lambda _r: mmap.mmap(-1, 16),
                "mmap.mmap",
            ),
            (
                "sqlite3.connect",
                lambda _r: sqlite3.connect(":memory:"),
                "sqlite3.connect",
            ),
            (
                "threading.Thread.start",
                lambda _r: threading.Thread(target=lambda: None).start(),
                "threading.Thread.start",
            ),
            (
                "asyncio.run",
                _call_asyncio_run,
                "asyncio.run",
            ),
        )
        for label, fn, expected_name in cases:
            with self.subTest(call=label):
                with self.assertRaises(UnsupportedCallError) as ctx:
                    _run_case(fn)
                self.assertIn(expected_name, str(ctx.exception))

        # Twin: internal thread carrying _blackoutpy_internal = True starts and joins.
        ran = []

        def _internal_thread_work(root):
            t = threading.Thread(target=lambda: ran.append(True))
            t._blackoutpy_internal = True  # noqa: SLF001
            t.start()
            t.join()
            with open(os.path.join(root, "d", "ok"), "wb") as fh:
                fh.write(b"1")

        run_recorded(_internal_thread_work, dirs=("d",))
        self.assertEqual(ran, [True, True])

    def test_D_module_attributes_restored_and_swallowed_refusal_exit_2(self):
        """Patched module attributes restore identically; swallowed refusal exits 2."""
        originals = {
            "shutil.copytree": shutil.copytree,
            "shutil.rmtree": shutil.rmtree,
            "subprocess.Popen": subprocess.Popen,
            "mmap.mmap": mmap.mmap,
            "sqlite3.connect": sqlite3.connect,
            "threading.Thread.start": threading.Thread.start,
            "asyncio.run": asyncio.run,
        }

        def _current():
            return {
                "shutil.copytree": shutil.copytree,
                "shutil.rmtree": shutil.rmtree,
                "subprocess.Popen": subprocess.Popen,
                "mmap.mmap": mmap.mmap,
                "sqlite3.connect": sqlite3.connect,
                "threading.Thread.start": threading.Thread.start,
                "asyncio.run": asyncio.run,
            }

        def _ok(root):
            with open(os.path.join(root, "x"), "wb") as fh:
                fh.write(b"1")

        def _fail(_root):
            raise RuntimeError("boom")

        run_recorded(_ok)
        for name, orig in originals.items():
            self.assertIs(_current()[name], orig, msg=name)

        with self.assertRaises(Exception):
            run_recorded(_fail)
        for name, orig in originals.items():
            self.assertIs(_current()[name], orig, msg=name)

        # F-16: swallowed module refusal still raises UnsupportedCallError (exit_code 2).
        def _swallow(root):
            try:
                subprocess.Popen(["echo", "hi"])
            except Exception:
                pass
            with open(os.path.join(root, "x"), "wb") as fh:
                fh.write(b"1")

        with self.assertRaises(UnsupportedCallError) as ctx:
            run_recorded(_swallow)
        self.assertEqual(ctx.exception.exit_code, 2)
        self.assertIn("caught this error and carried on", str(ctx.exception))
        for name, orig in originals.items():
            self.assertIs(_current()[name], orig, msg=name)

        # Marker check on unconditional module refusal stubs inside activate().
        vfs = Vfs(dirs=("d",))
        with activate(vfs, root=VIRTUAL_ROOT):
            for obj in (
                shutil.copytree,
                shutil.rmtree,
                subprocess.Popen,
                mmap.mmap,
                sqlite3.connect,
                asyncio.run,
            ):
                self.assertTrue(getattr(obj, "__blackoutpy_refused__", False), msg=repr(obj))


    def test_E_macos_fcopyfile_fast_path_falls_back_to_read_and_write(self):
        """shutil.copyfile on macOS calls posix._fcopyfile; it must fall back, not fail with EBADF."""
        if os.name != "posix":
            self.skipTest("POSIX-only: shutil uses posix._fcopyfile on macOS")
        posix = importlib.import_module("posix")
        if not hasattr(posix, "_fcopyfile"):
            # Simulate macOS: the real call fails with EBADF on a descriptor the kernel does not know.
            def _real_like(infd, outfd, flags):
                raise OSError(errno.EBADF, os.strerror(errno.EBADF))

            posix._fcopyfile = _real_like
            self.addCleanup(delattr, posix, "_fcopyfile")
            if not hasattr(posix, "_COPYFILE_DATA"):
                posix._COPYFILE_DATA = 2
                self.addCleanup(delattr, posix, "_COPYFILE_DATA")
            old_flag = getattr(shutil, "_HAS_FCOPYFILE", False)
            shutil._HAS_FCOPYFILE = True
            self.addCleanup(setattr, shutil, "_HAS_FCOPYFILE", old_flag)
        old = {"theme": "dark", "volume": 3}
        new = {"theme": "light", "volume": 7}
        rep = check_saver(_save_backup_copyfile, _load_json, old, new)
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "UNSAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "UNSAFE")


if __name__ == "__main__":
    unittest.main()
