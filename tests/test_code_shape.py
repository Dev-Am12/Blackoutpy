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
    "blackoutpy/patch_stubs.py",
    "blackoutpy/cli.py",
    "blackoutpy/cli_args.py",
    "blackoutpy/report.py",
    "blackoutpy/tempdir.py",
)
SPLIT_MODULES = (
    "blackoutpy/patch.py",
    "blackoutpy/patch_stubs.py",
    "blackoutpy/cli.py",
    "blackoutpy/cli_args.py",
)
MAX_FUNCTION_LINES = 60
MAX_MODULE_LINES = 500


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

    def test_split_modules_at_most_500_lines(self):
        """Split patch and cli modules exist and each has at most 500 lines."""
        violations = {}
        for rel in SPLIT_MODULES:
            path = REPO_ROOT / rel
            if not path.is_file():
                violations[rel] = "missing"
                continue
            count = len(path.read_text(encoding="utf-8").splitlines())
            if count > MAX_MODULE_LINES:
                violations[rel] = count
        self.assertEqual(violations, {}, msg=f"module size violations (max {MAX_MODULE_LINES}): {violations}")

    def test_no_private_vfs_or_fds_access_in_tempdir_and_readcalls(self):
        """tempdir.py and readcalls.py use public Vfs and FakeFds methods, not private fields."""
        checks = (
            ("blackoutpy/tempdir.py", ("vfs._",)),
            ("blackoutpy/readcalls.py", ("fds._",)),
        )
        found = []
        for rel, needles in checks:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for needle in needles:
                if needle in text:
                    found.append(f"{rel}: {needle}")
        self.assertEqual(found, [], msg=f"private accesses remaining: {found}")


if __name__ == "__main__":
    unittest.main()
