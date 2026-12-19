"""Tests for simulated file descriptors in blackoutpy.fds."""

import errno
import os
import tempfile
import unittest

from blackoutpy import model
from blackoutpy.fds import FakeFds
from blackoutpy.vfs import Vfs, VfsUnsupportedError


class FakeFdsTests(unittest.TestCase):
    """Verify open flags, allocation, directory fds, append, truncate, and errno rules."""

    def test_open_flags_and_allowed_twins(self):
        """Ensure every supported/refused open flag combination matches item 1."""
        vfs = Vfs(dirs=["d"], files={"d/existing": b"HELLO", "f": b"X"})
        fds = FakeFds(vfs)

        # Missing without O_CREAT -> ENOENT; twin with O_CREAT succeeds.
        with self.assertRaises(OSError) as ctx:
            fds.open_path("d/miss", os.O_RDONLY)
        self.assertEqual(ctx.exception.errno, errno.ENOENT)
        fd_new = fds.open_path("d/miss", os.O_WRONLY | os.O_CREAT)
        self.assertTrue(fds.is_fake(fd_new))
        fds.close(fd_new)

        # O_CREAT | O_EXCL on existing -> EEXIST; twin on missing succeeds.
        with self.assertRaises(OSError) as ctx:
            fds.open_path("f", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        self.assertEqual(ctx.exception.errno, errno.EEXIST)
        fd_excl = fds.open_path("fresh", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        fds.close(fd_excl)

        # O_TRUNC with O_RDONLY -> VfsUnsupportedError; twin with O_WRONLY succeeds.
        with self.assertRaises(VfsUnsupportedError) as ctx:
            fds.open_path("d/existing", os.O_RDONLY | os.O_TRUNC)
        self.assertIn("O_TRUNC", str(ctx.exception))
        fd_trunc = fds.open_path("d/existing", os.O_WRONLY | os.O_TRUNC)
        fds.close(fd_trunc)

        # Opening a directory writable -> EISDIR; twin O_RDONLY succeeds.
        with self.assertRaises(OSError) as ctx:
            fds.open_path("d", os.O_WRONLY)
        self.assertEqual(ctx.exception.errno, errno.EISDIR)
        fd_dir = fds.open_path("d", os.O_RDONLY)
        fds.close(fd_dir)

        if hasattr(os, "O_DIRECTORY"):
            with self.assertRaises(OSError) as ctx:
                fds.open_path("f", os.O_RDONLY | os.O_DIRECTORY)
            self.assertEqual(ctx.exception.errno, errno.ENOTDIR)
            fd_ok_dir = fds.open_path("d", os.O_RDONLY | os.O_DIRECTORY)
            fds.close(fd_ok_dir)

        # Parent is a file -> ENOTDIR; parent missing -> ENOENT.
        with self.assertRaises(OSError) as ctx:
            fds.open_path("f/child", os.O_RDONLY)
        self.assertEqual(ctx.exception.errno, errno.ENOTDIR)
        with self.assertRaises(OSError) as ctx:
            fds.open_path("no_dir/child", os.O_RDONLY)
        self.assertEqual(ctx.exception.errno, errno.ENOENT)

        model.load_oplog(vfs.oplog())

    def test_refused_and_unknown_flags_name_themselves(self):
        """Ensure refused flags and unknown bits raise VfsUnsupportedError naming the flag."""
        vfs = Vfs(files={"f": b"a"})
        fds = FakeFds(vfs)
        refused_names = ("O_SYNC", "O_DSYNC", "O_RSYNC", "O_DIRECT", "O_NONBLOCK", "O_TMPFILE")
        for name in refused_names:
            bit = getattr(os, name, 0)
            if bit:
                with self.subTest(flag=name):
                    with self.assertRaises(VfsUnsupportedError) as ctx:
                        fds.open_path("f", os.O_RDONLY | bit)
                    self.assertIn(name, str(ctx.exception))

        # Unknown flag bit outside every known mask.
        unknown_bit = 1 << 29
        with self.assertRaises(VfsUnsupportedError) as ctx:
            fds.open_path("f", os.O_RDONLY | unknown_bit)
        self.assertIn(f"{unknown_bit:#x}", str(ctx.exception))

        # Harmless flags defined on this platform are accepted and ignored.
        harmless = 0
        for name in ("O_CLOEXEC", "O_BINARY", "O_NOINHERIT", "O_NOCTTY", "O_NOFOLLOW", "O_LARGEFILE"):
            harmless |= getattr(os, name, 0)
        fd = fds.open_path("f", os.O_RDONLY | harmless)
        self.assertEqual(fds.read(fd, 5), b"a")
        fds.close(fd)
        model.load_oplog(vfs.oplog())

    def test_lowest_free_allocation_from_2_pow_30_and_reuse(self):
        """Ensure fds start at 2**30 and reuse the lowest freed descriptor."""
        base = 2 ** 30
        vfs = Vfs(files={"a": b"1", "b": b"2"})
        fds = FakeFds(vfs)
        fd0 = fds.open_path("a", os.O_RDONLY)
        fd1 = fds.open_path("b", os.O_RDONLY)
        fd2 = fds.open_path("a", os.O_RDONLY)
        self.assertEqual((fd0, fd1, fd2), (base, base + 1, base + 2))
        fds.close(fd1)
        fd_reused = fds.open_path("b", os.O_RDONLY)
        self.assertEqual(fd_reused, base + 1)
        self.assertFalse(fds.is_fake(3))
        for fd in (fd0, fd_reused, fd2):
            fds.close(fd)
        model.load_oplog(vfs.oplog())

    def test_directory_descriptors_fsync_and_refuse_io(self):
        """Ensure directory descriptors record fsyncdir (including root '') and reject I/O."""
        vfs = Vfs(dirs=["d"])
        fds = FakeFds(vfs)
        fd_root = fds.open_path("", os.O_RDONLY)
        fd_sub = fds.open_path("d", os.O_RDONLY)
        fds.fsync(fd_root)
        fds.fdatasync(fd_sub)
        # POSIX answers: read on a directory is EISDIR; write on a read-only descriptor is
        # EBADF. tests/test_conformance_quick.py compares both with the real OS on POSIX.
        for bad_op, expected in (
            (lambda: fds.read(fd_sub, 1), errno.EISDIR),
            (lambda: fds.write(fd_sub, b"x"), errno.EBADF),
        ):
            with self.assertRaises(OSError) as ctx:
                bad_op()
            self.assertEqual(ctx.exception.errno, expected)
        # lseek on a directory is filesystem-dependent on real systems: refused by name.
        with self.assertRaises(VfsUnsupportedError) as ctx:
            fds.lseek(fd_sub, 0, os.SEEK_SET)
        self.assertIn("lseek", str(ctx.exception))
        fds.close(fd_root)
        fds.close(fd_sub)
        calls = vfs.oplog()["calls"]
        self.assertEqual(
            calls,
            [{"call": "fsyncdir", "path": ""}, {"call": "fsyncdir", "path": "d"}],
        )
        model.load_oplog(vfs.oplog())

    def test_ebadf_access_and_closed_descriptor_errors(self):
        """Ensure bad/closed fds and wrong-direction operations raise EBADF."""
        vfs = Vfs(files={"f": b"abc"})
        fds = FakeFds(vfs)
        ro = fds.open_path("f", os.O_RDONLY)
        wo = fds.open_path("f", os.O_WRONLY)

        with self.assertRaises(OSError) as ctx:
            fds.write(ro, b"x")
        self.assertEqual(ctx.exception.errno, errno.EBADF)
        with self.assertRaises(OSError) as ctx:
            fds.ftruncate(ro, 1)
        self.assertEqual(ctx.exception.errno, errno.EBADF)
        with self.assertRaises(OSError) as ctx:
            fds.read(wo, 1)
        self.assertEqual(ctx.exception.errno, errno.EBADF)

        # Negative seek result -> EINVAL.
        with self.assertRaises(OSError) as ctx:
            fds.lseek(ro, -1, os.SEEK_SET)
        self.assertEqual(ctx.exception.errno, errno.EINVAL)

        # ftruncate does not move the position.
        self.assertEqual(fds.lseek(wo, 2, os.SEEK_SET), 2)
        fds.ftruncate(wo, 1)
        self.assertEqual(fds.lseek(wo, 0, os.SEEK_CUR), 2)

        fds.close(ro)
        fds.close(wo)
        for closed_op in (
            lambda: fds.read(ro, 1),
            lambda: fds.write(wo, b"x"),
            lambda: fds.close(ro),
            lambda: fds.fsync(ro),
            lambda: fds.size_of(ro),
            lambda: fds.read(2**30 + 999, 1),
        ):
            with self.assertRaises(OSError) as ctx:
                closed_op()
            self.assertEqual(ctx.exception.errno, errno.EBADF)
        model.load_oplog(vfs.oplog())

    def test_o_trunc_records_only_on_existing_file(self):
        """Ensure O_TRUNC records truncate on an existing file but not on a newly created file."""
        vfs = Vfs(files={"old": b"data"})
        fds = FakeFds(vfs)
        fd_new = fds.open_path("new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        fds.close(fd_new)
        self.assertEqual(
            vfs.oplog()["calls"],
            [{"call": "create", "path": "new", "inode": 2}],
        )
        fd_old = fds.open_path("old", os.O_WRONLY | os.O_TRUNC)
        fds.close(fd_old)
        self.assertEqual(
            vfs.oplog()["calls"],
            [
                {"call": "create", "path": "new", "inode": 2},
                {"call": "truncate", "inode": 1, "size": 0},
            ],
        )
        model.load_oplog(vfs.oplog())

    def test_append_writes_at_current_end_and_unlinked_inode_write_stays_legal(self):
        """Ensure O_APPEND writes at current EOF after another fd extends the file."""
        vfs = Vfs(files={"log": b"AA"})
        fds = FakeFds(vfs)
        fd_app = fds.open_path("log", os.O_WRONLY | os.O_APPEND)
        fd_other = fds.open_path("log", os.O_RDWR)
        fds.lseek(fd_other, 2, os.SEEK_SET)
        fds.write(fd_other, b"BBB")
        fds.write(fd_app, b"CC")
        self.assertEqual(fds.write(fd_app, b""), 0)
        self.assertEqual(fds.size_of(fd_app), 7)
        fds.lseek(fd_other, 0, os.SEEK_SET)
        self.assertEqual(fds.read(fd_other, 10), b"AABBBCC")

        # Unlinking name keeps writes on open fd legal.
        vfs.unlink("log")
        self.assertEqual(fds.write(fd_app, b"D"), 1)
        fds.lseek(fd_other, 0, os.SEEK_SET)
        self.assertEqual(fds.read(fd_other, 10), b"AABBBCCD")
        fds.close(fd_app)
        fds.close(fd_other)
        model.load_oplog(vfs.oplog())

    def test_empty_append_write_leaves_position_unchanged_like_real_os(self):
        """Empty write on O_APPEND leaves fd position unchanged; 1-byte write advances like OS."""
        flags = (
            os.O_RDWR
            | os.O_CREAT
            | os.O_APPEND
            | getattr(os, "O_BINARY", 0)
        )
        with tempfile.TemporaryDirectory() as tmp:
            real_path = os.path.join(tmp, "f")
            real_fd = os.open(real_path, flags)
            vfs = Vfs(files={})
            fds = FakeFds(vfs)
            fake_fd = fds.open_path("f", flags)
            try:
                # Seed content through separate writers so both fds stay at position 0.
                with open(real_path, "wb") as fh:
                    fh.write(b"abcdef")
                other_fd = fds.open_path("f", os.O_WRONLY)
                fds.write(other_fd, b"abcdef")
                fds.close(other_fd)

                real_pos_before = os.lseek(real_fd, 2, os.SEEK_SET)
                fake_pos_before = fds.lseek(fake_fd, 2, os.SEEK_SET)
                self.assertEqual(fake_pos_before, real_pos_before)

                real_ret_empty = os.write(real_fd, b"")
                fake_ret_empty = fds.write(fake_fd, b"")
                real_pos_empty = os.lseek(real_fd, 0, os.SEEK_CUR)
                fake_pos_empty = fds.lseek(fake_fd, 0, os.SEEK_CUR)
                self.assertEqual(fake_ret_empty, real_ret_empty)
                self.assertEqual(fake_pos_empty, real_pos_empty)

                # Twin: a 1-byte append write moves both descriptors identically.
                real_ret_one = os.write(real_fd, b"Z")
                fake_ret_one = fds.write(fake_fd, b"Z")
                real_pos_one = os.lseek(real_fd, 0, os.SEEK_CUR)
                fake_pos_one = fds.lseek(fake_fd, 0, os.SEEK_CUR)
                self.assertEqual(fake_ret_one, real_ret_one)
                self.assertEqual(fake_pos_one, real_pos_one)
            finally:
                os.close(real_fd)
                fds.close(fake_fd)
        model.load_oplog(vfs.oplog())

    def test_truncate_method_matches_real_os(self):
        """FakeFds.truncate matches real os.ftruncate on shrink, grow, position, ro, and neg."""
        flags_rw = os.O_RDWR | getattr(os, "O_BINARY", 0)
        flags_ro = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        with tempfile.TemporaryDirectory() as tmp:
            real_path = os.path.join(tmp, "f")
            with open(real_path, "wb") as fh:
                fh.write(b"ABCDEF")
            vfs = Vfs(files={"f": b"ABCDEF"})
            fds = FakeFds(vfs)

            real_rw = os.open(real_path, flags_rw)
            fake_rw = fds.open_path("f", flags_rw)
            real_ro = os.open(real_path, flags_ro)
            fake_ro = fds.open_path("f", flags_ro)
            try:
                os.lseek(real_rw, 2, os.SEEK_SET)
                fds.lseek(fake_rw, 2, os.SEEK_SET)

                # Grow with zeros without moving position.
                self.assertEqual(fds.truncate(fake_rw, 10), os.ftruncate(real_rw, 10))
                self.assertEqual(
                    fds.lseek(fake_rw, 0, os.SEEK_CUR), os.lseek(real_rw, 0, os.SEEK_CUR)
                )
                with open(real_path, "rb") as fh:
                    real_bytes = fh.read()
                self.assertEqual(vfs.read(1, 0, vfs.size(1)), real_bytes)

                # Shrink without moving position.
                self.assertEqual(fds.truncate(fake_rw, 3), os.ftruncate(real_rw, 3))
                with open(real_path, "rb") as fh:
                    real_bytes = fh.read()
                self.assertEqual(vfs.read(1, 0, vfs.size(1)), real_bytes)
                self.assertEqual(
                    fds.lseek(fake_rw, 0, os.SEEK_CUR), os.lseek(real_rw, 0, os.SEEK_CUR)
                )

                # Read-only descriptor errno matches the real OS live.
                with self.assertRaises(OSError) as r_ro:
                    os.ftruncate(real_ro, 1)
                with self.assertRaises(OSError) as f_ro:
                    fds.truncate(fake_ro, 1)
                self.assertEqual(f_ro.exception.errno, r_ro.exception.errno)

                # Negative length errno matches the real OS live.
                with self.assertRaises(OSError) as r_neg:
                    os.ftruncate(real_rw, -1)
                with self.assertRaises(OSError) as f_neg:
                    fds.truncate(fake_rw, -1)
                self.assertEqual(f_neg.exception.errno, r_neg.exception.errno)
            finally:
                for rfd in (real_rw, real_ro):
                    os.close(rfd)
                for ffd in (fake_rw, fake_ro):
                    fds.close(ffd)
        model.load_oplog(vfs.oplog())

    def test_pread_and_pwrite_preserve_position(self):
        """FakeFds.pread and pwrite do not move cursor and match real POSIX where available."""
        vfs = Vfs(files={"f": b"0123456789"})
        fds = FakeFds(vfs)
        fd = fds.open_path("f", os.O_RDWR)
        try:
            self.assertEqual(fds.lseek(fd, 1, os.SEEK_SET), 1)
            self.assertEqual(fds.pread(fd, 3, 4), b"456")
            self.assertEqual(fds.lseek(fd, 0, os.SEEK_CUR), 1)
            self.assertEqual(fds.pwrite(fd, b"XY", 6), 2)
            self.assertEqual(fds.lseek(fd, 0, os.SEEK_CUR), 1)
            self.assertEqual(vfs.read(1, 0, vfs.size(1)), b"012345XY89")
            with self.assertRaises(OSError) as ctx:
                fds.pread(fd, 1, -1)
            self.assertEqual(ctx.exception.errno, errno.EINVAL)
            with self.assertRaises(OSError) as ctx2:
                fds.pwrite(fd, b"Z", -1)
            self.assertEqual(ctx2.exception.errno, errno.EINVAL)
        finally:
            fds.close(fd)

        if hasattr(os, "pread") and hasattr(os, "pwrite"):
            with tempfile.TemporaryDirectory() as tmp:
                real_path = os.path.join(tmp, "f")
                with open(real_path, "wb") as fh:
                    fh.write(b"0123456789")
                rfd = os.open(real_path, os.O_RDWR)
                vfs = Vfs(files={"f": b"0123456789"})
                fds = FakeFds(vfs)
                fd2 = fds.open_path("f", os.O_RDWR)
                try:
                    os.lseek(rfd, 2, os.SEEK_SET)
                    fds.lseek(fd2, 2, os.SEEK_SET)
                    self.assertEqual(fds.pread(fd2, 4, 3), os.pread(rfd, 4, 3))
                    self.assertEqual(fds.lseek(fd2, 0, os.SEEK_CUR), os.lseek(rfd, 0, os.SEEK_CUR))
                    self.assertEqual(fds.pwrite(fd2, b"AB", 1), os.pwrite(rfd, b"AB", 1))
                    self.assertEqual(fds.lseek(fd2, 0, os.SEEK_CUR), os.lseek(rfd, 0, os.SEEK_CUR))
                finally:
                    os.close(rfd)
                    fds.close(fd2)
        model.load_oplog(vfs.oplog())


    def test_truncate_on_readonly_directory_descriptor_matches_readonly_file(self):
        """A read-only directory descriptor fails ftruncate like any read-only descriptor."""
        vfs = Vfs(dirs=["d"], files={"d/f": b"abc"})
        fds = FakeFds(vfs)
        dir_fd = fds.open_path("d", os.O_RDONLY)
        file_fd = fds.open_path("d/f", os.O_RDONLY)
        try:
            with self.assertRaises(OSError) as dir_ctx:
                fds.truncate(dir_fd, 0)
            with self.assertRaises(OSError) as file_ctx:
                fds.truncate(file_fd, 0)
            self.assertEqual(dir_ctx.exception.errno, file_ctx.exception.errno)
            if os.name != "nt":
                real_fd = os.open(tempfile.gettempdir(), os.O_RDONLY)
                try:
                    with self.assertRaises(OSError) as real_ctx:
                        os.ftruncate(real_fd, 0)
                finally:
                    os.close(real_fd)
                self.assertEqual(dir_ctx.exception.errno, real_ctx.exception.errno)
        finally:
            fds.close(dir_fd)
            fds.close(file_fd)

    def test_pwrite_on_append_descriptor_is_refused_by_name(self):
        """pwrite semantics on O_APPEND differ by operating system, so it is refused."""
        from blackoutpy.errors import UnsupportedCallError

        vfs = Vfs(files={"f": b"abc"})
        fds = FakeFds(vfs)
        append_fd = fds.open_path("f", os.O_RDWR | os.O_APPEND)
        plain_fd = fds.open_path("f", os.O_RDWR)
        try:
            with self.assertRaises(UnsupportedCallError) as ctx:
                fds.pwrite(append_fd, b"Z", 1)
            self.assertIn("`os.pwrite` on a descriptor opened with O_APPEND", str(ctx.exception))
            self.assertEqual(fds.pwrite(plain_fd, b"Z", 1), 1)
        finally:
            fds.close(append_fd)
            fds.close(plain_fd)


if __name__ == "__main__":
    unittest.main()
