"""Tests for tools/check_stdlib_only.py."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import check_stdlib_only


REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL_PATH = REPO_ROOT / "tools" / "check_stdlib_only.py"


class StdlibOnlyTests(unittest.TestCase):
    """Verify the stdlib-only checker accepts clean/first-party code and rejects others."""

    def test_repository_has_no_violations(self):
        """Ensure blackoutpy/, tools/ and tests/ import only stdlib or first-party modules."""
        targets = [REPO_ROOT / "blackoutpy", REPO_ROOT / "tools", REPO_ROOT / "tests"]
        violations = check_stdlib_only.find_violations(targets)
        self.assertEqual(violations, [])

        result = subprocess.run(
            [sys.executable, str(TOOL_PATH)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        self.assertIn("0 violations", result.stdout)

    def test_third_party_import_is_reported_and_exits_1(self):
        """Ensure a file importing requests fails with exit status 1 and names it."""
        with tempfile.TemporaryDirectory() as tmp:
            bad_file = Path(tmp) / "bad.py"
            bad_file.write_text("import requests\n", encoding="utf-8", newline="\n")

            result = subprocess.run(
                [sys.executable, str(TOOL_PATH), str(tmp)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
            self.assertIn("requests", result.stdout)
            self.assertIn("1 violations", result.stdout)

    def test_stdlib_imports_are_clean(self):
        """Ensure a file importing only json and os reports no violations."""
        with tempfile.TemporaryDirectory() as tmp:
            good_file = Path(tmp) / "good.py"
            good_file.write_text("import json\nimport os\n", encoding="utf-8", newline="\n")

            self.assertEqual(check_stdlib_only.find_violations([good_file]), [])

            result = subprocess.run(
                [sys.executable, str(TOOL_PATH), str(good_file)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertIn("0 violations", result.stdout)

    def test_unknown_import_is_reported_and_sibling_import_is_clean(self):
        """Ensure an unknown import fails while a sibling file import in the same tree passes."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "sibling_helper.py").write_text("VALUE = 1\n", encoding="utf-8", newline="\n")
            good_file = tmp_path / "uses_sibling.py"
            good_file.write_text("import sibling_helper\n", encoding="utf-8", newline="\n")
            self.assertEqual(check_stdlib_only.find_violations([tmp_path]), [])

            bad_file = tmp_path / "uses_unknown.py"
            bad_file.write_text("import no_such_module_xyz\n", encoding="utf-8", newline="\n")
            violations = check_stdlib_only.find_violations([tmp_path])
            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0][2], "no_such_module_xyz")

            result = subprocess.run(
                [sys.executable, str(TOOL_PATH), str(tmp_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
            self.assertIn("no_such_module_xyz", result.stdout)


if __name__ == "__main__":
    unittest.main()
