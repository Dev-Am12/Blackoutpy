"""Runner for hostile/ cases, generated CLI refusals, check semantics, and fstat passthrough."""

import ast
import contextlib
import importlib
import io
import ntpath
import os
from pathlib import Path
import posixpath
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from blackoutpy import classification, cli, explore
from blackoutpy.session import VIRTUAL_ROOT, activate
from blackoutpy.vfs import Vfs


REPO_ROOT = Path(__file__).resolve().parent.parent
HOSTILE_DIR = REPO_ROOT / "hostile"
DEFAULT_ARGS = ('--old', '{"a": 1}', '--new', '{"a": 2}')

_SKIP_REASONS = {
    "wrong_drive_windows.py": (
        os.name != "nt",
        "Windows-only: wrong drive-letter absolute path requires Windows path semantics",
    ),
    "refused_os_sync.py": (
        not hasattr(os, "sync"),
        "POSIX-only: os.sync does not exist on this platform",
    ),
}


def _parse_case(case_path):
    """Parse (expected_exit, message_or_None, extra_args) from a hostile file docstring."""
    source = case_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(case_path))
    doc = ast.get_docstring(tree)
    if not doc:
        raise AssertionError(f"{case_path.name}: missing module docstring")
    lines = [line.strip() for line in doc.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("expect: exit="):
        raise AssertionError(f"{case_path.name}: first docstring line must be 'expect: exit=<0|1|2>'")
    expected_exit = int(lines[0].split("=", 1)[1])
    if expected_exit not in (0, 1, 2):
        raise AssertionError(f"{case_path.name}: invalid exit code {expected_exit}")
    expected_msg = None
    extra_args = list(DEFAULT_ARGS)
    for line in lines[1:]:
        if line.startswith("message:"):
            expected_msg = line[len("message:"):].strip()
        elif line.startswith("args:"):
            extra_args = shlex.split(line[len("args:"):].strip(), posix=True)
        else:
            raise AssertionError(f"{case_path.name}: unexpected docstring directive {line!r}")
    return expected_exit, expected_msg, extra_args


def _run_case_in_process(case_path):
    """Run one hostile case via cli.main and verify exit code, message, and no traceback."""
    expected_exit, expected_msg, extra_args = _parse_case(case_path)
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    if extra_args and extra_args[0] == "replay":
        argv = ["replay", extra_args[1], f"{case_path}:save", "load", *extra_args[2:]]
    else:
        argv = ["check", f"{case_path}:save", "load", *extra_args]
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = cli.main(argv)
    combined = out_buf.getvalue() + err_buf.getvalue()
    if "Traceback" in combined:
        raise AssertionError(f"{case_path.name}: traceback appeared in output:\n{combined}")
    if rc != expected_exit:
        raise AssertionError(
            f"{case_path.name}: expected exit {expected_exit}, got {rc}\n{combined}"
        )
    if expected_msg is not None and expected_msg not in combined:
        raise AssertionError(
            f"{case_path.name}: expected substring {expected_msg!r} not found in:\n{combined}"
        )
    return rc, combined


def _load_classifiable_modules():
    mods = {"os": os, "io": io}
    for name in ("posix", "nt", "fcntl"):
        try:
            mods[name] = importlib.import_module(name)
        except ImportError:
            pass
    return mods


class HostileSuiteTests(unittest.TestCase):
    """Execute all hostile/ files, subprocess smoke checks, controls, and edge cases."""

    def test_A_all_hostile_cases_in_process(self):
        """Run every file in hostile/ through blackoutpy.cli.main."""
        cases = sorted(HOSTILE_DIR.glob("*.py"))
        self.assertGreaterEqual(len(cases), 25)
        start = time.monotonic()
        for case_path in cases:
            should_skip, reason = _SKIP_REASONS.get(case_path.name, (False, ""))
            if should_skip:
                continue
            with self.subTest(case=case_path.name):
                _run_case_in_process(case_path)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 10.0, msg=f"hostile suite took {elapsed:.2f}s")
        # Ensure tripwire probe never touched the real disk.
        probe = Path(tempfile.gettempdir()) / "blackoutpy_hostile_tripwire_probe"
        self.assertFalse(probe.exists(), msg="tripwire probe unexpectedly created on real disk")
        del reason

    def test_B_three_subprocess_cases_covering_exits_0_1_2(self):
        """Run one hostile case per exit code (0, 1, 2) through `python -m blackoutpy`."""
        triples = (
            ("alias_import_save.py", 0, "ATOMICITY   SAFE"),
            ("twin_shutil_copy.py", 1, "ATOMICITY   UNSAFE"),
            ("refused_hardlink.py", 2, "os.link"),
        )
        for name, expected_rc, expected_sub in triples:
            case_path = HOSTILE_DIR / name
            with self.subTest(case=name):
                proc = subprocess.run(
                    [
                        sys.executable, "-m", "blackoutpy", "check",
                        f"{case_path}:save", "load", *DEFAULT_ARGS,
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    check=False,
                )
                combined = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
                self.assertEqual(proc.returncode, expected_rc, msg=combined)
                self.assertIn(expected_sub, combined)
                self.assertNotIn("Traceback", combined)

    def test_C_runner_known_bad_control(self):
        """A hostile case copy with a wrong expected message must fail the runner."""
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad_expect.py"
            bad.write_text(
                '"""expect: exit=0\n'
                'message: DEFINITELY_NOT_IN_REPORT_XYZ\n'
                '"""\n'
                'import json, os\n'
                'def save(path, value):\n'
                '    d = os.path.dirname(path)\n'
                '    t = os.path.join(d, "t")\n'
                '    with open(t, "wb") as f:\n'
                '        f.write(json.dumps(value).encode("utf-8"))\n'
                '        f.flush(); os.fsync(f.fileno())\n'
                '    os.replace(t, path)\n'
                '    dfd = os.open(d, os.O_RDONLY)\n'
                '    try: os.fsync(dfd)\n'
                '    finally: os.close(dfd)\n'
                'def load(path):\n'
                '    with open(path, "rb") as f: return json.loads(f.read().decode("utf-8"))\n',
                encoding="utf-8",
                newline="\n",
            )
            with self.assertRaises(AssertionError):
                _run_case_in_process(bad)

    def test_D_generated_refused_callables_through_cli(self):
        """Generate a save() per CLASS_REFUSED callable (marker-checked first) and run cli.main."""
        mods = _load_classifiable_modules()
        targets = []
        vfs = Vfs(dirs=("d",), files={"d/f": b"x"})
        with activate(vfs, root=VIRTUAL_ROOT):
            for mod_name, mod in sorted(mods.items()):
                for attr in sorted(vars(mod)):
                    if attr.startswith("_"):
                        continue
                    obj = getattr(mod, attr)
                    if not callable(obj):
                        continue
                    entry = classification.classify(mod_name, attr)
                    if entry is None or entry[0] != classification.CLASS_REFUSED:
                        continue
                    # Check marker BEFORE any generated CLI call can run.
                    self.assertTrue(
                        getattr(obj, "__blackoutpy_refused__", False),
                        msg=f"{mod_name}.{attr} lacks __blackoutpy_refused__ marker",
                    )
                    targets.append((mod_name, attr))
        self.assertGreater(len(targets), 20)

        with tempfile.TemporaryDirectory() as tmp:
            for idx, (mod_name, attr) in enumerate(targets):
                mod_file = Path(tmp) / f"gen_refused_{idx}.py"
                mod_file.write_text(
                    f"import {mod_name}\n"
                    f"def save(path, value):\n"
                    f"    {mod_name}.{attr}()\n"
                    f"def load(path):\n"
                    f"    return None\n",
                    encoding="utf-8",
                    newline="\n",
                )
                out_buf = io.StringIO()
                err_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                    rc = cli.main(["check", f"{mod_file}:save", "load", "--old", "1", "--new", "2"])
                combined = out_buf.getvalue() + err_buf.getvalue()
                with self.subTest(refused=f"{mod_name}.{attr}"):
                    self.assertEqual(rc, 2, msg=combined)
                    self.assertIn(f"{mod_name}.{attr}", combined)
                    self.assertNotIn("Traceback", combined)

    def test_E_check_semantics_and_disk_isolation(self):
        """Verify D32 check return/exception semantics and per-world disk isolation."""
        def work(root):
            with open(os.path.join(root, "f"), "wb") as fh:
                fh.write(b"ok")

        r_false = explore(work, lambda _r, _a: False)
        self.assertEqual(r_false.exit_code, 1)
        self.assertEqual(r_false.violation_messages["CHECK"], "check returned False")

        r_str = explore(work, lambda _r, _a: "custom bad")
        self.assertEqual(r_str.exit_code, 1)
        self.assertEqual(r_str.violation_messages["CHECK"], "custom bad")

        def _boom(_r, _a):
            raise ValueError("bad state")

        r_exc = explore(work, _boom)
        self.assertEqual(r_exc.exit_code, 1)
        self.assertEqual(r_exc.violation_messages["CHECK"], "ValueError: bad state")

        # Mutating the disk inside check must not leak into subsequent worlds.
        seen = []

        def _mutating_check(root, _a):
            p = os.path.join(root, "f")
            with open(p, "rb") as fh:
                data = fh.read()
            seen.append(data)
            with open(p, "wb") as fh:
                fh.write(b"CORRUPT")
            return True

        r_iso = explore(work, _mutating_check, setup={"files": {"f": b"seed"}})
        self.assertEqual(r_iso.exit_code, 0)
        self.assertTrue(seen)
        self.assertNotIn(b"CORRUPT", seen)

    def test_F_real_fd_fstat_passthrough(self):
        """os.fstat on a real descriptor opened before activate() passes through."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "real.bin"
            p.write_bytes(b"1234567")
            real_fd = os.open(p, os.O_RDONLY)
            try:
                vfs = Vfs()
                with activate(vfs, root=VIRTUAL_ROOT):
                    st = os.fstat(real_fd)
                    self.assertEqual(st.st_size, 7)
            finally:
                os.close(real_fd)

    def test_G_relative_path_message_and_ntpath_313_rule(self):
        """Relative paths give the actionable message across posixpath, ntpath, and 3.13 isabs."""
        from blackoutpy.errors import UnsupportedCallError, reject_outside_root

        # Relative POSIX and Windows paths (including drive-relative C:rel.tmp).
        for path, root, mod in (
            ("rel_state.tmp", "/__blackoutpy__/root", posixpath),
            ("sub/rel_state.tmp", "/__blackoutpy__/root", posixpath),
            ("rel_state.tmp", r"Z:\__blackoutpy__\root", ntpath),
            (r"C:rel_state.tmp", r"Z:\__blackoutpy__\root", ntpath),
        ):
            with self.subTest(path=path, mod=mod.__name__):
                with self.assertRaises(UnsupportedCallError) as ctx:
                    reject_outside_root(path, root, path_mod=mod)
                self.assertEqual(
                    str(ctx.exception),
                    f"relative path '{path}' resolves against the real working directory, "
                    "outside the virtual root; build paths from the path argument that save() receives",
                )

        # Simulate Python 3.13 ntpath.isabs (requires both drive and root).
        def _isabs_313(raw):
            drv, rest = ntpath.splitdrive(raw)
            return bool(drv) and rest[:1] in ("\\", "/")

        with mock.patch.object(ntpath, "isabs", _isabs_313):
            with self.assertRaises(UnsupportedCallError) as ctx_rel:
                reject_outside_root("rel.tmp", r"Z:\__blackoutpy__\root", path_mod=ntpath)
            self.assertIn("relative path 'rel.tmp' resolves against the real working directory", str(ctx_rel.exception))
            with self.assertRaises(UnsupportedCallError) as ctx_abs:
                reject_outside_root(r"C:\outside.tmp", r"Z:\__blackoutpy__\root", path_mod=ntpath)
            self.assertIn("write access outside the virtual root is not allowed", str(ctx_abs.exception))
            with self.assertRaises(UnsupportedCallError) as ctx_rooted:
                reject_outside_root(r"\outside.tmp", r"Z:\__blackoutpy__\root", path_mod=ntpath)
            self.assertIn("write access outside the virtual root is not allowed", str(ctx_rooted.exception))

        # Absolute POSIX path keeps existing message.
        with self.assertRaises(UnsupportedCallError) as ctx_posix_abs:
            reject_outside_root("/tmp/outside.tmp", "/__blackoutpy__/root", path_mod=posixpath)
        self.assertIn("write access outside the virtual root is not allowed", str(ctx_posix_abs.exception))

        # Also check hostile/relative_path_write.py produces the full exact message through CLI.
        rc_rel, combined_rel = _run_case_in_process(HOSTILE_DIR / "relative_path_write.py")
        self.assertEqual(rc_rel, 2)
        self.assertIn(
            "relative path 'rel_state.tmp' resolves against the real working directory, "
            "outside the virtual root; build paths from the path argument that save() receives",
            combined_rel,
        )

        # Allowed twin building its temp path from the path argument reaches a verdict.
        from blackoutpy import check_saver
        import json

        def save_twin(path, value):
            dirpath = os.path.dirname(path)
            tmp = os.path.join(dirpath, "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(json.dumps(value).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        def load_twin(path):
            with open(path, "rb") as fh:
                return json.loads(fh.read().decode("utf-8"))

        rep = check_saver(save_twin, load_twin, {"a": 1}, {"a": 2})
        self.assertEqual(rep.exit_code, 0)


if __name__ == "__main__":
    unittest.main()
