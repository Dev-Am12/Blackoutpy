"""Tests for tools/claim_check.py and known-bad controls for each claim check."""

import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tools import claim_check


REPO_ROOT = Path(__file__).resolve().parent.parent


def _copy_doc_tree(tmp_root):
    """Copy minimal docs, hostile/, evidence/, and tests/golden_verdicts.json into tmp_root."""
    for rel in claim_check.PATH_CHECK_DOCS + ("tests/golden_verdicts.json",):
        dst = tmp_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, dst)
    shutil.copytree(REPO_ROOT / "hostile", tmp_root / "hostile")
    for ev in (REPO_ROOT / "evidence").glob("*.json"):
        shutil.copy2(ev, tmp_root / "evidence" / ev.name)


class ClaimCheckTests(unittest.TestCase):
    """Verify claim_check passes on this repository and fails cleanly on tampered copies."""

    def test_cli_passes_on_repository(self):
        """Running claim_check.main on the repository exits 0 with one line per check."""
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc = claim_check.main([])
        out = stdout_buf.getvalue()
        err = stderr_buf.getvalue()
        self.assertEqual(rc, 0, msg=out + "\n" + err)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 6, msg=out)

    def test_control_wrong_exit_number_fails_only_check_a(self):
        """Tampering an exit code in README.md fails check (a) and leaves others passing."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_doc_tree(root)
            readme = root / "README.md"
            text = readme.read_text(encoding="utf-8")
            tampered = text.replace(
                "$ python -m blackoutpy demo   # exit 0",
                "$ python -m blackoutpy demo   # exit 2",
                1,
            )
            self.assertNotEqual(tampered, text)
            readme.write_text(tampered, encoding="utf-8", newline="\n")
            results = claim_check.run_checks(root, run_cwd=REPO_ROOT)
            failed = [cid for cid, ok, _ in results if not ok]
            self.assertEqual(failed, ["a"], msg=results)

    def test_control_missing_backticked_path_fails_only_check_b(self):
        """Adding a missing backticked path in docs/MODEL.md fails only check (b)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_doc_tree(root)
            model_doc = root / "docs" / "MODEL.md"
            model_doc.write_text(
                model_doc.read_text(encoding="utf-8") + "\nSee `blackoutpy/missing_xyz.py`.\n",
                encoding="utf-8",
                newline="\n",
            )
            ok, msg = claim_check.check_backticked_paths(root)
            self.assertFalse(ok)
            self.assertIn("blackoutpy/missing_xyz.py", msg)
            results = claim_check.run_checks(root, run_cwd=REPO_ROOT, skip_commands=True)
            failed = [cid for cid, passed, _ in results if not passed]
            self.assertEqual(failed, ["b"], msg=results)

    def test_control_changed_evidence_number_fails_only_check_c(self):
        """Changing a number in README conformance and verification tables fails only check (c)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_doc_tree(root)
            readme = root / "README.md"
            orig = readme.read_text(encoding="utf-8")
            # Conformance table mismatch
            readme.write_text(orig.replace("| 98271 |", "| 98270 |", 1), encoding="utf-8", newline="\n")
            results = claim_check.run_checks(root, run_cwd=REPO_ROOT, skip_commands=True)
            failed = [cid for cid, passed, _ in results if not passed]
            self.assertEqual(failed, ["c"], msg=results)
            # Verification table mismatch
            readme.write_text(
                orig.replace("--programs 5000", "--programs 4999", 1),
                encoding="utf-8",
                newline="\n",
            )
            ok, msg = claim_check.check_evidence_numbers(root)
            self.assertFalse(ok)
            self.assertIn("4999", msg)

    def test_control_removed_hostile_row_fails_only_check_e(self):
        """Removing a hostile row from README.md fails only check (e)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_doc_tree(root)
            readme = root / "README.md"
            lines = readme.read_text(encoding="utf-8").splitlines()
            kept = [ln for ln in lines if "`zero_byte_writes.py`" not in ln]
            self.assertEqual(len(kept), len(lines) - 1)
            readme.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
            results = claim_check.run_checks(root, run_cwd=REPO_ROOT, skip_commands=True)
            failed = [cid for cid, passed, _ in results if not passed]
            self.assertEqual(failed, ["e"], msg=results)
            msg = next(m for cid, _, m in results if cid == "e")
            self.assertIn("zero_byte_writes.py", msg)

    def test_control_stray_private_reference_fails_only_check_f(self):
        """A text file containing a forbidden planning name fails only check (f)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_doc_tree(root)
            leak = root / "stray_note.md"
            leak.write_text(f"see {claim_check.FORBIDDEN_SUBSTRINGS[0]}\n", encoding="utf-8", newline="\n")
            results = claim_check.run_checks(root, run_cwd=REPO_ROOT, skip_commands=True)
            failed = [cid for cid, passed, _ in results if not passed]
            self.assertEqual(failed, ["f"], msg=results)

    def test_no_documented_command_runs_twice(self):
        """Repeated claim_check and doc command checks execute each command line only once."""
        expected_rc = {}
        for rel in claim_check.COMMAND_CHECK_DOCS:
            for ctx, info, lines in claim_check.parse_blocks((REPO_ROOT / rel).read_text(encoding="utf-8")):
                if info != "text":
                    continue
                for line in lines:
                    match = claim_check.CMD_RE.match(line)
                    if match:
                        argv = claim_check.to_argv(match.group(1), "powershell" in ctx)
                        expected_rc[claim_check.cache_key(argv, REPO_ROOT)] = int(match.group(2))

        seen = []

        def _fake_run_cmd(argv, cwd=REPO_ROOT):
            key = claim_check.cache_key(argv, cwd=cwd)
            seen.append(key)
            stdout = b"corpus: 9 of 9 match the golden verdicts\n" if "corpus" in argv else b""
            return subprocess.CompletedProcess(argv, expected_rc.get(key, 0), stdout=stdout, stderr=b"")

        with mock.patch.dict(claim_check.SHARED_CMD_CACHE, {}, clear=True):
            with mock.patch.object(claim_check, "run_cmd", side_effect=_fake_run_cmd):
                r1 = claim_check.run_checks(REPO_ROOT, run_cwd=REPO_ROOT)
                r2 = claim_check.run_checks(REPO_ROOT, run_cwd=REPO_ROOT)
                ok_a, msg_a = claim_check.check_documented_commands(REPO_ROOT, None, cwd=REPO_ROOT)
        self.assertTrue(all(ok for _, ok, _ in r1), msg=r1)
        self.assertTrue(all(ok for _, ok, _ in r2), msg=r2)
        self.assertTrue(ok_a, msg=msg_a)
        self.assertGreaterEqual(len(seen), 18, msg="expected all unique documented commands to run")
        self.assertEqual(len(seen), len(set(seen)), msg=f"duplicate command executions: {len(seen) - len(set(seen))}")


if __name__ == "__main__":
    unittest.main()
