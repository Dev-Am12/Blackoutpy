"""Tests for modelled read-only observation calls, os.makedirs, and refused neighbours."""

import errno
import os
from pathlib import Path
import stat
import tempfile
import unittest

from blackoutpy.errors import UnsupportedCallError
from blackoutpy.patch import PATCHED_NAMES, REFUSED
from blackoutpy.saver import check_saver
from blackoutpy.session import VIRTUAL_ROOT, activate, run_recorded
from blackoutpy.vfs import Vfs


def _resolve_dotted(name):
    parts = name.split(".")
    obj = __import__(parts[0])
    for part in parts[1:]:
        obj = getattr(obj, part)
    return obj


def _live_outcome(fn):
    try:
        return ("ok", fn())
    except Exception as exc:
        return ("error", type(exc), getattr(exc, "errno", None))


def _bak_save(path, value):
    """Back up an existing file before writing and syncing the new content."""
    if os.path.exists(path):
        os.replace(path, path + ".bak")
    with open(path, "wb") as f:
        f.write(value.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def _makedirs_save(path, value):
    """Ensure parent directory exists before atomically replacing path."""
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    tmp = os.path.join(parent, "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(value.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dfd = os.open(parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _str_load(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8")


class ReadCallsTests(unittest.TestCase):
    """Acceptance A to D for modelled observation calls and refused neighbours."""

    def test_A_observations_match_volatile_state_and_record_nothing(self):
        """Observations reflect live Vfs changes and emit no operation-log entries."""

        def baseline(root):
            f_new = os.path.join(root, "data", "new")
            f_moved = os.path.join(root, "data", "moved")
            with open(f_new, "wb") as fh:
                fh.write(b"abc")
            os.replace(f_new, f_moved)

        def observed(root):
            d = os.path.join(root, "data")
            f = os.path.join(d, "f")
            missing = os.path.join(d, "missing")
            p_f = Path(f)
            p_d = Path(d)
            p_m = Path(missing)

            self.assertTrue(os.path.exists(f))
            self.assertTrue(os.path.lexists(f))
            self.assertTrue(os.path.isfile(f))
            self.assertFalse(os.path.isdir(f))
            self.assertFalse(os.path.islink(f))
            self.assertEqual(os.path.getsize(f), 5)

            self.assertTrue(os.path.exists(d))
            self.assertTrue(os.path.isdir(d))
            self.assertFalse(os.path.isfile(d))
            self.assertFalse(os.path.islink(d))
            self.assertEqual(os.path.getsize(d), 0)

            self.assertFalse(os.path.exists(missing))
            self.assertFalse(os.path.isfile(missing))
            self.assertFalse(os.path.isdir(missing))

            st_f = os.stat(f)
            self.assertTrue(stat.S_ISREG(st_f.st_mode))
            self.assertEqual(st_f.st_size, 5)
            self.assertEqual(st_f.st_ino, 1)
            self.assertEqual(st_f.st_nlink, 1)
            self.assertEqual(st_f.st_atime, 0)
            self.assertEqual(st_f.st_mtime, 0)
            self.assertEqual(st_f.st_ctime, 0)
            self.assertEqual(st_f.st_atime_ns, 0)
            self.assertEqual(st_f.st_mtime_ns, 0)
            self.assertEqual(st_f.st_ctime_ns, 0)
            self.assertEqual(os.lstat(f), st_f)

            st_d = os.stat(d)
            self.assertTrue(stat.S_ISDIR(st_d.st_mode))
            self.assertEqual(st_d.st_size, 0)
            self.assertEqual(st_d.st_ino, 0)

            self.assertEqual(os.listdir(d), ["f"])
            self.assertEqual(os.listdir(root), ["data"])

            self.assertTrue(os.access(f, os.F_OK))
            self.assertTrue(os.access(f, os.R_OK | os.W_OK))
            self.assertFalse(os.access(f, os.X_OK))
            self.assertTrue(os.access(d, os.F_OK | os.R_OK | os.W_OK | os.X_OK))
            self.assertFalse(os.access(missing, os.F_OK))

            self.assertTrue(p_f.exists())
            self.assertTrue(p_f.is_file())
            self.assertFalse(p_f.is_dir())
            self.assertTrue(p_d.exists())
            self.assertTrue(p_d.is_dir())
            self.assertFalse(p_m.exists())
            self.assertEqual(p_f.stat().st_size, 5)

            with self.assertRaises(FileNotFoundError) as ctx:
                os.stat(missing)
            self.assertEqual(ctx.exception.errno, errno.ENOENT)
            self.assertEqual(ctx.exception.filename, missing)

            with self.assertRaises(FileNotFoundError) as ctx2:
                os.path.getsize(missing)
            self.assertEqual(ctx2.exception.errno, errno.ENOENT)
            self.assertEqual(ctx2.exception.filename, missing)

            with self.assertRaises(NotADirectoryError) as ctx3:
                os.listdir(f)
            self.assertEqual(ctx3.exception.filename, f)

            # Mutate state and confirm observations track the live volatile view.
            f_new = os.path.join(d, "new")
            f_moved = os.path.join(d, "moved")
            self.assertFalse(os.path.exists(f_new))
            with open(f_new, "wb") as fh:
                fh.write(b"abc")
                fh.flush()
                fst = os.fstat(fh.fileno())
                self.assertTrue(stat.S_ISREG(fst.st_mode))
                self.assertEqual(fst.st_size, 3)
            self.assertTrue(os.path.exists(f_new))
            self.assertEqual(os.listdir(d), ["f", "new"])

            dfd = os.open(d, os.O_RDONLY)
            try:
                dst = os.fstat(dfd)
                self.assertTrue(stat.S_ISDIR(dst.st_mode))
                self.assertEqual(dst.st_size, 0)
            finally:
                os.close(dfd)

            os.replace(f_new, f_moved)
            self.assertFalse(os.path.exists(f_new))
            self.assertTrue(os.path.exists(f_moved))
            self.assertEqual(os.listdir(d), ["f", "moved"])

        run_base = run_recorded(baseline, dirs=("data",), files={"data/f": b"12345"})
        run_obs = run_recorded(observed, dirs=("data",), files={"data/f": b"12345"})
        self.assertEqual(run_obs.oplog, run_base.oplog)

    def test_A_fstat_real_fd_and_option_refusals(self):
        """Real fds still use real os.fstat; unsupported read-call kwargs raise loudly."""
        with tempfile.TemporaryDirectory() as tmp:
            real_file = Path(tmp) / "real"
            real_file.write_bytes(b"hello!")
            real_fd = os.open(real_file, os.O_RDONLY)
            try:
                vfs = Vfs(dirs=("data",), files={"data/f": b"12"})
                with activate(vfs, root=VIRTUAL_ROOT):
                    self.assertEqual(os.fstat(real_fd).st_size, 6)
                    p = os.path.join(VIRTUAL_ROOT, "data", "f")
                    d = os.path.join(VIRTUAL_ROOT, "data")
                    with self.assertRaises(UnsupportedCallError):
                        os.listdir(os.open(d, os.O_RDONLY))
                    with self.assertRaises(UnsupportedCallError):
                        os.access(p, os.F_OK, effective_ids=True)
                    with self.assertRaises(UnsupportedCallError):
                        os.access(p, os.F_OK, dir_fd=3)
                    with self.assertRaises(UnsupportedCallError):
                        os.access(p, os.F_OK, follow_symlinks=False)
                    with self.assertRaises(UnsupportedCallError):
                        os.stat(p, dir_fd=3)
            finally:
                os.close(real_fd)

    def test_B_refused_names_and_real_twins(self):
        """Every newly refused call names itself inside a session and works outside."""
        refused_expected = (
            "os.scandir",
            "os.path.getmtime",
            "os.path.getatime",
            "os.path.getctime",
            "os.utime",
            "os.chmod",
            "os.readlink",
        )
        if hasattr(os, "chown"):
            refused_expected += ("os.chown",)

        with tempfile.TemporaryDirectory() as tmp:
            real_file = Path(tmp) / "real.txt"
            real_file.write_bytes(b"ok")
            # Twins work normally outside a session.
            with os.scandir(tmp) as it:
                self.assertEqual([e.name for e in it], ["real.txt"])
            self.assertIsInstance(os.path.getmtime(real_file), float)
            self.assertIsInstance(os.path.getatime(real_file), float)
            self.assertIsInstance(os.path.getctime(real_file), float)

            vfs = Vfs(dirs=("data",), files={"data/f": b"ok"})
            with activate(vfs, root=VIRTUAL_ROOT):
                d = os.path.join(VIRTUAL_ROOT, "data")
                f = os.path.join(d, "f")
                for name in refused_expected:
                    with self.subTest(refused=name):
                        self.assertIn(name, REFUSED)
                        self.assertIn(name, PATCHED_NAMES)
                        fn = _resolve_dotted(name)
                        with self.assertRaises(UnsupportedCallError) as ctx:
                            if name == "os.chown":
                                fn(f, 0, 0)
                            elif name == "os.chmod":
                                fn(f, 0o644)
                            elif name == "os.scandir":
                                fn(d)
                            else:
                                fn(f)
                        self.assertIn(name, str(ctx.exception))
                # Allowed twin: os.listdir works inside the session.
                self.assertEqual(os.listdir(d), ["f"])

                # os.walk refuses via os.scandir.
                with self.assertRaises(UnsupportedCallError) as wctx:
                    list(os.walk(d))
                self.assertIn("os.scandir", str(wctx.exception))
                # Path.iterdir() calls os.listdir on Python 3.12 (works) and os.scandir on
                # Python 3.13+ (refused naming os.scandir); accept either real behaviour.
                try:
                    items = [p.name for p in Path(d).iterdir()]
                except UnsupportedCallError as ictx:
                    self.assertIn("os.scandir", str(ictx))
                else:
                    self.assertEqual(items, ["f"])

    def test_C_makedirs_matches_live_stdlib_and_records_parents_first(self):
        """os.makedirs matches live stdlib errors and records mkdir parents first."""
        with tempfile.TemporaryDirectory() as tmp:
            existing_dir = os.path.join(tmp, "d")
            existing_file = os.path.join(tmp, "d", "f")
            os.mkdir(existing_dir)
            with open(existing_file, "wb") as fh:
                fh.write(b"x")

            ref_dir_false = _live_outcome(lambda: os.makedirs(existing_dir, exist_ok=False))
            ref_dir_true = _live_outcome(lambda: os.makedirs(existing_dir, exist_ok=True))
            ref_file_true = _live_outcome(lambda: os.makedirs(existing_file, exist_ok=True))
            ref_mid_file = _live_outcome(
                lambda: os.makedirs(os.path.join(existing_file, "sub"), exist_ok=True)
            )

        def work(root):
            d = os.path.join(root, "d")
            f = os.path.join(d, "f")
            self.assertEqual(_live_outcome(lambda: os.makedirs(d, exist_ok=False)), ref_dir_false)
            self.assertEqual(_live_outcome(lambda: os.makedirs(d, exist_ok=True)), ref_dir_true)
            self.assertEqual(_live_outcome(lambda: os.makedirs(f, exist_ok=True)), ref_file_true)
            mid = _live_outcome(lambda: os.makedirs(os.path.join(f, "sub"), exist_ok=True))
            self.assertEqual(mid[0], "error")
            self.assertIs(mid[1], ref_mid_file[1]) if os.name != "nt" else self.assertTrue(
                issubclass(mid[1], OSError)
            )
            os.makedirs(os.path.join(root, "a", "b", "c"), exist_ok=True)
            Path(os.path.join(root, "p", "q")).mkdir(parents=True, exist_ok=True)

        run = run_recorded(work, dirs=("d",), files={"d/f": b"x"})
        self.assertEqual(
            run.oplog["calls"],
            [
                {"call": "mkdir", "path": "a"},
                {"call": "mkdir", "path": "a/b"},
                {"call": "mkdir", "path": "a/b/c"},
                {"call": "mkdir", "path": "p"},
                {"call": "mkdir", "path": "p/q"},
            ],
        )

    def test_D_bak_and_makedirs_savers_end_to_end(self):
        """End-to-end: .bak saver takes rename branch; makedirs saver reaches a verdict."""

        def bak_work(root):
            _bak_save(os.path.join(root, "data", "state.json"), "new")

        run = run_recorded(bak_work, dirs=("data",), files={"data/state.json": b"old"})
        self.assertTrue(
            any(
                c["call"] == "rename"
                and c["src"] == "data/state.json"
                and c["dst"] == "data/state.json.bak"
                for c in run.oplog["calls"]
            ),
            msg=run.oplog["calls"],
        )

        report = check_saver(_makedirs_save, _str_load, "old", "new")
        self.assertEqual(report.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(report.verdicts["DURABILITY"].text, "SAFE")
        self.assertEqual(report.exit_code, 0)


if __name__ == "__main__":
    unittest.main()
