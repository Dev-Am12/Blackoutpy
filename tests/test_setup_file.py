"""Tests for --setup-file NAME=PATH and setup_files API (step 7.2)."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from blackoutpy import check_saver, cli, replay
from blackoutpy.errors import UsageError, WorkloadError
from examples import gallery


REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "blackoutpy", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _load_doc(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))["n"]


def _save_updating_doc(path, value):
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    doc["n"] = value
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)


class SetupFileTests(unittest.TestCase):
    """Acceptance A–C for --setup-file NAME=PATH and setup_files=..."""

    def test_A_updating_saver_fails_without_setup_file_passes_with_it_and_replays(self):
        """Saver reading real JSON before write fails without --setup-file, works and replays with it."""
        seed_bytes = b'{"n": {"a": 0}}'
        # Without setup_files: fails with WorkloadError (exit 2) after retry also fails.
        with self.assertRaises(WorkloadError):
            check_saver(_save_updating_doc, _load_doc, {"a": 1}, {"a": 2})

        with tempfile.TemporaryDirectory() as tmp:
            saver_py = Path(tmp) / "upd.py"
            saver_py.write_text(
                "import json\n"
                "def save(path, value):\n"
                "    with open(path, 'r', encoding='utf-8') as f:\n"
                "        doc = json.load(f)\n"
                "    doc['n'] = value\n"
                "    with open(path, 'w', encoding='utf-8') as f:\n"
                "        json.dump(doc, f)\n"
                "def load(path):\n"
                "    with open(path, 'rb') as f:\n"
                "        return json.loads(f.read().decode('utf-8'))['n']\n",
                encoding="utf-8",
                newline="\n",
            )
            seed_file = Path(tmp) / "seed.json"
            seed_file.write_bytes(seed_bytes)

            # Without flag: CLI exits 2.
            p_no = _run_cli(
                "check", f"{saver_py}:save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
            )
            self.assertEqual(p_no.returncode, 2, msg=p_no.stderr)

            # With --setup-file: reaches verdict (exit 1, unsafe plain overwrite) and prints setup line.
            p_yes = _run_cli(
                "check", f"{saver_py}:save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--setup-file", f"state.json={seed_file}",
            )
            self.assertEqual(p_yes.returncode, 1, msg=p_yes.stderr + p_yes.stdout)
            lines = p_yes.stdout.splitlines()
            scen_idx = next(i for i, ln in enumerate(lines) if ln.startswith("scenario:"))
            self.assertEqual(lines[scen_idx + 1], "setup:      files placed before save(old): state.json")
            tok = next(ln.split("replay token: ", 1)[1] for ln in lines if ln.startswith("replay token: "))

            # Replay with the same --setup-file reproduces exit 1.
            p_rep = _run_cli(
                "replay", tok, f"{saver_py}:save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--setup-file", f"state.json={seed_file}",
            )
            self.assertEqual(p_rep.returncode, 1, msg=p_rep.stderr + p_rep.stdout)

            # Replay without --setup-file fails with exit 2.
            p_rep_no = _run_cli(
                "replay", tok, f"{saver_py}:save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
            )
            self.assertEqual(p_rep_no.returncode, 2)

            # Sorted multiple setup files in report header.
            extra_file = Path(tmp) / "extra.bin"
            extra_file.write_bytes(b"x")
            rep_multi = check_saver(
                _save_updating_doc, _load_doc,
                {"a": 1}, {"a": 2},
                setup_files={"z.txt": b"1", "state.json": seed_bytes, "a.txt": b"2"},
            )
            self.assertIn("setup:      files placed before save(old): a.txt, state.json, z.txt", rep_multi.text)

    def test_A2_no_empty_file_retry_when_setup_files_given(self):
        """With setup_files given, FileNotFoundError keeps the normal message with no retry suffix."""
        def _missing_file_saver(path, value):
            with open(path, "r+", encoding="utf-8") as fh:
                fh.write(json.dumps(value))

        with self.assertRaises(WorkloadError) as ctx:
            check_saver(_missing_file_saver, _load_doc, 1, 2, setup_files={"other.txt": b"ok"})
        self.assertIn("FileNotFoundError", str(ctx.exception))
        self.assertNotIn("then retries with an empty data/state.json", str(ctx.exception))

    def test_B_bad_setup_file_names_and_unreadable_paths_exit_2_one_line(self):
        """Empty, slash, backslash, dotdot, dot, drive letter, duplicate, missing '=' and bad path exit 2."""
        gal = str(Path("examples") / "gallery.py")
        with tempfile.TemporaryDirectory() as tmp:
            ok_file = Path(tmp) / "ok.bin"
            ok_file.write_bytes(b"data")
            missing_file = Path(tmp) / "missing.bin"
            cases = [
                ("missing_eq", [f"state.json"]),
                ("empty_name", [f"={ok_file}"]),
                ("slash", [f"a/b={ok_file}"]),
                ("backslash", [f"a\\b={ok_file}"]),
                ("dotdot", [f"..={ok_file}"]),
                ("dot", [f".={ok_file}"]),
                ("drive", [f"C:foo={ok_file}"]),
                ("duplicate", [f"a={ok_file}", f"a={ok_file}"]),
                ("missing_path", [f"a={missing_file}"]),
                ("dir_path", [f"a={tmp}"]),
            ]
            for label, specs in cases:
                with self.subTest(case=label):
                    argv = ["check", f"{gal}:s5_save", "load", "--old", "1", "--new", "2"]
                    for spec in specs:
                        argv.extend(["--setup-file", spec])
                    err_buf = io.StringIO()
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
                        rc = cli.main(argv)
                    err = err_buf.getvalue()
                    self.assertEqual(rc, 2, msg=f"{label}: {err!r}")
                    self.assertTrue(err.startswith("blackoutpy: error: "), msg=err)
                    self.assertEqual(len(err.splitlines()), 1, msg=err)
                    self.assertNotIn("Traceback", err)

            # API validation too.
            with self.assertRaises(UsageError):
                check_saver(gallery.s5_save, gallery.load, 1, 2, setup_files={"a/b": b"x"})
            with self.assertRaises(UsageError):
                replay("bp1.bad", gallery.s5_save, gallery.load, 1, 2, setup_files={"a\\b": b"x"})

    def test_C_twin_without_setup_file_has_no_setup_line(self):
        """Without setup_files, S1 and S5 produce no setup: line."""
        r1 = check_saver(gallery.s1_save, gallery.load, {"a": 1}, {"a": 2})
        r5 = check_saver(gallery.s5_save, gallery.load, {"a": 1}, {"a": 2})
        self.assertNotIn("setup:", r1.text)
        self.assertNotIn("setup:", r5.text)


if __name__ == "__main__":
    unittest.main()
