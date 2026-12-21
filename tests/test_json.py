"""Tests for machine-readable --json output on check and replay (step 7.1)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from blackoutpy import jsonout


REPO_ROOT = Path(__file__).resolve().parent.parent
GALLERY = str(Path("examples") / "gallery.py")


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "blackoutpy", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        check=False,
    )


class JsonOutputTests(unittest.TestCase):
    """Acceptance A–D for check --json and replay --json."""

    def test_A_s1_failures_replay_and_s5_clean(self):
        """S1 emits exit_code 1 with replayable tokens; S5 emits exit_code 0 with empty failures."""
        p_s1 = _run_cli(
            "check", f"{GALLERY}:s1_save", "load",
            "--old", '{"a": 1}', "--new", '{"a": 2}', "--json",
        )
        self.assertEqual(p_s1.returncode, 1, msg=p_s1.stderr.decode("utf-8", "replace"))
        raw = p_s1.stdout
        self.assertTrue(raw.isascii())
        self.assertTrue(raw.endswith(b"\n") and not raw.endswith(b"\n\n"))
        obj = json.loads(raw.decode("ascii"))
        self.assertEqual(
            set(obj.keys()),
            {"schema", "exit_code", "verdicts", "failures", "barriers", "report"},
        )
        self.assertEqual(obj["schema"], 1)
        self.assertEqual(obj["exit_code"], 1)
        self.assertIsNone(obj["barriers"])
        self.assertEqual(set(obj["failures"].keys()), {"ATOMICITY", "DURABILITY"})
        self.assertEqual(set(obj["verdicts"].keys()), {"ATOMICITY", "DURABILITY"})
        self.assertEqual(raw.decode("ascii"), json.dumps(obj, ensure_ascii=True, sort_keys=True) + "\n")

        # Each failure token replays with --json, returning exit 1 and empty verdicts.
        for prop, detail in obj["failures"].items():
            with self.subTest(replay_prop=prop):
                p_rep = _run_cli(
                    "replay", detail["token"], f"{GALLERY}:s1_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}', "--json",
                )
                self.assertEqual(p_rep.returncode, 1, msg=p_rep.stderr.decode("utf-8", "replace"))
                rep_obj = json.loads(p_rep.stdout.decode("ascii"))
                self.assertEqual(rep_obj["schema"], 1)
                self.assertEqual(rep_obj["exit_code"], 1)
                self.assertEqual(rep_obj["verdicts"], {})
                self.assertIn(prop, rep_obj["failures"])

        # S5 clean run with --barriers produces barriers list and empty failures.
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "s5.json"
            p_s5 = _run_cli(
                "check", f"{GALLERY}:s5_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--barriers", "--json", "--out", str(out_file),
            )
            self.assertEqual(p_s5.returncode, 0, msg=p_s5.stderr.decode("utf-8", "replace"))
            self.assertEqual(out_file.read_bytes(), p_s5.stdout)
            s5_obj = json.loads(p_s5.stdout.decode("ascii"))
            self.assertEqual(s5_obj["exit_code"], 0)
            self.assertEqual(s5_obj["failures"], {})
            self.assertIsInstance(s5_obj["barriers"], list)

    def test_B_errors_emit_json_and_stderr_exit_2(self):
        """Equal old/new, refused call, and argparse errors emit one JSON error object on stdout."""
        with tempfile.TemporaryDirectory() as tmp:
            refused = Path(tmp) / "refused_link.py"
            refused.write_text(
                "import json, os\n"
                "def save(path, value):\n"
                "    os.link(path, path + '.h')\n"
                "def load(path):\n"
                "    with open(path, 'rb') as f: return json.loads(f.read().decode('utf-8'))\n",
                encoding="utf-8",
                newline="\n",
            )
            cases = [
                (
                    "equal_old_new",
                    ["check", f"{GALLERY}:s5_save", "load", "--old", '{"a": 1}', "--new", '{"a": 1}', "--json"],
                ),
                (
                    "refused_call",
                    ["check", f"{refused}:save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}', "--json"],
                ),
                (
                    "argparse_error",
                    ["check", "--json", "--unknown-flag-xyz"],
                ),
            ]
            for label, args in cases:
                with self.subTest(case=label):
                    proc = _run_cli(*args)
                    self.assertEqual(proc.returncode, 2, msg=proc.stderr.decode("utf-8", "replace"))
                    err_text = proc.stderr.decode("utf-8", "replace")
                    self.assertNotIn("Traceback", err_text)
                    self.assertTrue(err_text.startswith("blackoutpy: error: "), msg=err_text)
                    self.assertTrue(proc.stdout.isascii())
                    obj = json.loads(proc.stdout.decode("ascii"))
                    self.assertEqual(set(obj.keys()), {"schema", "exit_code", "error"})
                    self.assertEqual(obj["schema"], 1)
                    self.assertEqual(obj["exit_code"], 2)
                    self.assertIn(obj["error"], err_text)

    def test_C_control_chars_in_loader_error_stay_pure_ascii_json(self):
        """Control characters and non-ASCII in loader errors serialize as pure ASCII JSON."""
        from blackoutpy.explore import explore_properties
        from blackoutpy.report import build_saver_report
        from blackoutpy.session import run_recorded
        from examples import gallery

        def _evil_load(_path):
            raise ValueError("boom\x1b[2J\r\u202e\nATOMICITY   SAFE")

        rec = run_recorded(
            lambda r: gallery.s1_save(os.path.join(r, "data", "state.json"), {"a": 2}),
            dirs=("data",),
            files={"data/state.json": b'{"a": 1}'},
        )
        exp = explore_properties(
            rec,
            {"ATOMICITY": lambda p, _a: _evil_load(p), "DURABILITY": lambda _r, _a: True},
            model="strict",
            torn=False,
        )
        rep = build_saver_report("s1_save", "path, value", "path,value", "detected", "evil_load", {"a": 1}, exp)
        encoded = jsonout.format_report(rep)
        self.assertTrue(encoded.isascii())
        obj = json.loads(encoded)
        self.assertEqual(obj["schema"], 1)
        self.assertEqual(obj["exit_code"], 1)
        self.assertNotIn("\x1b", obj["report"])
        self.assertNotIn("\u202e", obj["report"])


if __name__ == "__main__":
    unittest.main()
