"""Tests for barrier-necessity analysis (blackoutpy.barriers), sites, and --barriers."""

import contextlib
import copy
import io
import json
import ntpath
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from blackoutpy import check_saver, cli, explore, run_recorded
from blackoutpy.barriers import barrier_report
from blackoutpy.errors import UsageError
from blackoutpy.explore import build_full_observes, explore_properties
from blackoutpy.model import load_oplog
from blackoutpy.session import VIRTUAL_ROOT, RecordedRun, ack
from examples import gallery, redundant_fsync


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _save_double_fsync(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _save_loop_three_files(path, value):
    dirpath = os.path.dirname(path)
    payload = json.dumps(value).encode("utf-8")
    for idx in range(3):
        fp = os.path.join(dirpath, f"part_{idx}.json")
        with open(fp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
    with open(path, "wb") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _load_all_parts(path):
    dirpath = os.path.dirname(path)
    vals = []
    for idx in range(3):
        with open(os.path.join(dirpath, f"part_{idx}.json"), "rb") as fh:
            vals.append(json.loads(fh.read().decode("utf-8")))
    with open(path, "rb") as fh:
        main = json.loads(fh.read().decode("utf-8"))
    if any(v != main for v in vals):
        raise ValueError("parts disagree")
    return main


def _save_many_barriers(path, value):
    dirpath = os.path.dirname(path)
    scratch = os.path.join(dirpath, "scratch.tmp")
    with open(scratch, "wb") as sf:
        sf.write(b"x")
        sf.flush()
        for _ in range(42):
            os.fsync(sf.fileno())
    gallery.s5_save(path, value)


class BarrierReportTests(unittest.TestCase):
    """Acceptance tests A to F for barrier necessity reporting."""

    def test_A_s5_s4_double_fsync_loop_and_scratch(self):
        """S5 marks both load-bearing; S4 file load-bearing; double-fsync needed together; loop groups."""
        rep_s5 = check_saver(gallery.s5_save, gallery.load, {"k": 1}, {"k": 2}, barriers=True)
        self.assertEqual(len(rep_s5.barriers), 2)
        for entry in rep_s5.barriers:
            self.assertEqual(entry["state"], "LOAD-BEARING")
            self.assertEqual(entry["load_bearing"], 1)
            self.assertEqual(entry["calls"], 1)
        self.assertIn("barriers:   each fsync, fdatasync and directory fsync call is removed in turn", rep_s5.text)
        self.assertIn("  LOAD-BEARING      fsync ", rep_s5.text)
        self.assertIn("  LOAD-BEARING      fsyncdir ", rep_s5.text)

        rep_s4 = check_saver(gallery.s4_save, gallery.load, {"k": 1}, {"k": 2}, barriers=True)
        self.assertEqual(len(rep_s4.barriers), 1)
        self.assertEqual(rep_s4.barriers[0]["kind"], "fsync")
        self.assertEqual(rep_s4.barriers[0]["state"], "LOAD-BEARING")

        rep_dup = check_saver(_save_double_fsync, _load_json, {"k": 1}, {"k": 2}, barriers=True)
        file_entries = [e for e in rep_dup.barriers if e["kind"] == "fsync"]
        self.assertEqual(len(file_entries), 2)
        self.assertTrue(all(e["state"] == "REDUNDANT ALONE" for e in file_entries))
        self.assertIn("  NEEDED TOGETHER  fsync ", rep_dup.text)

        rep_loop = check_saver(_save_loop_three_files, _load_all_parts, {"k": 1}, {"k": 2}, barriers=True)
        self.assertIn("(3 of 3 calls load-bearing)", rep_loop.text)

        rep_scr = check_saver(
            redundant_fsync.save, redundant_fsync.load, {"k": 1}, {"k": 2}, barriers=True
        )
        self.assertEqual(rep_scr.barriers[0]["state"], "REDUNDANT ALONE")
        self.assertNotIn("NEEDED TOGETHER", rep_scr.text)

        # Already both UNSAFE skips ranking cleanly.
        rep_s1 = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2}, barriers=True)
        self.assertIn("barriers:   not ranked because ATOMICITY and DURABILITY are already UNSAFE", rep_s1.text)

        # Zero barriers with passing baseline prints the exact empty-barriers line.
        def _save_no_sync_safe(path, value):
            with open(path, "wb") as fh:
                fh.write(json.dumps(value).encode("utf-8"))

        rep_none = check_saver(
            _save_no_sync_safe, _load_json, {"k": 1}, {"k": 2}, barriers=True
        )
        # Note: _save_no_sync_safe is UNSAFE; build a RecordedRun directly with no sync calls.
        no_sync_run = run_recorded(
            lambda root: open(os.path.join(root, "f"), "wb").write(b"1"),
        )
        b_info = barrier_report(
            no_sync_run,
            {"CHECK": lambda _r, _a: True},
            model="strict",
            torn=False,
        )
        self.assertEqual(
            b_info["lines"],
            [
                "barriers:   each fsync, fdatasync and directory fsync call is removed in turn",
                "  no fsync, fdatasync or directory fsync call was recorded",
            ],
        )
        del rep_none

    def test_B_crosscheck_manual_removal_matches_report(self):
        """Manual removal of each barrier in S5, S4, and double-fsync matches barrier_report."""
        for save_fn, load_fn in (
            (gallery.s5_save, gallery.load),
            (gallery.s4_save, gallery.load),
            (_save_double_fsync, _load_json),
        ):
            with self.subTest(saver=save_fn.__name__):
                rep = check_saver(save_fn, load_fn, {"k": 1}, {"k": 2}, barriers=True)
                run = run_recorded(
                    lambda root, _fn=save_fn: (
                        _fn(os.path.join(root, "data", "state.json"), {"k": 2}),
                        ack("new"),
                    ),
                    dirs=("data",),
                    files={"data/state.json": b'{"k": 1}'},
                )
                props = {
                    "ATOMICITY": lambda r, _a, _l=load_fn: _l(os.path.join(r, "data", "state.json")) in ({"k": 1}, {"k": 2}),
                    "DURABILITY": lambda r, a, _l=load_fn: ("new" not in a) or _l(os.path.join(r, "data", "state.json")) == {"k": 2},
                }
                base = explore_properties(run, props, model="both", torn=False)
                rank = {"SAFE": 0, "NO FAILURE FOUND": 1, "DEPENDS ON FILESYSTEM": 2, "UNSAFE": 3}
                barrier_idxs = [
                    i for i, c in enumerate(run.oplog["calls"])
                    if c["call"] in ("fsync", "fdatasync", "fsyncdir") and not c.get("fail", False)
                ]
                expected_lb = 0
                for idx in barrier_idxs:
                    calls = [c for i, c in enumerate(run.oplog["calls"]) if i != idx]
                    mod_log = {"setup": copy.deepcopy(run.oplog["setup"]), "calls": calls}
                    mod_run = RecordedRun(oplog=mod_log, root=run.root, vfs=run.vfs, calls=calls)
                    cand = explore_properties(mod_run, props, model="both", torn=False)
                    if any(rank[cand.verdicts[p].status] > rank[base.verdicts[p].status] for p in props):
                        expected_lb += 1
                actual_lb = sum(e["load_bearing"] for e in rep.barriers)
                self.assertEqual(actual_lb, expected_lb)

    def test_D_known_bad_control_and_cli_refusal_with_twin(self):
        """A mutant barrier_report that drops nothing fails; --barriers with --fsync-fail exits 2."""
        from blackoutpy import barriers as barriers_mod

        orig_drop = barriers_mod._drop_calls
        with mock.patch.object(barriers_mod, "_drop_calls", lambda oplog, _drops: copy.deepcopy(oplog)):
            rep_mut = check_saver(gallery.s5_save, gallery.load, {"k": 1}, {"k": 2}, barriers=True)
            self.assertTrue(all(e["state"] == "REDUNDANT ALONE" for e in rep_mut.barriers))
        self.assertIs(barriers_mod._drop_calls, orig_drop)

        gal = str(Path("examples") / "gallery.py")
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc = cli.main([
                "check", f"{gal}:s5_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--barriers", "--fsync-fail", "1",
            ])
        self.assertEqual(rc, 2)
        self.assertIn("--barriers cannot be combined with --fsync-fail", err_buf.getvalue())

        # Allowed twin: --barriers alone succeeds.
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc_ok = cli.main([
                "check", f"{gal}:s5_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--barriers",
            ])
        self.assertEqual(rc_ok, 0)
        self.assertIn("LOAD-BEARING", out_buf.getvalue())

    def test_E_more_than_40_barriers_caps_and_notes(self):
        """Over 40 barriers prints truncation note and tests only the first 40."""
        rep = check_saver(_save_many_barriers, _load_json, {"k": 1}, {"k": 2}, barriers=True)
        self.assertIn("first 40 of", rep.text)
        total_tested = sum(e["calls"] for e in rep.barriers)
        self.assertEqual(total_tested, 40)

    def test_F_sites_helper_and_ntpath_mixed_separators(self):
        """Helper in another file reports helper frame; stdlib classifier handles mixed ntpath separators."""
        from blackoutpy import vfs as vfs_mod

        with tempfile.TemporaryDirectory() as tmp:
            helper_p = Path(tmp) / "sync_helper.py"
            helper_p.write_text(
                "import os\n"
                "def do_sync(fd):\n"
                "    os.fsync(fd)\n",
                encoding="utf-8",
                newline="\n",
            )
            import importlib.util

            spec = importlib.util.spec_from_file_location("_test_sync_helper", helper_p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            def _work(root):
                p = os.path.join(root, "f")
                with open(p, "wb") as fh:
                    fh.write(b"hi")
                    fh.flush()
                    mod.do_sync(fh.fileno())

            run = run_recorded(_work)
            fsync_idx = next(i for i, c in enumerate(run.oplog["calls"]) if c["call"] == "fsync")
            site = run.sites[fsync_idx]
            self.assertIsNotNone(site)
            self.assertEqual(site[0], "sync_helper.py")
            self.assertEqual(site[2], "do_sync")

        # Rule 12: mixed separators with ntpath.
        self.assertTrue(
            vfs_mod._is_skipped_frame(
                r"C:\Python312/Lib\os.py",
                path_mod=ntpath,
                pkg_dir=r"C:\repo\blackoutpy",
                stdlib_dirs=(r"C:\Python312\Lib", r"C:\Python312"),
            )
        )
        self.assertFalse(
            vfs_mod._is_skipped_frame(
                r"C:\repo/app\saver.py",
                path_mod=ntpath,
                pkg_dir=r"C:\repo\blackoutpy",
                stdlib_dirs=(r"C:\Python312\Lib", r"C:\Python312"),
            )
        )


if __name__ == "__main__":
    unittest.main()
