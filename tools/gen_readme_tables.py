"""Generate or check the README.md edge-case table derived from hostile/*.py."""

import argparse
import ast
import json
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_README = REPO_ROOT / "README.md"
DEFAULT_HOSTILE_DIR = REPO_ROOT / "hostile"
DEFAULT_EVIDENCE_DIR = REPO_ROOT / "evidence"
DEFAULT_GOLDEN = REPO_ROOT / "tests" / "golden_verdicts.json"

BEGIN_MARKER = "<!-- BEGIN hostile-table -->"
END_MARKER = "<!-- END hostile-table -->"
CONF_BEGIN_MARKER = "<!-- BEGIN conformance-table -->"
CONF_END_MARKER = "<!-- END conformance-table -->"
CONTRAST_BEGIN_MARKER = "<!-- BEGIN contrast-table -->"
CONTRAST_END_MARKER = "<!-- END contrast-table -->"
GALLERY_BEGIN_MARKER = "<!-- BEGIN gallery-table -->"
GALLERY_END_MARKER = "<!-- END gallery-table -->"
STATS_BEGIN_MARKER = "<!-- BEGIN stats-block -->"
STATS_END_MARKER = "<!-- END stats-block -->"
BLIND_BEGIN_MARKER = "<!-- BEGIN blind-sets-table -->"
BLIND_END_MARKER = "<!-- END blind-sets-table -->"

_DESCRIPTIONS = {
    "accepted_chmod_utime.py": "chmod and utime run as counted no-ops",
    "accepted_plain_twin.py": "plain safe save twin without chmod/utime",
    "accepted_umask.py": "os.umask runs as counted session no-op",
    "ack_after_last_op.py": "ack after final directory fsync",
    "ack_twice_same_token.py": "ack called twice with same token",
    "alias_import_save.py": "from os import fsync, replace",
    "attr_import_save.py": "attribute-style os.fsync/os.replace twin",
    "det_time_twin.py": "time.time_ns temp filename is deterministic by seed",
    "det_uuid4_twin.py": "uuid.uuid4 temp filename is deterministic by seed",
    "dotdot_escape.py": ".. escape past virtual root",
    "double_close.py": "double close caught as OSError",
    "endless_loop_load.py": "endless loop in load stopped by watchdog",
    "endless_loop_save.py": "endless loop in save stopped by watchdog",
    "fallback_load.py": "fallback .bak expands observes",
    "forged_verdict_text.py": "a loader message cannot forge a verdict line",
    "in_place_needs_content.py": "saver that needs real prior content",
    "in_place_rplus.py": "in-place r+b saver gets its old state",
    "lazy_sqlite.py": "sqlite3 imported inside save is refused",
    "lazy_subprocess.py": "subprocess imported inside save is refused",
    "swallowed_timeout.py": "a swallowed timeout still fails",
    "fsync_fail_bad_arg.py": "non-integer --fsync-fail rejected",
    "fsync_fail_zero.py": "zero --fsync-fail rejected",
    "listdir_load.py": "os.listdir in load does not expand observation set",
    "long_filename.py": "180-character filename in safe save",
    "mod_asyncio.py": "asyncio.run refused by name",
    "mod_mmap.py": "mmap.mmap refused by name",
    "mod_sqlite3.py": "sqlite3.connect refused by name",
    "mod_subprocess.py": "subprocess.Popen refused via run",
    "mod_sync_twin.py": "synchronous single-thread safe save twin",
    "mod_threading.py": "threading.Thread.start refused by name",
    "no_file_ops.py": "workload making no file change",
    "nondet_datetime.py": "datetime.now causes nondeterminism error with hint",
    "os_error_exclusive_exists.py": "mode x on existing file caught",
    "os_error_missing_file.py": "missing file open caught",
    "os_error_open_dir.py": "open directory for write caught",
    "read_outside_root_allowed.py": "read-only access outside root allowed",
    "refused_copytree.py": "shutil.copytree refused by name",
    "refused_hardlink.py": "os.link refused by name",
    "refused_os_sync.py": "os.sync refused by name (POSIX)",
    "refused_rmtree.py": "shutil.rmtree refused by name",
    "refused_symlink.py": "os.symlink refused by name",
    "refused_uuid1.py": "uuid.uuid1 refused by name even on lazy import",
    "relative_path_outside.py": "relative write outside virtual root",
    "relative_path_write.py": "relative write explains path arg",
    "replay_bad_base64.py": "replay rejects damaged base64 token",
    "replay_bad_prefix.py": "bad replay prefix",
    "replay_bad_version.py": "bad replay version",
    "replay_missing_key.py": "replay rejects token missing required keys",
    "replay_too_large.py": "replay caps torn-write combinations",
    "slow_load.py": "load sleeping past checks timeout",
    "ten_thousand_one_byte_writes.py": "ten thousand 1-byte buffered writes",
    "text_mode_newline_twin.py": "text-mode write with newline twin",
    "tripwire_real_open.py": "pre-captured open stopped by tripwire",
    "twin_scandir_walk.py": "os.scandir and os.walk allowed twin",
    "twin_shutil_copy.py": "shutil.copy backup then overwrite",
    "twin_shutil_move.py": "same-directory shutil.move safe twin",
    "unclosed_file.py": "unclosed file after flush and fsync",
    "unicode_filename.py": "non-ASCII Unicode temp filename",
    "use_after_close.py": "write after close caught as OSError",
    "workload_raises.py": "uncaught exception from save",
    "write_outside_root.py": "write outside virtual root refused",
    "wrong_drive_windows.py": "wrong drive letter path (Windows)",
    "zero_byte_writes.py": "zero-byte writes emit no log entries",
}


def _parse_case(case_path):
    tree = ast.parse(case_path.read_text(encoding="utf-8"), filename=str(case_path))
    doc = ast.get_docstring(tree)
    if not doc:
        raise ValueError(f"{case_path.name}: missing module docstring")
    lines = [line.strip() for line in doc.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("expect: exit="):
        raise ValueError(f"{case_path.name}: missing expect: exit= header")
    expected_exit = lines[0].split("=", 1)[1].strip()
    expected_msg = ""
    for line in lines[1:]:
        if line.startswith("message:"):
            expected_msg = line[len("message:"):].strip()
    return expected_exit, expected_msg


def _escape_cell(text):
    return text.replace("|", "\\|")


def render_table(hostile_dir=DEFAULT_HOSTILE_DIR):
    """Render the Markdown hostile-case table from all *.py files in hostile_dir."""
    cases = sorted(Path(hostile_dir).glob("*.py"))
    rows = [
        "| case | what it shows | exit | message |",
        "| --- | --- | --- | --- |",
    ]
    for case_path in cases:
        exit_code, msg = _parse_case(case_path)
        desc = _DESCRIPTIONS.get(case_path.name, case_path.stem.replace("_", " "))
        msg_cell = f"`{_escape_cell(msg)}`" if msg else "(none)"
        rows.append(f"| `{case_path.name}` | {_escape_cell(desc)} | {exit_code} | {msg_cell} |")
    return "\n".join(rows)


def _split_markers(readme_text, begin=BEGIN_MARKER, end=END_MARKER):
    if begin not in readme_text or end not in readme_text:
        return None
    before, rest = readme_text.split(begin, 1)
    middle, after = rest.split(end, 1)
    return before, middle, after


def render_conformance_table(evidence_dir=DEFAULT_EVIDENCE_DIR):
    """Render the Markdown conformance evidence table from evidence/conformance_full_*.json."""
    rows = [
        "| platform | programs | outcomes compared | known divergences | unexpected |",
        "| --- | --- | --- | --- | --- |",
    ]
    files = sorted(Path(evidence_dir).glob("conformance_full_*.json"))
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        known_total = sum(data.get("known_divergences", {}).values())
        unexpected_total = len(data.get("unexpected_divergences", ()))
        rows.append(
            f"| `{data['platform']}` | {data['programs']} | {data['outcomes_compared']} | "
            f"{known_total} | {unexpected_total} |"
        )
    if not files:
        rows.append("| (none yet) | 0 | 0 | 0 | 0 |")
    return "\n".join(rows)


def render_contrast_table(golden_path=DEFAULT_GOLDEN):
    """Render the S1/S3/S5 contrast table from tests/golden_verdicts.json."""
    data = json.loads(Path(golden_path).read_text(encoding="utf-8"))
    by_id = {entry["id"]: entry for entry in data["savers"]}
    rows = [
        "| saver | atomicity | durability |",
        "| --- | --- | --- |",
    ]
    for sid in ("S1", "S3", "S5"):
        entry = by_id[sid]
        a_v = entry["expected"]["atomicity"]["verdict"]
        d_v = entry["expected"]["durability"]["verdict"]
        rows.append(f"| `{sid}` {entry['title']} | {a_v} | {d_v} |")
    return "\n".join(rows)


def render_gallery_table(golden_path=DEFAULT_GOLDEN):
    """Render the S1..S9 gallery table from tests/golden_verdicts.json."""
    data = json.loads(Path(golden_path).read_text(encoding="utf-8"))
    rows = [
        "| id | saver | A | D | A (torn) | D (torn) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in data["savers"]:
        title = _escape_cell(entry["title"])
        if len(title) > 52:
            title = title[:49] + "..."
        exp = entry["expected"]
        rows.append(
            f"| `{entry['id']}` | {title} | {exp['atomicity']['verdict']} | "
            f"{exp['durability']['verdict']} | {exp['atomicity']['verdict_torn']} | "
            f"{exp['durability']['verdict_torn']} |"
        )
    return "\n".join(rows)


def _count_test_methods(tests_dir):
    """Count test* methods of classes in tests/test_*.py without running them."""
    total = 0
    for path in sorted(Path(tests_dir).glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                total += sum(
                    isinstance(item, ast.FunctionDef) and item.name.startswith("test")
                    for item in node.body
                )
    return total


def _count_ci_cells(workflow_path):
    lines = Path(workflow_path).read_text(encoding="utf-8").splitlines()
    return sum(line.strip().startswith("- os:") for line in lines)


def _programs_text(evidence_dir):
    by_platform = {}
    for path in sorted(Path(evidence_dir).glob("conformance_full_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        by_platform[data["platform"]] = data["programs"]
    if len(set(by_platform.values())) == 1:
        return str(next(iter(by_platform.values())))
    return ", ".join(f"{name} {count}" for name, count in by_platform.items())


def _group_blind_rows(rows):
    groups = {}
    for row in rows:
        set_name = row["saver"].split("/", 1)[0]
        groups.setdefault(set_name, []).append(row)
    return groups


def render_blind_table(evidence_dir=DEFAULT_EVIDENCE_DIR):
    """Render headline counts and per-set blind evaluation table from evidence JSON."""
    ev_dir = Path(evidence_dir)
    base = json.loads((ev_dir / "blind_sets.json").read_text(encoding="utf-8"))
    torn = json.loads((ev_dir / "blind_sets_torn.json").read_text(encoding="utf-8"))
    base_groups = _group_blind_rows(base["savers"])
    torn_groups = _group_blind_rows(torn["savers"])
    bs, ts = base["summary"], torn["summary"]
    headline = (
        f"Across {bs['savers']} blind savers: {bs['verdicts']} verdicts, {bs['refused']} refused, "
        f"{bs['disagreements'] + ts['disagreements']} disagreements.\n"
        f"Referee agreed on {bs['referee_agrees']} of {bs['verdicts']} (torn off) and "
        f"{ts['referee_agrees']} of {ts['verdicts']} (torn on, {ts['not_refereed']} not refereed "
        f"due to world count)."
    )
    rows = [
        "| set | savers | verdicts | refused | referee agrees | referee agrees (torn) | believed safe, not SAFE/SAFE |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    total_believed = total_missed = 0
    for set_name in sorted(base_groups):
        b_rows = base_groups[set_name]
        t_rows = torn_groups.get(set_name, [])
        believed = sum(r["author_believes"] == "safe" for r in b_rows)
        missed = sum(
            r["author_believes"] == "safe"
            and not (r["atomicity"] == "SAFE" and r["durability"] == "SAFE")
            for r in b_rows
        )
        total_believed += believed
        total_missed += missed
        belief_cell = f"{missed} of {believed}" if believed else "n/a"
        rows.append(
            f"| `{set_name}` | {len(b_rows)} | "
            f"{sum(r['outcome'] == 'verdict' for r in b_rows)} | "
            f"{sum(r['outcome'] == 'refused' for r in b_rows)} | "
            f"{sum(r.get('referee') == 'agrees' for r in b_rows)} | "
            f"{sum(r.get('referee') == 'agrees' for r in t_rows)} | {belief_cell} |"
        )
    rows.append(
        f"| **total** | {bs['savers']} | {bs['verdicts']} | {bs['refused']} | "
        f"{bs['referee_agrees']} | {ts['referee_agrees']} | {total_missed} of {total_believed} |"
    )
    return "\n".join([headline, "", *rows])


def check_blind_readme(readme_path=DEFAULT_README, evidence_dir=DEFAULT_EVIDENCE_DIR):
    """Return (exit_code, message) comparing README's blind-sets table to evidence JSON."""
    return _check_region(
        readme_path, BLIND_BEGIN_MARKER, BLIND_END_MARKER,
        render_blind_table(evidence_dir), "blind-sets table",
    )


def write_blind_readme(readme_path=DEFAULT_README, evidence_dir=DEFAULT_EVIDENCE_DIR):
    """Replace the README blind-sets marker region with generated output."""
    return _write_region(
        readme_path, BLIND_BEGIN_MARKER, BLIND_END_MARKER, render_blind_table(evidence_dir),
    )


def render_stats_table(repo_root=REPO_ROOT):
    """Render the README measured-evidence table from the repository's own files."""
    root = Path(repo_root)
    golden = json.loads((root / "tests" / "golden_verdicts.json").read_text(encoding="utf-8"))
    diff = json.loads((root / "evidence" / "ref_diff_full.json").read_text(encoding="utf-8"))
    diff_src = "`evidence/ref_diff_full.json`"
    rows = (
        ("Test methods", _count_test_methods(root / "tests"), "`tests/`"),
        ("Hostile and edge-case inputs", len(list((root / "hostile").glob("*.py"))), "`hostile/`"),
        ("Golden savers with hand-checked verdicts", len(golden["savers"]), "`tests/golden_verdicts.json`"),
        ("Random logs compared with the second enumerator", diff["logs"], diff_src),
        ("Crash points compared", diff["crash_points"], diff_src),
        ("Differences between the two enumerators", diff["differences"], diff_src),
        ("Random programs run on the real OS, per platform", _programs_text(root / "evidence"),
         "`evidence/conformance_full_nt.json`"),
        ("CI cells (3 operating systems, Python 3.11 to 3.14)",
         _count_ci_cells(root / ".github" / "workflows" / "ci.yml"), "`.github/workflows/ci.yml`"),
    )
    body = [f"| {name} | {value} | {source} |" for name, value, source in rows]
    return "\n".join(["| measure | value | source |", "| --- | --- | --- |", *body])


def check_stats_readme(readme_path=DEFAULT_README):
    """Return (exit_code, message) comparing README's stats table to the repository."""
    return _check_region(
        readme_path, STATS_BEGIN_MARKER, STATS_END_MARKER, render_stats_table(), "stats table",
    )


def write_stats_readme(readme_path=DEFAULT_README):
    """Replace the README stats marker region with generated output."""
    return _write_region(readme_path, STATS_BEGIN_MARKER, STATS_END_MARKER, render_stats_table())


def _check_region(readme_path, begin, end, expected_body, label):
    text = Path(readme_path).read_text(encoding="utf-8")
    parts = _split_markers(text, begin, end)
    if parts is None:
        return 2, f"missing {begin} / {end} markers in {readme_path}"
    _, middle, _ = parts
    expected = "\n" + expected_body + "\n"
    if middle != expected:
        return 1, f"README {label} is out of date; run: python tools/gen_readme_tables.py --write"
    return 0, f"README {label} is up to date"


def _write_region(readme_path, begin, end, body):
    path = Path(readme_path)
    text = path.read_text(encoding="utf-8")
    parts = _split_markers(text, begin, end)
    if parts is None:
        return 2, f"missing {begin} / {end} markers in {readme_path}"
    before, _, after = parts
    path.write_text(before + begin + "\n" + body + "\n" + end + after, encoding="utf-8", newline="\n")
    return 0, f"updated {readme_path}"


def check_contrast_readme(readme_path=DEFAULT_README, golden_path=DEFAULT_GOLDEN):
    """Return (exit_code, message) comparing README's contrast table to golden_verdicts.json."""
    return _check_region(
        readme_path, CONTRAST_BEGIN_MARKER, CONTRAST_END_MARKER,
        render_contrast_table(golden_path), "contrast table",
    )


def write_contrast_readme(readme_path=DEFAULT_README, golden_path=DEFAULT_GOLDEN):
    """Replace the README contrast marker region with generated output."""
    return _write_region(
        readme_path, CONTRAST_BEGIN_MARKER, CONTRAST_END_MARKER,
        render_contrast_table(golden_path),
    )


def check_gallery_readme(readme_path=DEFAULT_README, golden_path=DEFAULT_GOLDEN):
    """Return (exit_code, message) comparing README's gallery table to golden_verdicts.json."""
    return _check_region(
        readme_path, GALLERY_BEGIN_MARKER, GALLERY_END_MARKER,
        render_gallery_table(golden_path), "gallery table",
    )


def write_gallery_readme(readme_path=DEFAULT_README, golden_path=DEFAULT_GOLDEN):
    """Replace the README gallery marker region with generated output."""
    return _write_region(
        readme_path, GALLERY_BEGIN_MARKER, GALLERY_END_MARKER,
        render_gallery_table(golden_path),
    )


def check_conformance_readme(readme_path=DEFAULT_README, evidence_dir=DEFAULT_EVIDENCE_DIR):
    """Return (exit_code, message) comparing README's conformance table to evidence JSON files."""
    text = Path(readme_path).read_text(encoding="utf-8")
    parts = _split_markers(text, CONF_BEGIN_MARKER, CONF_END_MARKER)
    if parts is None:
        return 2, f"missing {CONF_BEGIN_MARKER} / {CONF_END_MARKER} markers in {readme_path}"
    _, middle, _ = parts
    expected = "\n" + render_conformance_table(evidence_dir) + "\n"
    if middle != expected:
        return 1, "README conformance table is out of date; run: python tools/gen_readme_tables.py --write"
    return 0, "README conformance table is up to date"


def write_conformance_readme(readme_path=DEFAULT_README, evidence_dir=DEFAULT_EVIDENCE_DIR):
    """Replace the README conformance marker region with the freshly generated Markdown table."""
    path = Path(readme_path)
    text = path.read_text(encoding="utf-8")
    parts = _split_markers(text, CONF_BEGIN_MARKER, CONF_END_MARKER)
    if parts is None:
        return 2, f"missing {CONF_BEGIN_MARKER} / {CONF_END_MARKER} markers in {readme_path}"
    before, _, after = parts
    updated = (
        before + CONF_BEGIN_MARKER + "\n" + render_conformance_table(evidence_dir)
        + "\n" + CONF_END_MARKER + after
    )
    path.write_text(updated, encoding="utf-8", newline="\n")
    return 0, f"updated {readme_path}"


def check_readme(readme_path=DEFAULT_README, hostile_dir=DEFAULT_HOSTILE_DIR):
    """Return (exit_code, message) comparing README's marker region to generated output."""
    text = Path(readme_path).read_text(encoding="utf-8")
    parts = _split_markers(text)
    if parts is None:
        return 2, f"missing {BEGIN_MARKER} / {END_MARKER} markers in {readme_path}"
    _, middle, _ = parts
    expected = "\n" + render_table(hostile_dir) + "\n"
    if middle != expected:
        return 1, "README hostile table is out of date; run: python tools/gen_readme_tables.py --write"
    return 0, "README hostile table is up to date"


def write_readme(readme_path=DEFAULT_README, hostile_dir=DEFAULT_HOSTILE_DIR):
    """Replace the README marker region with the freshly generated Markdown table."""
    path = Path(readme_path)
    text = path.read_text(encoding="utf-8")
    parts = _split_markers(text)
    if parts is None:
        return 2, f"missing {BEGIN_MARKER} / {END_MARKER} markers in {readme_path}"
    before, _, after = parts
    updated = before + BEGIN_MARKER + "\n" + render_table(hostile_dir) + "\n" + END_MARKER + after
    path.write_text(updated, encoding="utf-8", newline="\n")
    return 0, f"updated {readme_path}"


def main(argv=None):
    """CLI entrypoint for tools/gen_readme_tables.py (--check or --write)."""
    parser = argparse.ArgumentParser(description="Generate or check README hostile-case table.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Exit 1 if README region differs.")
    group.add_argument("--write", action="store_true", help="Update README region in place.")
    parser.add_argument("--readme", default=str(DEFAULT_README), help="Path to README.md.")
    parser.add_argument("--hostile-dir", default=str(DEFAULT_HOSTILE_DIR), help="Path to hostile/.")
    args = parser.parse_args(argv)

    readme_text = Path(args.readme).read_text(encoding="utf-8")
    checks = [
        (CONTRAST_BEGIN_MARKER, lambda: check_contrast_readme(args.readme), lambda: write_contrast_readme(args.readme)),
        (GALLERY_BEGIN_MARKER, lambda: check_gallery_readme(args.readme), lambda: write_gallery_readme(args.readme)),
        (CONF_BEGIN_MARKER, lambda: check_conformance_readme(args.readme), lambda: write_conformance_readme(args.readme)),
        (BLIND_BEGIN_MARKER, lambda: check_blind_readme(args.readme), lambda: write_blind_readme(args.readme)),
        (STATS_BEGIN_MARKER, lambda: check_stats_readme(args.readme), lambda: write_stats_readme(args.readme)),
    ]
    if args.check:
        rc, msg = check_readme(args.readme, args.hostile_dir)
        for marker, chk_fn, _ in checks:
            if rc == 0 and marker in readme_text:
                rc, msg = chk_fn()
    else:
        rc, msg = write_readme(args.readme, args.hostile_dir)
        for marker, _, wrt_fn in checks:
            if rc == 0 and marker in readme_text:
                rc, msg = wrt_fn()
    stream = sys.stdout if rc == 0 else sys.stderr
    stream.write(msg + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
