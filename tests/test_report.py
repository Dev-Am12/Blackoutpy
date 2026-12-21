"""Full-text report, cause sentences, replay token, and determinism tests (C, G)."""

import base64
import hashlib
import json
import os
import platform
import unittest

from blackoutpy import check_saver
from blackoutpy.enumerate import DEFAULT_SEED
from examples import gallery


class ReportTests(unittest.TestCase):
    """Verify exact report layout, causes, replay token round-trip, and determinism."""

    def test_C_full_text_s1_report_and_token(self):
        """Ensure S1 produces the exact expected report text and decodable replay token."""
        report = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2})
        lines = report.text.splitlines()
        self.assertTrue(all(not line.endswith(" ") for line in lines))
        self.assertTrue(report.text.isascii())

        # Extract printed replay tokens to verify exact full-text template.
        token_lines = [line for line in lines if line.startswith("replay token: ")]
        self.assertEqual(len(token_lines), 2)
        tok_a = token_lines[0].split("replay token: ", 1)[1]
        tok_d = token_lines[1].split("replay token: ", 1)[1]

        expected = (
            "Blackoutpy power-cut report\n"
            "saver:      s1_save(path, value)   argument order: path,value (detected)\n"
            "loader:     load(path)\n"
            "scenario:   the file holds {'k': 1}; s1_save(new) runs; then the program reports success\n"
            "models:     strict, relaxed   torn writes: off\n"
            f"settings:   buffer size 8192 bytes | seed {DEFAULT_SEED} | python {platform.python_version()} | platform {os.name}\n"
            "search:     exhaustive at all 4 crash points\n"
            "\n"
            "ATOMICITY   UNSAFE\n"
            "DURABILITY  UNSAFE\n"
            "\n"
            "ATOMICITY failure: smallest failing timeline (model: strict)\n"
            "   1. truncate data/state.json to 0 bytes\n"
            "   ---------- POWER CUT HERE ----------\n"
            "   lost:      nothing before the cut was lost\n"
            "   recovered: load() raised JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n"
            "   cause:     the file's size reached the disk without the bytes that belong to it (an in-place overwrite or an unsafe append). Fix: write a new temporary file, fsync it, rename it over the original, then fsync the directory.\n"
            f"replay token: {tok_a}\n"
            "\n"
            "DURABILITY failure: smallest failing timeline (model: strict)\n"
            "   1. truncate data/state.json to 0 bytes\n"
            "   2. write 8 bytes at offset 0 of data/state.json\n"
            "   3. acknowledge new\n"
            "   ---------- POWER CUT HERE ----------\n"
            "   lost:      step 1 (truncate data/state.json to 0 bytes), step 2 (write 8 bytes at offset 0 of data/state.json)\n"
            "   recovered: the program had reported success, but load() returned {'k': 1}\n"
            "   cause:     the program reported success before everything that makes the data durable had completed, so the old state came back. Fix: fsync the file, rename it, fsync the directory, and only then report success.\n"
            f"replay token: {tok_d}\n"
        )
        self.assertEqual(report.text, expected)
        self.assertEqual(str(report), expected)
        self.assertEqual(report.exit_code, 1)

        # Decode and validate replay token structure and oplog hash.
        self.assertTrue(tok_a.startswith("bp1."))
        raw_b64 = tok_a[4:]
        padded = raw_b64 + "=" * (-len(raw_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        self.assertEqual(decoded["v"], 1)
        self.assertEqual(decoded["k"], 1)
        self.assertEqual(decoded["model"], "strict")
        self.assertFalse(decoded["torn"])
        self.assertEqual(decoded["seed"], DEFAULT_SEED)
        expected_hash = hashlib.sha256(
            json.dumps(report.oplog, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        self.assertEqual(decoded["log"], expected_hash)

    def test_C_full_text_s3_and_s4_causes(self):
        """Ensure S3 produces the exact full report text (A and B) and S4 durability gives B."""
        s3 = check_saver(gallery.s3_save, gallery.load, {"k": 1}, {"k": 2})
        token_lines = [line for line in s3.text.splitlines() if line.startswith("replay token: ")]
        self.assertEqual(len(token_lines), 2)
        tok_a = token_lines[0].split("replay token: ", 1)[1]
        tok_d = token_lines[1].split("replay token: ", 1)[1]

        expected_s3 = (
            "Blackoutpy power-cut report\n"
            "saver:      s3_save(path, value)   argument order: path,value (detected)\n"
            "loader:     load(path)\n"
            "scenario:   the file holds {'k': 1}; s3_save(new) runs; then the program reports success\n"
            "models:     strict, relaxed   torn writes: off\n"
            f"settings:   buffer size 8192 bytes | seed {DEFAULT_SEED} | python {platform.python_version()} | platform {os.name}\n"
            "search:     exhaustive at all 5 crash points\n"
            "\n"
            "ATOMICITY   DEPENDS ON FILESYSTEM\n"
            "DURABILITY  UNSAFE\n"
            "\n"
            "ATOMICITY failure: smallest failing timeline (model: relaxed)\n"
            "   1. create data/state.json.tmp\n"
            "   2. write 8 bytes at offset 0 of data/state.json.tmp\n"
            "   3. rename data/state.json.tmp -> data/state.json\n"
            "   ---------- POWER CUT HERE ----------\n"
            "   lost:      step 1 (create data/state.json.tmp), step 2 (write 8 bytes at offset 0 of data/state.json.tmp)\n"
            "   recovered: load() raised JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n"
            "   cause:     the rename reached the disk before the new file's contents did, so the new name points at a file with missing data. Fix: fsync the file before renaming it.\n"
            f"replay token: {tok_a}\n"
            "\n"
            "DURABILITY failure: smallest failing timeline (model: strict)\n"
            "   1. create data/state.json.tmp\n"
            "   2. write 8 bytes at offset 0 of data/state.json.tmp\n"
            "   3. rename data/state.json.tmp -> data/state.json\n"
            "   4. acknowledge new\n"
            "   ---------- POWER CUT HERE ----------\n"
            "   lost:      step 1 (create data/state.json.tmp), step 2 (write 8 bytes at offset 0 of data/state.json.tmp), step 3 (rename data/state.json.tmp -> data/state.json)\n"
            "   recovered: the program had reported success, but load() returned {'k': 1}\n"
            "   cause:     the program reported success before everything that makes the data durable had completed, so the old state came back. Fix: fsync the file, rename it, fsync the directory, and only then report success.\n"
            f"replay token: {tok_d}\n"
        )
        self.assertEqual(s3.text, expected_s3)

        s4 = check_saver(gallery.s4_save, gallery.load, {"k": 1}, {"k": 2})
        self.assertIn(
            "the program reported success before everything that makes the data durable had completed",
            s4.text,
        )

    def test_G_report_is_deterministic_byte_for_byte(self):
        """Ensure calling check_saver twice yields byte-identical report text."""
        r1 = check_saver(gallery.s3_save, gallery.load, {"k": 1}, {"k": 2})
        r2 = check_saver(gallery.s3_save, gallery.load, {"k": 1}, {"k": 2})
        self.assertEqual(r1.text, r2.text)

    def test_torn_hint_for_multi_sector_write_and_twins(self):
        """2048-byte write with torn off emits exact note line; 8-byte and torn-on omit it."""
        def save_raw(path, value):
            dirpath = os.path.dirname(path)
            tmp = os.path.join(dirpath, "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(value)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        def save_raw_chmod(path, value):
            dirpath = os.path.dirname(path)
            tmp = os.path.join(dirpath, "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(value)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        def load_raw(path):
            with open(path, "rb") as fh:
                return fh.read()

        big_old = b"a" * 2048
        big_new = b"b" * 2048
        rep_big = check_saver(save_raw, load_raw, big_old, big_new, torn=False)
        expected_note = (
            "note:       a write of 2048 bytes spans 4 sectors; rerun with --torn to test torn writes"
        )
        big_lines = rep_big.text.splitlines()
        self.assertIn(expected_note, big_lines)
        settings_idx = next(i for i, ln in enumerate(big_lines) if ln.startswith("settings:"))
        self.assertEqual(big_lines[settings_idx + 1], expected_note)

        # When accepted: is present, note: appears right after accepted:.
        rep_acc = check_saver(save_raw_chmod, load_raw, big_old, big_new, torn=False)
        acc_lines = rep_acc.text.splitlines()
        accepted_idx = next(i for i, ln in enumerate(acc_lines) if ln.startswith("accepted:"))
        self.assertEqual(acc_lines[accepted_idx + 1], expected_note)

        # Twin 1: 8-byte write emits no note: line.
        rep_small = check_saver(save_raw, load_raw, b"12345678", b"87654321", torn=False)
        self.assertNotIn("note:", rep_small.text)

        # Twin 2: torn=True emits no note: line.
        rep_torn = check_saver(save_raw, load_raw, big_old, big_new, torn=True)
        self.assertNotIn("note:", rep_torn.text)

    def test_all_cause_templates_including_torn_and_fallback(self):
        """Cover all five cause templates: S1 (C), S3 (A), S4 (B), S6 torn, and fallback (D)."""
        from blackoutpy import explore
        from blackoutpy.explore import explore_properties
        from blackoutpy.report import CAUSE_A, CAUSE_B, CAUSE_C, CAUSE_D, build_saver_report
        from blackoutpy.session import VIRTUAL_ROOT, RecordedRun
        from blackoutpy.vfs import Vfs

        # S1 -> CAUSE_C, S3 -> CAUSE_A, S4 -> CAUSE_B
        s1 = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2})
        self.assertEqual(s1.failing_details["ATOMICITY"]["cause"], CAUSE_C)
        s3 = check_saver(gallery.s3_save, gallery.load, {"k": 1}, {"k": 2})
        self.assertEqual(s3.failing_details["ATOMICITY"]["cause"], CAUSE_A)
        s4 = check_saver(gallery.s4_save, gallery.load, {"k": 1}, {"k": 2})
        self.assertEqual(s4.failing_details["DURABILITY"]["cause"], CAUSE_B)

        # S6 with torn=True -> torn write cause sentence
        s6 = gallery.LOG_GALLERY["S6"]
        exp_s6 = explore(s6["save"], s6["checks"], setup=s6["setup"], model="both", torn=True)
        rep_s6 = build_saver_report("s6_save", "root", "path,value", "default", "read_log6", b"", exp_s6)
        self.assertIn("a write was torn: only the first ", rep_s6.text)
        self.assertIn(
            "reached the disk. Fix: protect each record with a checksum that covers "
            "its length and payload, and fsync before reporting success.",
            rep_s6.text,
        )

        # Hand-made log -> generic fallback CAUSE_D (no rename-without-data, no size-without-write, no torn)
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/a": {"hex": "41"}, "d/b": {"hex": "41"}}},
            "calls": [
                {"call": "unlink", "path": "d/a"},
                {"call": "unlink", "path": "d/b"},
            ],
        }
        rec = RecordedRun(
            oplog=raw,
            root=VIRTUAL_ROOT,
            vfs=Vfs(dirs=("d",), files={"d/a": b"A", "d/b": b"A"}),
            calls=list(raw["calls"]),
        )

        def _both_or_neither(root, _a):
            a_exists = os.path.exists(os.path.join(root, "d", "a"))
            b_exists = os.path.exists(os.path.join(root, "d", "b"))
            return a_exists == b_exists

        exp_d = explore_properties(
            rec,
            {"ATOMICITY": _both_or_neither, "DURABILITY": lambda _r, _a: True},
            model="relaxed",
            torn=False,
        )
        rep_d = build_saver_report("unlink_both", "root", "path,value", "default", "load", b"A", exp_d)
        self.assertEqual(rep_d.failing_details["ATOMICITY"]["cause"], CAUSE_D)

    def test_H_control_chars_and_bidi_escaped_and_no_forged_line(self):
        """A: loader raising ANSI/CR/LF/bidi escapes them; no forged ATOMICITY SAFE line."""
        def _evil_load(_path):
            raise ValueError("x\x1b[2J\r\u202e\nATOMICITY   SAFE")

        # Build via explore_properties so _sanity_load does not reject before report rendering.
        from blackoutpy.explore import explore_properties
        from blackoutpy.report import build_saver_report
        from blackoutpy.session import run_recorded

        rec = run_recorded(
            lambda r: gallery.s1_save(os.path.join(r, "data", "state.json"), {"k": 2}),
            dirs=("data",),
            files={"data/state.json": b'{"k": 1}'},
        )
        exp = explore_properties(
            rec,
            {"ATOMICITY": lambda p, _a: (_evil_load(p)), "DURABILITY": lambda _r, _a: True},
            model="strict",
            torn=False,
        )
        rep = build_saver_report("s1_save", "path, value", "path,value", "detected", "evil_load", {"k": 1}, exp)
        for ch in rep.text:
            self.assertTrue(ch == "\n" or 32 <= ord(ch) <= 126, msg=f"bad char {ch!r} in report")
        for ln in rep.text.splitlines():
            self.assertFalse(ln.startswith("ATOMICITY   SAFE"), msg=f"forged line: {ln!r}")
        self.assertIn(r"\x1b", rep.text)
        self.assertIn(r"\r", rep.text)
        self.assertIn(r"\u202e", rep.text)
        self.assertIn(r"\n", rep.text)

    def test_I_large_old_value_shortened_in_scenario_line(self):
        """B: 200,000-character old value keeps every report line <= 400 characters."""
        big_old = "a" * 200_000
        rep = check_saver(gallery.s5_save, gallery.load, big_old, "b")
        longest = max(len(ln) for ln in rep.text.splitlines())
        self.assertLessEqual(longest, 400, msg=f"longest line was {longest} chars")

    def test_J_format_search_line_collapses_consecutive_runs(self):
        """F: sampled crash points [1,2,3,5,7,8] render as '1-3, 5, 7, 8'."""
        from types import SimpleNamespace
        from blackoutpy.report import _format_search_line

        fake = SimpleNamespace(
            log=SimpleNamespace(calls=[{}] * 10),
            sampled_info=[("ATOMICITY", k, 1, 2) for k in (1, 2, 3, 5, 7, 8)],
        )
        text = _format_search_line(fake)
        self.assertIn("crash points 1-3, 5, 7, 8:", text)


if __name__ == "__main__":
    unittest.main()
