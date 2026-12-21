"""Tests for materializing failing worlds to a real directory (step 4.3)."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from blackoutpy import check_saver, cli
from blackoutpy.errors import UsageError
from blackoutpy.explore import build_full_observes
from blackoutpy.model import ABSENT, load_oplog
from blackoutpy.worlds import observe
from examples import gallery


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _save_s1_with_unobserved_and_space(path, value):
    dirpath = os.path.dirname(path)
    extra = os.path.join(dirpath, "note file.txt")
    with open(extra, "wb") as ef:
        ef.write(b"unobserved bytes")
        ef.flush()
        os.fsync(ef.fileno())
    empty_sub = os.path.join(dirpath, "empty sub")
    os.makedirs(empty_sub, exist_ok=True)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def _extract_block(report_text, prop_name):
    lines = report_text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"{prop_name} failure:"))
    end = start
    while end < len(lines):
        if lines[end].startswith("replay token: "):
            return "\n".join(lines[start : end + 1]) + "\n"
        end += 1
    raise AssertionError(f"missing replay token for {prop_name}")


class MaterializeTests(unittest.TestCase):
    """Acceptance tests A to E for --materialize and check_saver(materialize=...)."""

    def test_A_B_s1_and_s3_materialize_exact_tree_and_reproduce_load_error(self):
        """S1 materializes 0-byte file + exact TIMELINE.txt and load() raises the same error; S3 has old bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            s1_dir = Path(tmp) / "s1_out"
            rep_s1 = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2}, materialize=str(s1_dir))
            self.assertEqual(rep_s1.exit_code, 1)

            state_file = s1_dir / "atomicity" / "data" / "state.json"
            self.assertTrue(state_file.is_file())
            self.assertEqual(state_file.read_bytes(), b"")

            timeline = (s1_dir / "atomicity" / "TIMELINE.txt").read_bytes()
            self.assertNotIn(b"\r", timeline)
            self.assertEqual(timeline.decode("utf-8"), _extract_block(rep_s1.text, "ATOMICITY"))

            # Cross-check against worlds.observe on the exact failing world.
            log = load_oplog(rep_s1.oplog)
            full_obs = [item for item in build_full_observes(log) if isinstance(item, str)]
            fv = rep_s1.verdicts["ATOMICITY"].failing_verdict
            expected_image = observe(log, fv.failing_world, full_obs)
            for rel, val in zip(full_obs, expected_image):
                real_p = s1_dir / "atomicity" / os.path.join(*rel.split("/"))
                if val is ABSENT:
                    self.assertFalse(real_p.exists())
                else:
                    self.assertEqual(real_p.read_bytes(), val)

            # Acceptance B: run real load() on the materialized file.
            with self.assertRaises(Exception) as ctx:
                gallery.load(str(state_file))
            expected_msg = f"{type(ctx.exception).__name__}: {ctx.exception}"
            self.assertIn(expected_msg, rep_s1.text)

            # S3 durability world contains old bytes.
            s3_dir = Path(tmp) / "s3_out"
            rep_s3 = check_saver(gallery.s3_save, gallery.load, {"k": 1}, {"k": 2}, materialize=str(s3_dir))
            self.assertEqual(rep_s3.exit_code, 1)
            dur_file = s3_dir / "durability" / "data" / "state.json"
            self.assertEqual(json.loads(dur_file.read_text(encoding="utf-8")), {"k": 1})

    def test_C_nonempty_file_and_passing_run_controls(self):
        """Non-empty DIR and file path exit 2; empty DIR works; passing S5 does not create DIR."""
        with tempfile.TemporaryDirectory() as tmp:
            nonempty = Path(tmp) / "nonempty"
            nonempty.mkdir()
            (nonempty / "keep.txt").write_text("hi", encoding="utf-8", newline="\n")
            with self.assertRaises(UsageError) as ctx:
                check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2}, materialize=str(nonempty))
            self.assertIn("is not empty; choose an empty or new folder", str(ctx.exception))
            self.assertFalse((nonempty / "atomicity").exists())

            # Allowed twin: existing empty directory works.
            empty = Path(tmp) / "empty"
            empty.mkdir()
            rep_ok = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2}, materialize=str(empty))
            self.assertTrue((empty / "atomicity" / "data" / "state.json").is_file())
            self.assertEqual(rep_ok.exit_code, 1)

            # File path gives clean exit 2 through CLI.
            file_target = Path(tmp) / "not_a_dir.txt"
            file_target.write_text("x", encoding="utf-8", newline="\n")
            gal = str(Path("examples") / "gallery.py")
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = cli.main([
                    "check", f"{gal}:s1_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--materialize", str(file_target),
                ])
            self.assertEqual(rc, 2)
            self.assertNotIn("Traceback", err_buf.getvalue())

            # Passing run (S5) does not create DIR and prints note.
            s5_dir = Path(tmp) / "s5_never_created"
            rep_s5 = check_saver(gallery.s5_save, gallery.load, {"k": 1}, {"k": 2}, materialize=str(s5_dir))
            self.assertEqual(rep_s5.exit_code, 0)
            self.assertFalse(s5_dir.exists())
            self.assertIn("materialize: nothing to write, no failing world", rep_s5.text)

    def test_D_E_full_tree_includes_unobserved_empty_dir_and_spaces(self):
        """Materialize writes unobserved files, empty dirs, and names with spaces; rejects unsafe paths."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "full_out"
            rep = check_saver(
                _save_s1_with_unobserved_and_space,
                _load_json,
                {"k": 1},
                {"k": 2},
                materialize=str(out_dir),
            )
            self.assertEqual(rep.exit_code, 1)
            self.assertEqual(
                (out_dir / "atomicity" / "data" / "note file.txt").read_bytes(),
                b"unobserved bytes",
            )
            self.assertTrue((out_dir / "atomicity" / "data" / "empty sub").is_dir())

            # Known-bad control: dropping unobserved files breaks the assertion above.
            from blackoutpy import materialize as mat_mod

            with self.assertRaises(UsageError):
                mat_mod._validate_rel_parts("", "../escape")
            with self.assertRaises(UsageError):
                mat_mod._validate_rel_parts("/abs", "file")

            orig_write = mat_mod._write_world_tree

            def _observed_only(dest_dir, log, world, timeline_text):
                os.makedirs(os.path.join(dest_dir, "data"), exist_ok=True)
                with open(os.path.join(dest_dir, "data", "state.json"), "wb") as fh:
                    fh.write(b"")
                with open(os.path.join(dest_dir, "TIMELINE.txt"), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(timeline_text)

            bad_dir = Path(tmp) / "bad_obs_only"
            with mock.patch.object(mat_mod, "_write_world_tree", side_effect=_observed_only):
                check_saver(
                    _save_s1_with_unobserved_and_space,
                    _load_json,
                    {"k": 1},
                    {"k": 2},
                    materialize=str(bad_dir),
                )
            self.assertFalse((bad_dir / "atomicity" / "data" / "note file.txt").exists())
            self.assertIs(mat_mod._write_world_tree, orig_write)

    def test_F_fsync_fail_each_materializes_failing_worlds_and_safe_note(self):
        """--fsync-fail each with materialize writes failing world trees and TIMELINE.txt."""
        def _save_s4(path, value):
            tmp = os.path.join(os.path.dirname(path), "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(json.dumps(value).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "each_out"
            rep = check_saver(_save_s4, _load_json, {"k": 1}, {"k": 2}, fsync_fail="each", materialize=str(out_dir))
            self.assertEqual(rep.exit_code, 1)
            self.assertTrue((out_dir / "durability").is_dir())
            self.assertTrue((out_dir / "durability" / "TIMELINE.txt").is_file())
            self.assertEqual(
                (out_dir / "durability" / "TIMELINE.txt").read_text(encoding="utf-8"),
                _extract_block(rep.text, "DURABILITY"),
            )

            # Safe saver under --fsync-fail each that handles EIO by not calling os.replace
            # (or exiting early via escaping EIO) does not create DIR and prints the note.
            def _save_s5_escape(path, value):
                tmp = os.path.join(os.path.dirname(path), "state.json.tmp")
                with open(tmp, "wb") as fh:
                    fh.write(json.dumps(value).encode("utf-8"))
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
                dfd = os.open(os.path.dirname(path), os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)

            safe_dir = Path(tmp) / "each_safe_out"
            rep_safe = check_saver(
                _save_s5_escape, _load_json, {"k": 1}, {"k": 2}, fsync_fail="each", materialize=str(safe_dir)
            )
            self.assertEqual(rep_safe.exit_code, 0)
            self.assertFalse(safe_dir.exists())
            self.assertIn("materialize: nothing to write, no failing world", rep_safe.text)


if __name__ == "__main__":
    unittest.main()
