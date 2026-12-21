"""Tests for check --emit-test and blackoutpy.emit."""

import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from blackoutpy import emit
from blackoutpy.errors import UsageError


REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(*args, cwd=REPO_ROOT):
    return subprocess.run(
        [sys.executable, "-m", "blackoutpy", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )


def _run_unittest_file(test_path):
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing}" if existing else str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "unittest", test_path.name],
        cwd=test_path.parent,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )


def _copy_gallery(tmp):
    """Copy the gallery next to the emitted file, so both share a drive on Windows."""
    return shutil.copy(REPO_ROOT / "examples" / "gallery.py", Path(tmp) / "gallery.py")


class EmitTestCommandTests(unittest.TestCase):
    """Verify --emit-test output, execution, escaping, and refusal rules."""

    def test_emit_s1_fails_and_edited_to_s5_passes(self):
        """Acceptance A: emitted S1 test fails showing report; editing to s5_save passes."""
        with tempfile.TemporaryDirectory() as tmp:
            gallery = _copy_gallery(tmp)
            out_path = Path(tmp) / "test_s1.py"
            proc = _run_cli(
                "check", f"{gallery}:s1_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--emit-test", str(out_path),
            )
            self.assertEqual(proc.returncode, 1, msg=proc.stderr)
            self.assertTrue(out_path.is_file(), msg="expected emitted test file")

            raw = out_path.read_bytes()
            self.assertNotIn(b"\r", raw, msg="emitted file must use LF line endings")
            text = raw.decode("utf-8")
            ast.parse(text, filename=str(out_path))
            self.assertNotIn(str(REPO_ROOT), text, msg="emitted file must not embed absolute paths")
            self.assertNotIn(str(REPO_ROOT.resolve()), text)
            self.assertNotIn(str(Path(tmp).resolve()), text)

            # Running emitted S1 test fails and prints the report text.
            res_fail = _run_unittest_file(out_path)
            self.assertNotEqual(res_fail.returncode, 0)
            combined = res_fail.stdout + res_fail.stderr
            self.assertIn("ATOMICITY   UNSAFE", combined)

            # Editing s1_save -> s5_save makes the emitted test pass (drop .pyc from same-second edit).
            shutil.rmtree(out_path.parent / "__pycache__", ignore_errors=True)
            edited = text.replace("s1_save", "s5_save")
            self.assertNotEqual(edited, text)
            out_path.write_text(edited, encoding="utf-8", newline="\n")
            res_ok = _run_unittest_file(out_path)
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)

    def test_emit_escapes_special_old_values(self):
        """Acceptance B: quotes, backslashes, newlines, and triple quotes parse and run."""
        tricky_old = {
            "q": 'single \' and double " quotes',
            "bs": r"a\b\\c",
            "nl": "line1\nline2\r\nline3",
            "tq": 'before """ inside """ after',
        }
        tricky_new = {"ok": True}
        with tempfile.TemporaryDirectory() as tmp:
            gallery = _copy_gallery(tmp)
            out_path = Path(tmp) / "test_tricky.py"
            old_file = Path(tmp) / "old.json"
            new_file = Path(tmp) / "new.json"
            old_file.write_text(json.dumps(tricky_old), encoding="utf-8", newline="\n")
            new_file.write_text(json.dumps(tricky_new), encoding="utf-8", newline="\n")
            proc = _run_cli(
                "check", f"{gallery}:s1_save", "load",
                "--old-file", str(old_file), "--new-file", str(new_file),
                "--emit-test", str(out_path),
            )
            self.assertEqual(proc.returncode, 1, msg=proc.stderr)
            text = out_path.read_text(encoding="utf-8")
            ast.parse(text, filename=str(out_path))
            res = _run_unittest_file(out_path)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("ATOMICITY   UNSAFE", res.stdout + res.stderr)

    def test_emit_s5_writes_nothing_and_existing_file_refused(self):
        """Acceptance C: S5 writes nothing with message; existing PATH exits 2."""
        with tempfile.TemporaryDirectory() as tmp:
            gallery = _copy_gallery(tmp)
            nope = Path(tmp) / "nope.py"
            proc = _run_cli(
                "check", f"{gallery}:s5_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--emit-test", str(nope),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertFalse(nope.exists(), msg="passing saver must not write test file")
            self.assertIn("emit-test: nothing to write, no failing world", proc.stdout)

            existing = Path(tmp) / "already.py"
            existing.write_text("# keep me\n", encoding="utf-8", newline="\n")
            refused = _run_cli(
                "check", f"{gallery}:s1_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--emit-test", str(existing),
            )
            self.assertEqual(refused.returncode, 2)
            self.assertNotIn("Traceback", refused.stderr)
            self.assertIn("already exists", refused.stderr)
            self.assertEqual(existing.read_text(encoding="utf-8"), "# keep me\n")

    def test_emit_module_form_and_determinism(self):
        """Module form uses importlib.import_module and repeated emits are byte-identical."""
        with tempfile.TemporaryDirectory() as tmp:
            out_a = Path(tmp) / "test_a.py"
            out_b = Path(tmp) / "test_b.py"
            args = (
                "check", "examples.gallery:s1_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--model", "relaxed", "--seed", "7",
            )
            p1 = _run_cli(*args, "--emit-test", str(out_a))
            p2 = _run_cli(*args, "--emit-test", str(out_b))
            self.assertEqual(p1.returncode, 1, msg=p1.stderr)
            self.assertEqual(p2.returncode, 1, msg=p2.stderr)
            bytes_a = out_a.read_bytes()
            bytes_b = out_b.read_bytes()
            self.assertEqual(bytes_a, bytes_b)
            text = bytes_a.decode("utf-8")
            self.assertIn("importlib.import_module('examples.gallery')", text)
            res = _run_unittest_file(out_a)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("ATOMICITY", res.stdout + res.stderr)

    def test_emit_preserves_check_options(self):
        """Emitted test forwards order, model, torn, fsync_fail, and seed."""
        with tempfile.TemporaryDirectory() as tmp:
            saver = Path(tmp) / "saver.py"
            saver.write_text(
                "import json, os\n"
                "def save(path, value):\n"
                "    t = path + '.tmp'\n"
                "    with open(t, 'w', encoding='utf-8') as f:\n"
                "        json.dump(value, f)\n"
                "        f.flush()\n"
                "        try:\n"
                "            os.fsync(f.fileno())\n"
                "        except OSError:\n"
                "            pass\n"
                "    os.replace(t, path)\n"
                "def load(path):\n"
                "    with open(path, encoding='utf-8') as f:\n"
                "        return json.load(f)\n",
                encoding="utf-8",
                newline="\n",
            )
            out_path = Path(tmp) / "test_opts.py"
            proc = _run_cli(
                "check", f"{saver}:save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 2}',
                "--order", "path,value", "--model", "strict",
                "--torn", "--fsync-fail", "each", "--seed", "42",
                "--emit-test", str(out_path),
            )
            self.assertEqual(proc.returncode, 1, msg=proc.stderr)
            text = out_path.read_text(encoding="utf-8")
            ast.parse(text, filename=str(out_path))
            self.assertIn("order=json.loads('\"path,value\"')", text)
            self.assertIn("model=json.loads('\"strict\"')", text)
            self.assertIn("torn=json.loads('true')", text)
            self.assertIn("fsync_fail=json.loads('\"each\"')", text)
            self.assertIn("seed=json.loads('42')", text)
            res = _run_unittest_file(out_path)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("DURABILITY", res.stdout + res.stderr)

    def test_emit_embeds_setup_files(self):
        """An emitted test places the same setup files, so it can fail and later pass."""
        with tempfile.TemporaryDirectory() as tmp:
            saver = Path(tmp) / "saver.py"
            saver.write_text(
                "import json\n"
                "def save(path, value):\n"
                "    with open(path, encoding='utf-8') as f:\n"
                "        doc = json.load(f)\n"
                "    doc['n'] = value\n"
                "    with open(path, 'w', encoding='utf-8') as f:\n"
                "        json.dump(doc, f)\n"
                "def load(path):\n"
                "    with open(path, encoding='utf-8') as f:\n"
                "        return json.load(f)['n']\n",
                encoding="utf-8",
                newline="\n",
            )
            seed_file = Path(tmp) / "seed.json"
            seed_file.write_text('{"n": 0}', encoding="utf-8", newline="\n")
            out_path = Path(tmp) / "test_setup.py"
            proc = _run_cli(
                "check", f"{saver}:save", "load", "--old", "1", "--new", "2",
                "--setup-file", f"state.json={seed_file}", "--emit-test", str(out_path),
            )
            self.assertEqual(proc.returncode, 1, msg=proc.stderr)
            seed_file.unlink()
            res = _run_unittest_file(out_path)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("ATOMICITY   UNSAFE", res.stdout + res.stderr)

    def test_emit_refuses_unrelatable_path_before_the_check_runs(self):
        """A saver on another drive is refused up front, so no finished report is lost."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = str(Path(tmp) / "test_x.py")
            with mock.patch("os.path.relpath", side_effect=ValueError("different drive")):
                with self.assertRaisesRegex(UsageError, "cannot compute relative path"):
                    emit.validate_emit_path(out_path, "saver.py:save", "load")
                emit.validate_emit_path(out_path, "package.saver:save", "load")


if __name__ == "__main__":
    unittest.main()
