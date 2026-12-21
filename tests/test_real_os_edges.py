"""Tests for real-OS edge behaviour on directories, the virtual root, and cleanup."""

import errno
import os
import tempfile
import unittest

from blackoutpy import checks
from blackoutpy.errors import UnsupportedCallError
from blackoutpy.session import VIRTUAL_ROOT, activate
from blackoutpy.vfs import Vfs, VfsUnsupportedError


class RealOsEdgesTests(unittest.TestCase):
    """Verify root namespace errors, open(dir), and cleanup invariants."""

    def test_root_calls_raise_oserror_or_named_refusal_never_oplog_error(self):
        """Root mkdir/rmdir/unlink/remove/rename/replace never leak OpLogError."""
        with tempfile.TemporaryDirectory() as tmp:
            # Measure live host error for mkdir on an existing directory.
            with self.assertRaises(OSError) as live_mkdir:
                os.mkdir(tmp)
            live_mkdir_type = type(live_mkdir.exception)

            vfs = Vfs(dirs=("data",), files={"data/f": b"ok"})
            with activate(vfs, root=VIRTUAL_ROOT):
                data_file = os.path.join(VIRTUAL_ROOT, "data", "f")

                with self.assertRaises(live_mkdir_type):
                    os.mkdir(VIRTUAL_ROOT)

                with self.assertRaises(OSError) as rmdir_nonempty:
                    os.rmdir(VIRTUAL_ROOT)
                self.assertEqual(rmdir_nonempty.exception.errno, errno.ENOTEMPTY)

                with self.assertRaises(IsADirectoryError):
                    os.unlink(VIRTUAL_ROOT)
                with self.assertRaises(IsADirectoryError):
                    os.remove(VIRTUAL_ROOT)

                with self.assertRaises(VfsUnsupportedError):
                    os.rename(VIRTUAL_ROOT, data_file)
                with self.assertRaises(VfsUnsupportedError):
                    os.replace(VIRTUAL_ROOT, data_file)

                with self.assertRaises(IsADirectoryError):
                    os.rename(data_file, VIRTUAL_ROOT)
                with self.assertRaises(IsADirectoryError):
                    os.replace(data_file, VIRTUAL_ROOT)

                with self.assertRaises(FileNotFoundError):
                    os.rename(os.path.join(VIRTUAL_ROOT, "missing"), VIRTUAL_ROOT)

        empty_vfs = Vfs()
        with activate(empty_vfs, root=VIRTUAL_ROOT):
            with self.assertRaises(OSError) as rmdir_empty:
                os.rmdir(VIRTUAL_ROOT)
            self.assertEqual(rmdir_empty.exception.errno, errno.EBUSY)

    def test_open_directory_raises_is_a_directory_and_dir_fsync_works(self):
        """open() on a virtual directory raises IsADirectoryError; os.open(O_RDONLY)+fsync works."""
        vfs = Vfs(dirs=("data",))
        with activate(vfs, root=VIRTUAL_ROOT):
            d = os.path.join(VIRTUAL_ROOT, "data")
            for mode in ("r", "rb", "a", "ab", "w", "wb", "r+b"):
                with self.subTest(mode=mode):
                    with self.assertRaises(IsADirectoryError):
                        open(d, mode)

            # Directory descriptors for fsyncdir still work.
            dfd = os.open(d, os.O_RDONLY)
            try:
                os.fsync(dfd)
                with self.assertRaises(IsADirectoryError):
                    open(dfd, "rb", closefd=False)
            finally:
                os.close(dfd)

        self.assertEqual(vfs.oplog()["calls"], [{"call": "fsyncdir", "path": "data"}])

    def test_checks_docstring_describes_contract_without_decision_id(self):
        """checks module docstring states the contract in words instead of D32."""
        doc = checks.__doc__ or ""
        self.assertNotIn("D32", doc)
        self.assertIn("True", doc)

    def test_shutil_rmtree_refused_without_keep_patch_helper(self):
        """shutil.rmtree stays refused via MODULE_REFUSALS without tempdir duplication."""
        import shutil
        vfs = Vfs(dirs=("data",))
        with activate(vfs, root=VIRTUAL_ROOT):
            with self.assertRaises(UnsupportedCallError) as ctx:
                shutil.rmtree(os.path.join(VIRTUAL_ROOT, "data"))
            self.assertIn("shutil.rmtree", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
