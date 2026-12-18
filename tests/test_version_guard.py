"""Tests for the Python version guard in blackoutpy/__init__.py."""

import ast
from pathlib import Path
import unittest


INIT_PATH = Path(__file__).resolve().parent.parent / "blackoutpy" / "__init__.py"


class VersionGuardTests(unittest.TestCase):
    """Verify Python 3.8 parseability and minimum-version checking."""

    def test_init_parses_as_python_3_8(self):
        """Ensure blackoutpy/__init__.py parses under Python 3.8 syntax."""
        source = INIT_PATH.read_text(encoding="utf-8")
        ast.parse(source, filename=str(INIT_PATH), feature_version=(3, 8))

    def test_match_statement_rejected_as_python_3_8(self):
        """Ensure the Python 3.8 parse check rejects a match statement."""
        bad_source = "match x:\n    case 1:\n        pass\n"
        with self.assertRaises(SyntaxError):
            ast.parse(bad_source, feature_version=(3, 8))

    def test_check_python_rejects_old_and_accepts_supported(self):
        """Ensure _check_python rejects 3.10.9 and accepts 3.11.0 and 3.14.1."""
        from blackoutpy import _check_python

        msg = _check_python((3, 10, 9))
        self.assertIsNotNone(msg)
        self.assertIn("3.11", msg)
        self.assertIn("3.10.9", msg)
        self.assertIsNone(_check_python((3, 11, 0)))
        self.assertIsNone(_check_python((3, 14, 1)))


if __name__ == "__main__":
    unittest.main()
