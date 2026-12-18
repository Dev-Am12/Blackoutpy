"""Check that Python files under blackoutpy/, tools/, and tests/ use stdlib only."""

import ast
from pathlib import Path
import sys


IGNORED_TOP_LEVEL = {"blackoutpy"}
DEFAULT_TARGETS = ("blackoutpy", "tools", "tests")


def _collect_py_files(paths):
    """Expand files and directories into a sorted list of unique .py paths."""
    collected = []
    seen = set()
    for raw_path in paths:
        path = Path(raw_path)
        if not path.exists():
            continue
        if path.is_dir():
            candidates = sorted(path.rglob("*.py"))
        elif path.suffix == ".py":
            candidates = [path]
        else:
            candidates = []
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                collected.append(candidate)
    collected.sort(key=lambda item: item.as_posix())
    return collected


def _check_file(path):
    """Return (path, lineno, module) violations found in one Python file."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level = alias.name.split(".")[0]
                if top_level not in IGNORED_TOP_LEVEL and top_level not in sys.stdlib_module_names:
                    violations.append((path, node.lineno, top_level))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 or not node.module:
                continue
            top_level = node.module.split(".")[0]
            if top_level not in IGNORED_TOP_LEVEL and top_level not in sys.stdlib_module_names:
                violations.append((path, node.lineno, top_level))
    return violations


def find_violations(paths):
    """Find non-stdlib top-level imports across the given Python files or directories."""
    violations = []
    for py_file in _collect_py_files(paths):
        violations.extend(_check_file(py_file))
    violations.sort(key=lambda item: (item[0].as_posix(), item[1], item[2]))
    return violations


def main(argv=None):
    """Run the stdlib-only check and exit 0 when clean or 1 on violations."""
    args = sys.argv[1:] if argv is None else argv
    if args:
        targets = [Path(arg) for arg in args]
    else:
        repo_root = Path(__file__).resolve().parent.parent
        targets = [repo_root / name for name in DEFAULT_TARGETS]

    files = _collect_py_files(targets)
    violations = []
    for py_file in files:
        violations.extend(_check_file(py_file))
    violations.sort(key=lambda item: (item[0].as_posix(), item[1], item[2]))

    for path, lineno, module in violations:
        print(f"{path.as_posix()}:{lineno}: {module}")
    print(f"stdlib-only check: {len(files)} files, {len(violations)} violations")
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
