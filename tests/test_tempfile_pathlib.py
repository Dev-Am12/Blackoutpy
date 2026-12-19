"""Acceptance tests A to F for tempfile and pathlib over the virtual disk."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from blackoutpy import check_saver, run_recorded
from blackoutpy.errors import UnsupportedCallError


REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _fsync_dir(dirpath):
    fd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _mkstemp_save(path, value, *, sync_file=True, sync_dir=True):
    dirpath = os.path.dirname(path)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=dirpath)
    with os.fdopen(fd, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        if sync_file:
            fh.flush()
            os.fsync(fh.fileno())
    os.replace(tmp_path, path)
    if sync_dir:
        _fsync_dir(dirpath)


def _ntf_save(path, value, *, sync_file=True, sync_dir=True):
    dirpath = os.path.dirname(path)
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=dirpath, prefix=".ntf-", suffix=".json", delete=False
    ) as fh:
        tmp_path = fh.name
        fh.write(json.dumps(value).encode("utf-8"))
        if sync_file:
            fh.flush()
            os.fsync(fh.fileno())
    os.replace(tmp_path, path)
    if sync_dir:
        _fsync_dir(dirpath)


def _pathlib_save(path, value, *, sync_file=True, sync_dir=True):
    p = Path(path)
    tmp = p.with_suffix(".tmp")
    if sync_file:
        with tmp.open("wb") as fh:
            fh.write(json.dumps(value).encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
    else:
        tmp.write_bytes(json.dumps(value).encode("utf-8"))
    tmp.replace(p)
    if sync_dir:
        _fsync_dir(str(p.parent))


class TempfilePathlibTests(unittest.TestCase):
    """Verify deterministic tempfile, lazy <root>/tmp, refusals, restoration, and pathlib."""

    def test_A_mkstemp_saver_variants_match_expected_verdicts(self):
        """mkstemp S5 -> SAFE/SAFE; S4 -> SAFE/UNSAFE; S3 -> DEPENDS ON FILESYSTEM/UNSAFE."""
        old_val, new_val = {"k": 1}, {"k": 2}
        cases = (
            (True, True, "SAFE", "SAFE"),
            (True, False, "SAFE", "UNSAFE"),
            (False, False, "DEPENDS ON FILESYSTEM", "UNSAFE"),
        )
        for sf, sd, exp_a, exp_d in cases:
            with self.subTest(sync_file=sf, sync_dir=sd):
                def saver(path, value, _sf=sf, _sd=sd):
                    _mkstemp_save(path, value, sync_file=_sf, sync_dir=_sd)

                rep = check_saver(saver, _load_json, old_val, new_val)
                self.assertEqual(rep.verdicts["ATOMICITY"].text, exp_a)
                self.assertEqual(rep.verdicts["DURABILITY"].text, exp_d)

    def test_B_named_temp_file_and_pathlib_variants_match_gallery_verdicts(self):
        """NamedTemporaryFile(delete=False) and Path.write_bytes/replace match S3, S4, S5."""
        old_val, new_val = {"k": 1}, {"k": 2}
        cases = (
            (True, True, "SAFE", "SAFE"),
            (True, False, "SAFE", "UNSAFE"),
            (False, False, "DEPENDS ON FILESYSTEM", "UNSAFE"),
        )
        for label, fn in (("ntf", _ntf_save), ("pathlib", _pathlib_save)):
            for sf, sd, exp_a, exp_d in cases:
                with self.subTest(kind=label, sync_file=sf, sync_dir=sd):
                    def saver(path, value, _fn=fn, _sf=sf, _sd=sd):
                        _fn(path, value, sync_file=_sf, sync_dir=_sd)

                    rep = check_saver(saver, _load_json, old_val, new_val)
                    self.assertEqual(rep.verdicts["ATOMICITY"].text, exp_a)
                    self.assertEqual(rep.verdicts["DURABILITY"].text, exp_d)

    def test_C_deterministic_names_across_runs_and_subprocess(self):
        """Repeated mkstemp runs and a fresh subprocess produce identical oplogs."""
        def work(root):
            fd, tmp = tempfile.mkstemp(prefix="p-", suffix=".tmp")
            with os.fdopen(fd, "wb") as fh:
                fh.write(b"data")
            self.assertEqual(os.path.dirname(tmp), os.path.join(root, "tmp"))
            self.assertEqual(tempfile.gettempdir(), os.path.join(root, "tmp"))

        r1 = run_recorded(work)
        r2 = run_recorded(work)
        self.assertEqual(r1.oplog, r2.oplog)
        self.assertEqual(r1.oplog["setup"]["dirs"], ["tmp"])

        script = (
            "import json, os, tempfile\n"
            "from blackoutpy import run_recorded\n"
            "def work(root):\n"
            "    fd, tmp = tempfile.mkstemp(prefix='p-', suffix='.tmp')\n"
            "    with os.fdopen(fd, 'wb') as fh:\n"
            "        fh.write(b'data')\n"
            "print(json.dumps(run_recorded(work).oplog, sort_keys=True))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), json.dumps(r1.oplog, sort_keys=True))

    def test_C_named_temp_file_delete_true_records_unlink_on_close(self):
        """NamedTemporaryFile(delete=True) records unlink when closed; delete=False does not."""
        def with_delete_true(root):
            with tempfile.NamedTemporaryFile(mode="wb", delete=True) as fh:
                fh.write(b"ephemeral")

        def with_delete_false(root):
            with tempfile.NamedTemporaryFile(mode="wb", delete=False) as fh:
                fh.write(b"keep")

        r_del = run_recorded(with_delete_true)
        r_keep = run_recorded(with_delete_false)
        self.assertTrue(any(c["call"] == "unlink" for c in r_del.oplog["calls"]))
        self.assertFalse(any(c["call"] == "unlink" for c in r_keep.oplog["calls"]))

    def test_D_tempfile_state_restored_after_success_and_error(self):
        """tempfile.tempdir and _name_sequence restore identically, even after failure."""
        prev_dir = tempfile.tempdir
        prev_seq = tempfile._name_sequence

        def ok_work(root):
            fd, _ = tempfile.mkstemp()
            os.close(fd)

        def fail_work(root):
            tempfile.mkdtemp()
            raise RuntimeError("boom")

        run_recorded(ok_work)
        self.assertEqual(tempfile.tempdir, prev_dir)
        self.assertIs(tempfile._name_sequence, prev_seq)

        with self.assertRaises(Exception):
            run_recorded(fail_work)
        self.assertEqual(tempfile.tempdir, prev_dir)
        self.assertIs(tempfile._name_sequence, prev_seq)

        # Real mkstemp afterwards creates a real file in the real temp directory.
        fd, real_path = tempfile.mkstemp()
        try:
            self.assertTrue(os.path.exists(real_path))
        finally:
            os.close(fd)
            os.unlink(real_path)

    def test_E_refusals_and_mkdtemp_twin(self):
        """TemporaryFile and TemporaryDirectory cleanup are refused by name; mkdtemp works."""
        def use_temp_file(_root):
            tempfile.TemporaryFile()

        with self.assertRaises(UnsupportedCallError) as ctx_tf:
            run_recorded(use_temp_file)
        self.assertIn("TemporaryFile", str(ctx_tf.exception))
        self.assertIn("NamedTemporaryFile(delete=False)", str(ctx_tf.exception))

        def use_temp_dir(_root):
            with tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, "x"), "wb") as fh:
                    fh.write(b"1")

        with self.assertRaises(UnsupportedCallError) as ctx_td:
            run_recorded(use_temp_dir)
        self.assertIn("os.rmdir", str(ctx_td.exception))

        # Allowed twin: mkdtemp + explicit os.rmdir works.
        def use_mkdtemp(root):
            d = tempfile.mkdtemp(prefix="dir-", dir=os.path.join(root, "data"))
            p = os.path.join(d, "x")
            with open(p, "wb") as fh:
                fh.write(b"1")
            os.unlink(p)
            os.rmdir(d)

        run_mk = run_recorded(use_mkdtemp, dirs=("data",))
        self.assertEqual(run_mk.oplog["setup"]["dirs"], ["data"])
        self.assertTrue(any(c["call"] == "mkdir" for c in run_mk.oplog["calls"]))
        self.assertTrue(any(c["call"] == "rmdir" for c in run_mk.oplog["calls"]))

    def test_F_pathlib_composition_touch_and_resolve(self):
        """Verify pathlib helpers, Path.resolve(strict=False), and Path.touch behaviour."""
        def pathlib_work(root):
            d = Path(root) / "data"
            sub = d / "nested"
            sub.mkdir(parents=True, exist_ok=True)
            f = sub / "note.txt"
            f.write_text("hello", encoding="utf-8")
            self.assertEqual(f.read_text(encoding="utf-8"), "hello")
            self.assertEqual(f.read_bytes(), b"hello")
            self.assertTrue(f.exists())
            self.assertTrue(f.is_file())
            self.assertFalse(f.is_dir())
            f2 = f.with_suffix(".bak")
            f.rename(f2)
            self.assertFalse(f.exists())
            self.assertTrue(f2.exists())
            f2.unlink(missing_ok=False)
            f2.unlink(missing_ok=True)
            # resolve(strict=False) normalizes pure virtual paths without touching real disk.
            resolved = (d / "nested" / ".." / "nested" / "x.txt").resolve(strict=False)
            self.assertEqual(resolved, d / "nested" / "x.txt")
            # touch(exist_ok=False) creates a new empty file without calling os.utime.
            created = sub / "touched"
            created.touch(exist_ok=False)
            self.assertTrue(created.exists())

        run_p = run_recorded(pathlib_work, dirs=("data",))
        self.assertTrue(any(c["call"] == "mkdir" for c in run_p.oplog["calls"]))
        self.assertTrue(any(c["call"] == "rename" for c in run_p.oplog["calls"]))
        self.assertTrue(any(c["call"] == "unlink" for c in run_p.oplog["calls"]))

        # Path.iterdir uses os.listdir (modelled) before Python 3.13 and os.scandir (refused by
        # name) from 3.13; either way it is loud and correct, never a silent wrong answer.
        def iterdir_work(root):
            sub = Path(root) / "data" / "nested"
            (sub / "note.txt").write_text("hello", encoding="utf-8")
            self.assertEqual([p.name for p in sub.iterdir()], ["note.txt"])

        try:
            run_recorded(iterdir_work, dirs=("data", "data/nested"))
        except UnsupportedCallError as exc:
            self.assertIn("os.scandir", str(exc))

        # touch(exist_ok=True) calls os.utime first and is refused loudly by name.
        def touch_exist_ok(root):
            (Path(root) / "data" / "t").touch(exist_ok=True)

        with self.assertRaises(UnsupportedCallError) as ctx_t:
            run_recorded(touch_exist_ok, dirs=("data",))
        self.assertIn("os.utime", str(ctx_t.exception))


    def test_G_named_temporary_file_supports_iteration(self):
        """A delete=True NamedTemporaryFile can be iterated line by line like the real one."""
        def work(root):
            os.mkdir(os.path.join(root, "d"))
            with tempfile.NamedTemporaryFile(mode="w+b", dir=os.path.join(root, "d")) as fh:
                fh.write(b"a\nb\n")
                fh.flush()
                fh.seek(0)
                self.assertEqual([line for line in fh], [b"a\n", b"b\n"])

        run_recorded(work)


if __name__ == "__main__":
    unittest.main()
