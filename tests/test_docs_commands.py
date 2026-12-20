"""Verify commands, demo snippet, hygiene, and line length in README.md and JUDGES.md."""

from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
README_PATH = REPO_ROOT / "README.md"
JUDGES_PATH = REPO_ROOT / "JUDGES.md"

_FORBIDDEN_SUBSTRINGS = ("PLAN.md", "CONTEXT_PACK.md", "STARTER_PROMPTS.md", "Draft 3")
_CMD_RE = re.compile(r"^\$ (.+?)\s+# exit (\d+)$")
_DECISION_REF_RE = re.compile(r"\b[Dd]-(\d{2})\b")


def _decision_headings(decisions_path=REPO_ROOT / "DECISIONS.md"):
    """Return set of normalized decision ids (e.g. 'D-01') with headings in DECISIONS.md."""
    text = Path(decisions_path).read_text(encoding="utf-8")
    return {f"D-{m.group(1)}" for m in re.finditer(r"(?m)^## D-(\d{2}):", text)}


def _missing_decision_refs(markdown_text, valid_ids):
    """Return sorted D-NN references in markdown_text missing from valid_ids."""
    found = {f"D-{m.group(1)}" for m in _DECISION_REF_RE.finditer(markdown_text)}
    return sorted(found - valid_ids)


def _check_doc_command_line(line, is_ps, cmd_cache):
    """Run one '$ ... # exit N' line and return (ran, mismatch_msg_or_None)."""
    match = _CMD_RE.match(line)
    if not match:
        return False, None
    cmd_text, expected_str = match.group(1), match.group(2)
    expected = int(expected_str)
    argv = _to_argv(cmd_text, is_ps)
    if argv[1:4] == ["-m", "unittest", "discover"]:
        if expected != 0:
            return True, f"expected exit 0 for unittest line, got {expected}"
        return True, None
    if "--materialize" in argv:
        idx = argv.index("--materialize")
        with tempfile.TemporaryDirectory() as tmp_mat:
            run_argv = list(argv)
            run_argv[idx + 1] = str(Path(tmp_mat) / "out")
            proc = _run_cmd(run_argv)
    else:
        key = tuple(argv)
        if key not in cmd_cache:
            cmd_cache[key] = _run_cmd(argv)
        proc = cmd_cache[key]
    if proc.returncode != expected:
        return True, (
            f"expected exit {expected}, got {proc.returncode} for {cmd_text!r}\n"
            f"stdout: {proc.stdout.decode('utf-8', 'replace')}\n"
            f"stderr: {proc.stderr.decode('utf-8', 'replace')}"
        )
    return True, None

_POWERSHELL_EQUIVALENTS = {
    "python -m blackoutpy demo": ["-m", "blackoutpy", "demo"],
    "python -m blackoutpy corpus": ["-m", "blackoutpy", "corpus"],
    (
        "python -m blackoutpy check examples/gallery.py:s1_save load "
        """--old '{\\"a\\": 1}' --new '{\\"a\\": 2}'"""
    ): [
        "-m", "blackoutpy", "check", "examples/gallery.py:s1_save", "load",
        "--old", '{"a": 1}', "--new", '{"a": 2}',
    ],
    (
        "python -m blackoutpy check examples/gallery.py:s5_save load "
        """--old '{\\"a\\": 1}' --new '{\\"a\\": 2}'"""
    ): [
        "-m", "blackoutpy", "check", "examples/gallery.py:s5_save", "load",
        "--old", '{"a": 1}', "--new", '{"a": 2}',
    ],
    "python -m unittest discover -s tests": ["-m", "unittest", "discover", "-s", "tests"],
}


def _parse_blocks(markdown_text):
    """Return list of (prev_heading_or_label, info_string, lines) for fenced blocks."""
    blocks = []
    lines = markdown_text.splitlines()
    in_fence = False
    info = ""
    context = ""
    current = []
    for idx, line in enumerate(lines):
        if not in_fence:
            if line.startswith("```"):
                in_fence = True
                info = line[3:].strip()
                context = "\n".join(lines[max(0, idx - 3) : idx]).lower()
                current = []
        else:
            if line.strip() == "```":
                blocks.append((context, info, current))
                in_fence = False
            else:
                current.append(line)
    return blocks


def _check_prose_rules(text):
    """Check forbidden strings, 120-char line limit outside fences, and stray '$ ' lines."""
    errors = []
    for token in _FORBIDDEN_SUBSTRINGS:
        if token in text:
            errors.append(f"forbidden reference {token!r}")
    in_fence = False
    info = ""
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not in_fence and line.startswith("```"):
            in_fence = True
            info = line[3:].strip()
            continue
        if in_fence and line.strip() == "```":
            in_fence = False
            info = ""
            continue
        if not in_fence and len(line) > 120:
            errors.append(f"line {lineno} exceeds 120 chars ({len(line)})")
        if line.startswith("$ ") and not (in_fence and info == "text"):
            errors.append(f"line {lineno} starts with '$ ' outside a ```text block")
    return errors


def _extract_section_blocks(markdown_text, heading):
    """Return fenced ```text blocks inside the given '## heading' section."""
    parts = re.split(r"(?m)^## ", markdown_text)
    for part in parts[1:]:
        title, _, body = part.partition("\n")
        if title.strip() == heading:
            return [lines for _, info, lines in _parse_blocks(body) if info == "text"]
    return []


def _to_argv(cmd_text, is_powershell):
    """Convert a documented command line into a subprocess argument list."""
    if is_powershell:
        if cmd_text not in _POWERSHELL_EQUIVALENTS:
            raise AssertionError(f"unmapped PowerShell command in docs: {cmd_text!r}")
        return [sys.executable, *_POWERSHELL_EQUIVALENTS[cmd_text]]
    tokens = shlex.split(cmd_text, posix=True)
    if tokens and tokens[0] == "python":
        tokens[0] = sys.executable
    return tokens


_REPO_PREFIXES = (
    "blackoutpy/", "tools/", "examples/", "tests/", "docs/", "hostile/", "evidence/",
)
_BACKTICK_RE = re.compile(r"`([^`\n]+)`")


def _missing_repo_paths(markdown_text, repo_root=REPO_ROOT):
    """Return sorted backticked repo-prefixed paths that do not exist under repo_root."""
    missing = set()
    for token in _BACKTICK_RE.findall(markdown_text):
        candidate = token.strip().split(":", 1)[0]
        if not candidate.startswith(_REPO_PREFIXES):
            continue
        if any(ch in candidate for ch in ("*", "<", ">", " ")):
            continue
        if not (repo_root / candidate).exists():
            missing.add(candidate)
    return sorted(missing)


def _run_cmd(argv):
    return subprocess.run(
        argv,
        cwd=str(REPO_ROOT),
        capture_output=True,
        timeout=120,
        check=False,
    )


class DocsCommandsTests(unittest.TestCase):
    """Verify README.md and JUDGES.md commands, output snippet, and prose rules."""

    def test_docs_exist_and_follow_prose_rules(self):
        """Ensure README.md and JUDGES.md exist, stay <=120 chars/line, and leak no private files."""
        self.assertTrue(README_PATH.is_file(), msg="README.md missing")
        self.assertTrue(JUDGES_PATH.is_file(), msg="JUDGES.md missing")
        for path in (README_PATH, JUDGES_PATH):
            with self.subTest(doc=path.name):
                errors = _check_prose_rules(path.read_text(encoding="utf-8"))
                self.assertEqual(errors, [], msg=f"{path.name}: {errors}")

    def test_readme_run_it_matches_real_demo(self):
        """Ensure README 'Run it' output snippet matches real demo title and five saver rows."""
        readme = README_PATH.read_text(encoding="utf-8")
        blocks = _extract_section_blocks(readme, "Run it")
        self.assertGreaterEqual(len(blocks), 2, msg="expected command and output text blocks in Run it")
        shown = [line for line in blocks[1] if line.strip()]
        proc = _run_cmd([sys.executable, "-m", "blackoutpy", "demo"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", "replace"))
        actual_all = proc.stdout.decode("utf-8", "replace").splitlines()
        actual = [line for line in actual_all[:9] if line.strip()]
        self.assertGreaterEqual(len(actual), 7)
        self.assertEqual(shown[:7], actual[:7])

    def test_all_documented_commands_match_exit_codes(self):
        """Run every '$ ... # exit N' line in README.md and JUDGES.md (except nested unittest)."""
        seen_unittest = False
        ran_count = 0
        cmd_cache = {}
        for path in (README_PATH, JUDGES_PATH):
            text = path.read_text(encoding="utf-8")
            for context, info, lines in _parse_blocks(text):
                if info != "text":
                    continue
                is_ps = "powershell" in context
                for line in lines:
                    match = _CMD_RE.match(line)
                    if not match:
                        continue
                    cmd_text = match.group(1)
                    argv = _to_argv(cmd_text, is_ps)
                    if argv[1:4] == ["-m", "unittest", "discover"]:
                        seen_unittest = True
                    with self.subTest(doc=path.name, ps=is_ps, cmd=cmd_text):
                        _ran, mismatch = _check_doc_command_line(line, is_ps, cmd_cache)
                        self.assertIsNone(mismatch, msg=mismatch or "")
                        if argv[1:4] != ["-m", "unittest", "discover"]:
                            ran_count += 1
        self.assertTrue(seen_unittest, msg="expected python -m unittest discover -s tests line")
        self.assertGreaterEqual(ran_count, 5)

    def test_documented_file_form_runs_with_temp_json(self):
        """Both README.md and JUDGES.md document --old-file/--new-file and the command runs."""
        target = "python -m blackoutpy check examples/gallery.py:s1_save load --old-file old.json --new-file new.json"
        for path in (README_PATH, JUDGES_PATH):
            with self.subTest(doc=path.name):
                self.assertIn(target, path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            old_p = Path(tmp) / "old.json"
            new_p = Path(tmp) / "new.json"
            old_p.write_text('{"a": 1}', encoding="utf-8", newline="\n")
            new_p.write_text('{"a": 2}', encoding="utf-8", newline="\n")
            proc = _run_cmd([
                sys.executable, "-m", "blackoutpy", "check",
                "examples/gallery.py:s1_save", "load",
                "--old-file", str(old_p), "--new-file", str(new_p),
            ])
            self.assertEqual(proc.returncode, 1, msg=proc.stderr.decode("utf-8", "replace"))
            self.assertIn("ATOMICITY   UNSAFE", proc.stdout.decode("utf-8", "replace"))

    def test_documented_replay_command_reproduces_live_token(self):
        """Both README.md and JUDGES.md document replay, and it reproduces a live S1 token."""
        target = (
            "python -m blackoutpy replay <token> examples/gallery.py:s1_save load "
            """--old '{"a": 1}' --new '{"a": 2}'"""
        )
        for path in (README_PATH, JUDGES_PATH):
            with self.subTest(doc=path.name):
                self.assertIn(target, path.read_text(encoding="utf-8"))
        chk = _run_cmd([
            sys.executable, "-m", "blackoutpy", "check",
            "examples/gallery.py:s1_save", "load",
            "--old", '{"a": 1}', "--new", '{"a": 2}',
        ])
        self.assertEqual(chk.returncode, 1)
        tok = next(
            ln.split("replay token: ", 1)[1]
            for ln in chk.stdout.decode("utf-8", "replace").splitlines()
            if ln.startswith("replay token: ")
        )
        rep = _run_cmd([
            sys.executable, "-m", "blackoutpy", "replay", tok,
            "examples/gallery.py:s1_save", "load",
            "--old", '{"a": 1}', "--new", '{"a": 2}',
        ])
        self.assertEqual(rep.returncode, 1, msg=rep.stderr.decode("utf-8", "replace"))
        self.assertIn(f"replay:     reproduced token {tok[:20]}...", rep.stdout.decode("utf-8", "replace"))

    def test_readme_has_no_stale_not_injected_yet_claim(self):
        """README.md must not claim fsync failure is 'not injected yet'."""
        text = README_PATH.read_text(encoding="utf-8")
        self.assertNotIn("not injected yet", text.lower())

    def test_readme_backticked_repo_paths_exist_and_control(self):
        """Every backticked repo path in README.md exists; a fake path fails the check."""
        readme_text = README_PATH.read_text(encoding="utf-8")
        self.assertEqual(_missing_repo_paths(readme_text), [])

        with tempfile.TemporaryDirectory() as tmp:
            fake_readme = Path(tmp) / "README.md"
            fake_readme.write_text(
                "See `blackoutpy/does_not_exist_xyz.py` for details.\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(
                _missing_repo_paths(fake_readme.read_text(encoding="utf-8")),
                ["blackoutpy/does_not_exist_xyz.py"],
            )

    def test_judges_wrong_exit_code_control_and_innovation_commands(self):
        """JUDGES.md lists --barriers, --fsync-fail, and --torn; a wrong exit number fails."""
        judges_text = JUDGES_PATH.read_text(encoding="utf-8")
        for flag in ("--barriers", "--fsync-fail each", "--torn"):
            self.assertIn(flag, judges_text)
        lines = judges_text.splitlines()
        self.assertLess(len(lines), 90, msg=f"JUDGES.md has {len(lines)} lines (must be < 90)")
        too_long = [
            (i + 1, len(ln)) for i, ln in enumerate(lines) if len(ln) >= 120
        ]
        self.assertEqual(too_long, [], msg=f"JUDGES.md lines >= 120 chars: {too_long}")
        tampered = judges_text.replace(
            "$ python -m blackoutpy demo   # exit 0",
            "$ python -m blackoutpy demo   # exit 2",
            1,
        )
        self.assertNotEqual(tampered, judges_text)
        with tempfile.TemporaryDirectory() as tmp:
            copy_p = Path(tmp) / "JUDGES.md"
            copy_p.write_text(tampered, encoding="utf-8", newline="\n")
            mismatch = None
            for context, info, block_lines in _parse_blocks(copy_p.read_text(encoding="utf-8")):
                if info != "text" or "powershell" in context:
                    continue
                for line in block_lines:
                    if "demo   # exit 2" in line:
                        _ran, mismatch = _check_doc_command_line(line, False, {})
                        break
                if mismatch is not None:
                    break
            self.assertIsNotNone(mismatch)
            self.assertIn("expected exit 2, got 0", mismatch)

    def test_all_decision_links_resolve_in_decisions_md(self):
        """Every D-NN reference in README.md and JUDGES.md resolves to a heading in DECISIONS.md."""
        valid = _decision_headings()
        for path in (README_PATH, JUDGES_PATH):
            with self.subTest(doc=path.name):
                self.assertEqual(_missing_decision_refs(path.read_text(encoding="utf-8"), valid), [])
        # Control: nonexistent D-99 fails.
        self.assertEqual(_missing_decision_refs("See [DECISIONS.md#d-99](DECISIONS.md#d-99)", valid), ["D-99"])


if __name__ == "__main__":
    unittest.main()
