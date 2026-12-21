"""Tests for automatic empty-file retry on in-place savers (step 6.1, F-42)."""

import json
import os
from unittest.mock import patch
import unittest

from blackoutpy import check_saver, replay
from blackoutpy.cli import main as cli_main
from blackoutpy.errors import WorkloadError
from blackoutpy.saver import _record_old_state
from examples.gallery import load as gallery_load, s1_save, s5_save
import io
import contextlib


SETUP_LINE = (
    "setup:      save(old) needs an existing file; started from an empty "
    "data/state.json and ran save(old) twice"
)
RETRY_SUFFIX = (
    "; Blackoutpy builds the old state by running save(old) on an empty disk, "
    "then retries with an empty data/state.json already present, and both failed"
)


def _load_json(path):
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def _save_rplus(path, value):
    data = json.dumps(value).encode("utf-8")
    with open(path, "r+b") as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def _save_bak_plain(path, value):
    os.replace(path, path + ".bak")
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(value))


def _save_os_open_no_creat(path, value):
    fd = os.open(path, os.O_WRONLY)
    try:
        os.write(fd, json.dumps(value).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


class InPlaceSaverTests(unittest.TestCase):
    """Acceptance A–E and allowed twin for automatic in-place old-state retry."""

    def test_A_rplus_saver_retries_and_is_safe(self):
        """r+b saver (write, truncate, flush, fsync) gets setup line and SAFE/SAFE."""
        rep = check_saver(_save_rplus, _load_json, 1, 2)
        self.assertIn(SETUP_LINE, rep.text)
        lines = rep.text.splitlines()
        scen_idx = next(i for i, ln in enumerate(lines) if ln.startswith("scenario:"))
        self.assertEqual(lines[scen_idx + 1], SETUP_LINE)
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "SAFE")
        # Also verify --fsync-fail each carries the setup line.
        rep_each = check_saver(_save_rplus, _load_json, 1, 2, fsync_fail="each")
        self.assertIn(SETUP_LINE, rep_each.text)

    def test_B_bak_saver_retries_fails_and_replays(self):
        """os.replace(path, path+'.bak') + plain write gets setup line, UNSAFE/UNSAFE, and replays."""
        rep = check_saver(_save_bak_plain, _load_json, {"a": 1}, {"a": 2})
        self.assertIn(SETUP_LINE, rep.text)
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "UNSAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "UNSAFE")
        self.assertEqual(rep.exit_code, 1)
        tok = rep.failing_details["ATOMICITY"]["token"]
        replayed = replay(tok, _save_bak_plain, _load_json, {"a": 1}, {"a": 2})
        self.assertEqual(replayed.exit_code, 1)
        self.assertIn(f"replay:     reproduced token {tok[:20]}...", replayed.text)

    def test_C_os_open_without_o_creat_reaches_verdict_with_setup_line(self):
        """os.open(path, O_WRONLY) without O_CREAT reaches a verdict with the setup line."""
        rep = check_saver(_save_os_open_no_creat, _load_json, 1, 2)
        self.assertIn(SETUP_LINE, rep.text)
        self.assertIn(rep.exit_code, (0, 1))

    def test_D_bak_base_files_hold_old_value_not_empty_and_control(self):
        """Retry runs save(old) twice so data/state.json.bak holds old value, not b''."""
        _dirs, base_files, retried = _record_old_state(
            _save_bak_plain, _load_json, {"a": 1}, "path,value", "detected", 30.0, 120.0, 0
        )
        self.assertTrue(retried)
        self.assertEqual(json.loads(base_files["data/state.json.bak"].decode("utf-8")), {"a": 1})
        self.assertNotEqual(base_files["data/state.json.bak"], b"")

        # Control: if the retry called save(old) only once, .bak would hold b"".
        from blackoutpy import session as _session

        def _one_call_run(fn, **kwargs):
            def _single(root):
                _save_bak_plain(os.path.join(root, "data", "state.json"), {"a": 1})
            return orig_run(_single if kwargs.get("files") else fn, **kwargs)

        orig_run = _session.run_recorded
        with patch("blackoutpy.saver.run_recorded", side_effect=_one_call_run):
            _, ctrl_files, ctrl_retried = _record_old_state(
                _save_bak_plain, _load_json, {"a": 1}, "path,value", "detected", 30.0, 120.0, 0
            )
        self.assertTrue(ctrl_retried)
        self.assertEqual(ctrl_files["data/state.json.bak"], b"")

    def test_E_json_load_and_missing_subdir_fail_with_original_error_and_suffix(self):
        """json.load(open(path)) and missing subdir exit 2 with original error and suffix."""
        def _save_reads_first(path, value):
            with open(path, "r", encoding="utf-8") as f:
                _ = json.load(f)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(value, f)

        def _save_missing_subdir(path, value):
            sub = os.path.join(os.path.dirname(path), "missing", "state.json")
            with open(sub, "w", encoding="utf-8") as f:
                json.dump(value, f)

        for label, saver in (("reads_first", _save_reads_first), ("missing_subdir", _save_missing_subdir)):
            with self.subTest(case=label):
                with self.assertRaises(WorkloadError) as ctx:
                    check_saver(saver, _load_json, {"a": 1}, {"a": 2})
                msg = str(ctx.exception)
                self.assertIn("FileNotFoundError", msg)
                self.assertTrue(msg.endswith(RETRY_SUFFIX), msg=msg)

    def test_twin_s1_and_s5_have_no_setup_line(self):
        """Existing empty-disk savers S1 and S5 print no setup: line."""
        rep1 = check_saver(s1_save, gallery_load, {"a": 1}, {"a": 2})
        rep5 = check_saver(s5_save, gallery_load, {"a": 1}, {"a": 2})
        self.assertNotIn("setup:", rep1.text)
        self.assertNotIn("setup:", rep5.text)

    def test_cli_exit_2_on_failed_retry(self):
        """CLI check on a failing in-place saver exits 2 without traceback."""
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad_inplace.py"
            p.write_text(
                "import json\n"
                "def save(path, value):\n"
                "    with open(path, 'r', encoding='utf-8') as f: json.load(f)\n"
                "    with open(path, 'w', encoding='utf-8') as f: json.dump(value, f)\n"
                "def load(path):\n"
                "    with open(path, 'rb') as f: return json.loads(f.read().decode('utf-8'))\n",
                encoding="utf-8",
                newline="\n",
            )
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_main(["check", f"{p}:save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}'])
            self.assertEqual(rc, 2)
            self.assertIn("FileNotFoundError", err_buf.getvalue())
            self.assertIn(RETRY_SUFFIX, err_buf.getvalue())
            self.assertNotIn("Traceback", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
