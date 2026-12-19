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


if __name__ == "__main__":
    unittest.main()
