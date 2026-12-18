"""Tests for tools/check_stdlib_only.py."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL_PATH = REPO_ROOT / "tools" / "check_stdlib_only.py"


def _load_tool():
    """Load tools/check_stdlib_only.py directly via importlib."""
    spec = importlib.util.spec_from_file_location("check_stdlib_only", TOOL_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load tool at {TOOL_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StdlibOnlyTests(unittest.TestCase):
    """Verify the stdlib-only checker accepts clean code and rejects third-party imports."""

    def test_repository_has_no_violations(self):
        """Ensure blackoutpy/, tools/ and tests/ import only stdlib modules."""
        tool = _load_tool()
        targets = [REPO_ROOT / "blackoutpy", REPO_ROOT / "tools", REPO_ROOT / "tests"]
        violations = tool.find_violations(targets)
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
        tool = _load_tool()
        with tempfile.TemporaryDirectory() as tmp:
            good_file = Path(tmp) / "good.py"
            good_file.write_text("import json\nimport os\n", encoding="utf-8", newline="\n")

            self.assertEqual(tool.find_violations([good_file]), [])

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


if __name__ == "__main__":
    unittest.main()
