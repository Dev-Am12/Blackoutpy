"""Check that refactored modules keep every function short (<= 60 lines)."""

import ast
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKED_MODULES = (
    "blackoutpy/saver.py",
    "blackoutpy/barriers.py",
    "blackoutpy/materialize.py",
    "blackoutpy/patch.py",
    "blackoutpy/cli.py",
    "blackoutpy/report.py",
    "blackoutpy/tempdir.py",
)
MAX_FUNCTION_LINES = 60


def _long_functions(path, limit=MAX_FUNCTION_LINES):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            span = node.end_lineno - node.lineno + 1
            if span > limit:
                found.append((node.name, span))
    return sorted(found)


class CodeShapeTests(unittest.TestCase):
    """Enforce the 60-line maximum function length on checked blackoutpy modules."""

    def test_no_function_exceeds_60_lines(self):
        """No function in checked blackoutpy modules exceeds 60 lines."""
        violations = {}
        for rel in CHECKED_MODULES:
            found = _long_functions(REPO_ROOT / rel)
            if found:
                violations[rel] = found
        self.assertEqual(violations, {}, msg=f"functions over {MAX_FUNCTION_LINES} lines: {violations}")


if __name__ == "__main__":
    unittest.main()
