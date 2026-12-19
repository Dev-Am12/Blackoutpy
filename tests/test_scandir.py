"""Tests for modelled os.scandir, os.walk, Path.iterdir, glob, rglob, and recovery."""

import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from blackoutpy import check_saver, run_recorded
from blackoutpy.errors import UnsupportedCallError
from blackoutpy.session import VIRTUAL_ROOT, activate
from blackoutpy.vfs import Vfs


def _live_error(fn):
    try:
        fn()
        return None
    except OSError as exc:
        return (type(exc), exc.errno)


def _walk_triples(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        out.append((rel, sorted(dirnames), sorted(filenames)))
    return sorted(out)


def _populate_three_level(base):
    os.makedirs(os.path.join(base, "sub", "deep"), exist_ok=True)
    files = {
        "top.txt": b"top",
        "stale.tmp": b"tmp0",
        "keep.bak": b"bak0",
        os.path.join("sub", "mid.bak"): b"bak1",
        os.path.join("sub", "other.tmp"): b"tmp1",
        os.path.join("sub", "deep", "leaf.bak"): b"bak2",
        os.path.join("sub", "deep", "leaf.dat"): b"dat",
    }
    for rel, data in files.items():
        with open(os.path.join(base, rel), "wb") as fh:
            fh.write(data)


class ScandirTests(unittest.TestCase):
    """Acceptance A to C for os.scandir, os.walk, Path.iterdir, glob, and rglob."""

    def test_A_scandir_entries_context_manager_close_snapshot_and_errors(self):
        """scandir lists sorted DirEntry snapshots, supports close/with, and matches OS errors."""
        with tempfile.TemporaryDirectory() as tmp:
            real_file = os.path.join(tmp, "f")
            with open(real_file, "wb") as fh:
                fh.write(b"abc")
            real_missing_err = _live_error(lambda: os.scandir(os.path.join(tmp, "missing")))
            real_file_err = _live_error(lambda: os.scandir(real_file))
            # Outside-root scandir passes through to the real OS.
            vfs_out = Vfs()
            with activate(vfs_out, root=VIRTUAL_ROOT):
                with os.scandir(tmp) as it_real:
                    self.assertEqual([e.name for e in it_real], ["f"])

        vfs = Vfs(
            dirs=("data", "data/sub"),
            files={"data/a.txt": b"hello", "data/sub/nested.txt": b"x"},
        )
        with activate(vfs, root=VIRTUAL_ROOT):
            d = os.path.join(VIRTUAL_ROOT, "data")
            f = os.path.join(d, "a.txt")
            missing = os.path.join(d, "missing")

            with os.scandir(d) as it:
                entries = list(it)
                self.assertEqual([e.name for e in entries], ["a.txt", "sub"])
                self.assertEqual(list(it), [])
                it.close()
                it.close()  # idempotent
            self.assertEqual(list(it), [])

            e_file, e_dir = entries
            self.assertEqual(e_file.path, os.path.join(d, "a.txt"))
            self.assertEqual(os.fspath(e_file), e_file.path)
            self.assertTrue(e_file.is_file())
            self.assertTrue(e_file.is_file(follow_symlinks=False))
            self.assertFalse(e_file.is_dir())
            self.assertFalse(e_file.is_symlink())
            self.assertEqual(e_file.inode(), 1)
            st_f = e_file.stat()
            self.assertTrue(stat.S_ISREG(st_f.st_mode))
            self.assertEqual(st_f.st_size, 5)
            self.assertEqual(st_f.st_mtime, 0)
            self.assertEqual(st_f.st_mtime_ns, 0)

            self.assertEqual(e_dir.path, os.path.join(d, "sub"))
            self.assertTrue(e_dir.is_dir())
            self.assertFalse(e_dir.is_file())
            self.assertFalse(e_dir.is_symlink())
            self.assertEqual(e_dir.inode(), 0)
            self.assertTrue(stat.S_ISDIR(e_dir.stat().st_mode))

            # Snapshot taken at call time: later changes are not visible in an open iterator.
            snap_it = os.scandir(d)
            with open(os.path.join(d, "later.txt"), "wb") as fh:
                fh.write(b"new")
            self.assertEqual([e.name for e in snap_it], ["a.txt", "sub"])
            snap_it.close()

            # Missing path and file-as-dir errors match live OS errors.
            self.assertEqual(_live_error(lambda: os.scandir(missing)), real_missing_err)
            self.assertEqual(_live_error(lambda: os.scandir(f)), real_file_err)

            # Descriptor argument is refused by name.
            dfd = os.open(d, os.O_RDONLY)
            try:
                with self.assertRaises(UnsupportedCallError) as ctx:
                    os.scandir(dfd)
                self.assertIn("os.scandir", str(ctx.exception))
            finally:
                os.close(dfd)

    def test_B_os_walk_iterdir_glob_rglob_match_real_tree(self):
        """os.walk, Path.iterdir, glob, and rglob match a real tree with no version branching."""
        with tempfile.TemporaryDirectory() as tmp:
            _populate_three_level(tmp)
            real_walk = _walk_triples(tmp)
            real_iterdir = sorted(p.name for p in Path(tmp).iterdir())
            real_glob = sorted(p.relative_to(tmp).as_posix() for p in Path(tmp).glob("*.tmp"))
            real_rglob = sorted(p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*.bak"))

        def work(root):
            _populate_three_level(root)
            self.assertEqual(_walk_triples(root), real_walk)
            self.assertEqual(sorted(p.name for p in Path(root).iterdir()), real_iterdir)
            self.assertEqual(
                sorted(p.relative_to(root).as_posix() for p in Path(root).glob("*.tmp")),
                real_glob,
            )
            self.assertEqual(
                sorted(p.relative_to(root).as_posix() for p in Path(root).rglob("*.bak")),
                real_rglob,
            )

        run_recorded(work)

    def test_C_recovery_load_removes_tmp_files_via_scandir(self):
        """A load() that cleans leftover .tmp files using os.scandir runs to a verdict."""
        def save_s5(path, value):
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

        def recovery_load(path):
            dirpath = os.path.dirname(path)
            with os.scandir(dirpath) as it:
                for entry in it:
                    if entry.is_file() and entry.name.endswith(".tmp"):
                        os.unlink(entry.path)
            with open(path, "rb") as fh:
                return json.loads(fh.read().decode("utf-8"))

        rep = check_saver(save_s5, recovery_load, {"k": 1}, {"k": 2})
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "SAFE")
        self.assertEqual(rep.exit_code, 0)


    def test_D_glob_originals_restored_after_a_session(self):
        """glob and pathlib class attributes that hold os.scandir are restored after a run."""
        run_recorded(lambda root: Path(root, "a.tmp").write_text("x", encoding="utf-8"))
        with tempfile.TemporaryDirectory() as real_dir:
            Path(real_dir, "kept.tmp").write_text("x", encoding="utf-8")
            self.assertEqual([p.name for p in Path(real_dir).glob("*.tmp")], ["kept.tmp"])
            self.assertEqual([p.name for p in Path(real_dir).iterdir()], ["kept.tmp"])


if __name__ == "__main__":
    unittest.main()
