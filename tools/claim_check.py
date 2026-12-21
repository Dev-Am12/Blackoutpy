"""Verify documented commands, paths, evidence numbers, corpus, hostile table, and stray files."""

import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import gen_readme_tables  # noqa: E402

FORBIDDEN_SUBSTRINGS = ("PLAN.md", "CONTEXT_PACK.md", "STARTER_PROMPTS.md", "Draft 3")
CMD_RE = re.compile(r"^\$ (.+?)\s+# exit (\d+)$")
BACKTICK_RE = re.compile(r"`([^`\n]+)`")
REPO_PREFIXES = ("blackoutpy/", "tools/", "examples/", "tests/", "docs/", "hostile/", "evidence/")
PATH_CHECK_DOCS = (
    "README.md", "JUDGES.md", "DECISIONS.md", "docs/MODEL.md", "docs/ARCHITECTURE.md",
    "docs/LIMITS.md", "docs/VERIFICATION.md", "evidence/README.md",
)
COMMAND_CHECK_DOCS = ("README.md", "JUDGES.md")
BINARY_SUFFIXES = frozenset((".png", ".mp4", ".gif", ".jpg", ".jpeg", ".ico"))
SKIP_WALK_DIRS = frozenset((".git", ".venv", "__pycache__", "scratch"))
SHARED_CMD_CACHE = {}

_S1_PS = "python -m blackoutpy check examples/gallery.py:s1_save load --old '{\\\"a\\\": 1}' --new '{\\\"a\\\": 2}'"
_S5_PS = "python -m blackoutpy check examples/gallery.py:s5_save load --old '{\\\"a\\\": 1}' --new '{\\\"a\\\": 2}'"
POWERSHELL_EQUIVALENTS = {
    "python -m blackoutpy demo": ["-m", "blackoutpy", "demo"],
    "python -m blackoutpy corpus": ["-m", "blackoutpy", "corpus"],
    _S1_PS: ["-m", "blackoutpy", "check", "examples/gallery.py:s1_save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}'],
    _S5_PS: ["-m", "blackoutpy", "check", "examples/gallery.py:s5_save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}'],
    "python -m unittest discover -s tests": ["-m", "unittest", "discover", "-s", "tests"],
}


def parse_blocks(markdown_text):
    """Return list of (context, info_string, lines) for fenced blocks."""
    blocks, lines = [], markdown_text.splitlines()
    in_fence, info, context, current = False, "", "", []
    for idx, line in enumerate(lines):
        if not in_fence and line.startswith("```"):
            in_fence, info = True, line[3:].strip()
            context = "\n".join(lines[max(0, idx - 3) : idx]).lower()
            current = []
        elif in_fence and line.strip() == "```":
            blocks.append((context, info, current))
            in_fence = False
        elif in_fence:
            current.append(line)
    return blocks


def to_argv(cmd_text, is_powershell):
    """Convert a documented command line into a subprocess argument list."""
    if is_powershell:
        if cmd_text not in POWERSHELL_EQUIVALENTS:
            raise AssertionError(f"unmapped PowerShell command in docs: {cmd_text!r}")
        return [sys.executable, *POWERSHELL_EQUIVALENTS[cmd_text]]
    tokens = shlex.split(cmd_text, posix=True)
    if tokens and tokens[0] == "python":
        tokens[0] = sys.executable
    return tokens


def run_cmd(argv, cwd=REPO_ROOT):
    """Run one documented command subprocess with a 120-second timeout."""
    return subprocess.run(argv, cwd=str(cwd), capture_output=True, timeout=120, check=False)


def cache_key(argv, cwd=REPO_ROOT):
    """Return a stable cache key for argv and cwd, normalizing --materialize paths."""
    normalized = list(argv)
    if "--materialize" in normalized:
        idx = normalized.index("--materialize")
        if idx + 1 < len(normalized):
            normalized[idx + 1] = "<materialize>"
    return (str(cwd), tuple(normalized))


def run_cmd_cached(argv, cmd_cache=None, cwd=REPO_ROOT):
    """Run argv once per normalized cache key and return its CompletedProcess."""
    cache = SHARED_CMD_CACHE if cmd_cache is None else cmd_cache
    key = cache_key(argv, cwd=cwd)
    if key in cache:
        return cache[key]
    if "--materialize" in argv:
        idx = argv.index("--materialize")
        with tempfile.TemporaryDirectory() as tmp_mat:
            run_argv = list(argv)
            if idx + 1 < len(run_argv):
                run_argv[idx + 1] = str(Path(tmp_mat) / "out")
            proc = run_cmd(run_argv, cwd=cwd)
    else:
        proc = run_cmd(argv, cwd=cwd)
    cache[key] = proc
    return proc


def check_doc_command_line(line, is_ps, cmd_cache=None, cwd=REPO_ROOT):
    """Run one '$ ... # exit N' line and return (ran, mismatch_msg_or_None)."""
    match = CMD_RE.match(line)
    if not match:
        return False, None
    cmd_text, expected = match.group(1), int(match.group(2))
    argv = to_argv(cmd_text, is_ps)
    if argv[1:4] == ["-m", "unittest", "discover"]:
        return True, (None if expected == 0 else f"expected exit 0 for unittest line, got {expected}")
    proc = run_cmd_cached(argv, cmd_cache=cmd_cache, cwd=cwd)
    if proc.returncode != expected:
        return True, (
            f"expected exit {expected}, got {proc.returncode} for {cmd_text!r}\n"
            f"stdout: {proc.stdout.decode('utf-8', 'replace')}\n"
            f"stderr: {proc.stderr.decode('utf-8', 'replace')}"
        )
    return True, None


def missing_repo_paths(markdown_text, repo_root=REPO_ROOT):
    """Return sorted backticked repo-prefixed paths missing under repo_root."""
    missing = set()
    for token in BACKTICK_RE.findall(markdown_text):
        candidate = token.strip().split(":", 1)[0]
        if not candidate.startswith(REPO_PREFIXES) or any(ch in candidate for ch in ("*", "<", ">", " ")):
            continue
        if not (Path(repo_root) / candidate).exists():
            missing.add(candidate)
    return sorted(missing)


def check_documented_commands(docs_root, cmd_cache=None, cwd=None):
    """Check (a): every '$ ... # exit N' command in README.md and JUDGES.md."""
    run_dir, checked = REPO_ROOT if cwd is None else Path(cwd), 0
    cache = SHARED_CMD_CACHE if cmd_cache is None else cmd_cache
    for rel in COMMAND_CHECK_DOCS:
        text = (Path(docs_root) / rel).read_text(encoding="utf-8")
        for context, info, lines in parse_blocks(text):
            if info != "text":
                continue
            for line in lines:
                ran, mismatch = check_doc_command_line(line, "powershell" in context, cache, cwd=run_dir)
                if mismatch is not None:
                    return False, f"{rel}: {mismatch.splitlines()[0]}"
                checked += int(ran)
    return True, f"{checked} documented command lines matched stated exit codes"


def check_backticked_paths(docs_root, exists_root=None):
    """Check (b): every backticked repo path in the four key docs exists."""
    base, target, missing = Path(docs_root), Path(docs_root if exists_root is None else exists_root), []
    for rel in PATH_CHECK_DOCS:
        text = (base / rel).read_text(encoding="utf-8")
        missing.extend(f"{rel}: {item}" for item in missing_repo_paths(text, target))
    if missing:
        return False, "missing paths: " + ", ".join(missing)
    return True, f"all backticked paths exist in {len(PATH_CHECK_DOCS)} docs"


def _check_conformance_rows(readme_text, root):
    parts = gen_readme_tables._split_markers(
        readme_text, gen_readme_tables.CONF_BEGIN_MARKER, gen_readme_tables.CONF_END_MARKER
    )
    if parts is None:
        return ["missing conformance-table markers in README.md"]
    errors, seen = [], set()
    for line in parts[1].splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        plat = cells[0].strip("`")
        seen.add(plat)
        ev_path = root / "evidence" / f"conformance_full_{plat}.json"
        if not ev_path.is_file():
            errors.append(f"missing {ev_path.name}")
            continue
        data = json.loads(ev_path.read_text(encoding="utf-8"))
        expected = [
            str(data["programs"]), str(data["outcomes_compared"]),
            str(sum(data.get("known_divergences", {}).values())),
            str(len(data.get("unexpected_divergences", ()))),
        ]
        if cells[1:5] != expected:
            errors.append(f"conformance row {plat}: table {cells[1:5]} != evidence {expected}")
    for ev_file in sorted((root / "evidence").glob("conformance_full_*.json")):
        plat = ev_file.stem.removeprefix("conformance_full_")
        if plat not in seen:
            errors.append(f"missing conformance row for {plat}")
    return errors


def _check_verification_rows(readme_text, root):
    parts = re.split(r"(?m)^## ", readme_text)
    body = next((p.partition("\n")[2] for p in parts[1:] if p.partition("\n")[0].strip() == "Verification"), "")
    body = body.split(gen_readme_tables.CONF_BEGIN_MARKER, 1)[0]
    errors = []
    for line in body.splitlines():
        if not line.startswith("| ") or line.startswith(("| --- ", "| claim ")):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != 3:
            errors.append(f"verification row has {len(cells)} columns: {line}")
            continue
        claim, cmd, ev_rel = cells[0], cells[1], cells[2].strip("`")
        if not ev_rel.endswith(".json"):
            continue
        ev_path = root / ev_rel
        if not ev_path.is_file():
            errors.append(f"verification row missing {ev_rel}")
            continue
        data = json.loads(ev_path.read_text(encoding="utf-8"))
        m_prog = re.search(r"--programs\s+(\d+)", cmd)
        if m_prog and int(m_prog.group(1)) != data["programs"]:
            errors.append(f"{claim}: table --programs {m_prog.group(1)} != {ev_rel} {data['programs']}")
        m_sav = re.search(r"S1 to S(\d+)", claim)
        if m_sav and int(m_sav.group(1)) != len(data["savers"]):
            errors.append(f"{claim}: table S1..S{m_sav.group(1)} != {ev_rel} {len(data['savers'])}")
        if ev_rel == "evidence/ref_diff_full.json" and data.get("differences") != 0:
            errors.append(f"{ev_rel}: differences={data.get('differences')}")
    return errors


def _check_blind_sets(readme_text, root):
    parts = gen_readme_tables._split_markers(
        readme_text, gen_readme_tables.BLIND_BEGIN_MARKER, gen_readme_tables.BLIND_END_MARKER
    )
    if parts is None:
        return ["missing blind-sets-table markers in README.md"]
    errors = []
    ev_dir = root / "evidence"
    for fname in ("blind_sets.json", "blind_sets_torn.json"):
        ev_path = ev_dir / fname
        if not ev_path.is_file():
            errors.append(f"missing evidence/{fname}")
            continue
        data = json.loads(ev_path.read_text(encoding="utf-8"))
        summary = data.get("summary", {})
        if summary.get("disagreements", 0) != 0:
            errors.append(f"evidence/{fname}: disagreements={summary.get('disagreements')}")
        if summary.get("refused", 0) != 0:
            errors.append(f"evidence/{fname}: refused={summary.get('refused')}")
    if errors:
        return errors
    expected = "\n" + gen_readme_tables.render_blind_table(ev_dir) + "\n"
    if parts[1] != expected:
        return ["README blind-sets table does not match evidence/blind_sets*.json"]
    return []


def check_evidence_numbers(repo_root):
    """Check (c): numbers in Verification, conformance, and blind-sets tables match evidence JSON."""
    root = Path(repo_root)
    readme_text = (root / "README.md").read_text(encoding="utf-8")
    errors = (
        _check_conformance_rows(readme_text, root)
        + _check_verification_rows(readme_text, root)
        + _check_blind_sets(readme_text, root)
    )
    return (False, "; ".join(errors)) if errors else (True, "verification and conformance numbers match evidence JSON")


def check_corpus_verdicts(cmd_cache=None, cwd=REPO_ROOT):
    """Check (d): 'python -m blackoutpy corpus' exits 0 and reports '9 of 9'."""
    argv = [sys.executable, "-m", "blackoutpy", "corpus"]
    proc = run_cmd_cached(argv, cmd_cache=cmd_cache, cwd=cwd)
    out = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0 or not re.search(r"corpus:\s*9 of 9\b", out):
        return False, f"corpus failed (exit {proc.returncode})"
    return True, "corpus reported 9 of 9 match the golden verdicts"


def check_hostile_table(repo_root):
    """Check (e): README hostile table names every file in hostile/ and is current."""
    root, readme_path, hostile_dir = Path(repo_root), Path(repo_root) / "README.md", Path(repo_root) / "hostile"
    parts = gen_readme_tables._split_markers(readme_path.read_text(encoding="utf-8"))
    if parts is None:
        return False, "missing hostile-table markers in README.md"
    missing = [p.name for p in sorted(hostile_dir.glob("*.py")) if f"`{p.name}`" not in parts[1]]
    if missing:
        return False, "missing hostile rows: " + ", ".join(missing)
    rc, msg = gen_readme_tables.check_readme(readme_path, hostile_dir)
    return (rc == 0, "README hostile table covers every file in hostile/" if rc == 0 else msg)


def _iter_repo_files(root):
    if (root / ".git").exists():
        return [ln for ln in subprocess.check_output(["git", "ls-files"], cwd=str(root), text=True).splitlines() if ln]
    return [
        p.relative_to(root).as_posix()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not any(part in SKIP_WALK_DIRS for part in p.relative_to(root).parts)
    ]


def check_stray_artifacts(repo_root):
    """Check (f): no tracked filename or text mentions a private planning file."""
    root, self_path, hits = Path(repo_root), Path(__file__).resolve(), []
    for rel in _iter_repo_files(root):
        path = root / rel
        if not path.is_file():
            continue
        hits.extend(f"{rel} (filename: {tok})" for tok in FORBIDDEN_SUBSTRINGS if tok in rel)
        if path.resolve() == self_path or path.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits.extend(f"{rel} ({tok})" for tok in FORBIDDEN_SUBSTRINGS if tok in text)
    return (False, "stray private references: " + ", ".join(hits)) if hits else (
        True, "no tracked file name or text mentions a private planning file"
    )


def run_checks(docs_root=REPO_ROOT, *, run_cwd=None, skip_commands=False, cmd_cache=None):
    """Run all six checks and return list of (check_id, ok, message)."""
    cache = SHARED_CMD_CACHE if cmd_cache is None else cmd_cache
    cwd = Path(docs_root if run_cwd is None else run_cwd)
    res_a = (True, "skipped command execution") if skip_commands else check_documented_commands(docs_root, cache, cwd)
    res_d = (True, "skipped corpus execution") if skip_commands else check_corpus_verdicts(cache, cwd)
    return [
        ("a", *res_a), ("b", *check_backticked_paths(docs_root, exists_root=cwd)),
        ("c", *check_evidence_numbers(docs_root)), ("d", *res_d),
        ("e", *check_hostile_table(docs_root)), ("f", *check_stray_artifacts(docs_root)),
    ]


def main(argv=None, *, cmd_cache=None):
    """CLI entrypoint for tools/claim_check.py."""
    if argv:
        sys.stderr.write("usage: python tools/claim_check.py\n")
        return 2
    results = run_checks(REPO_ROOT, cmd_cache=cmd_cache)
    for cid, ok, msg in results:
        sys.stdout.write(f"{'PASS' if ok else 'FAIL'} ({cid}) {msg}\n")
    return 1 if any(not ok for _, ok, _ in results) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
