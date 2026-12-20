"""Tests for 9-saver corpus (S1..S9 with torn columns), gallery logs, and torn-off mutant."""

import contextlib
import importlib
import io
import json
from pathlib import Path
import unittest
from unittest import mock

from blackoutpy import cli, run_recorded
from examples import gallery

explore_mod = importlib.import_module("blackoutpy.explore")


REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_PATH = REPO_ROOT / "tests" / "golden_verdicts.json"


class GoldenCorpusTests(unittest.TestCase):
    """Verify corpus covers S1..S9 including torn columns and kills the torn-off mutant."""

    def test_gallery_log_savers_match_golden_oplogs(self):
        """examples/gallery.py LOG_GALLERY S6..S9 match tests/golden_verdicts.json oplogs."""
        self.assertTrue(hasattr(gallery, "LOG_GALLERY"))
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for sid in ("S6", "S7", "S8", "S9"):
            with self.subTest(saver=sid):
                entry = next(s for s in data["savers"] if s["id"] == sid)
                spec = gallery.LOG_GALLERY[sid]
                setup = entry["oplog"]["setup"]
                files = {p: bytes.fromhex(v["hex"]) for p, v in setup["files"].items()}
                run = run_recorded(
                    spec["save"], dirs=setup["dirs"], files=files, fsync_fail=spec.get("fsync_fail")
                )
                self.assertEqual(
                    json.dumps(run.oplog, sort_keys=True),
                    json.dumps(entry["oplog"], sort_keys=True),
                )

    def test_corpus_reports_9_of_9_match(self):
        """python -m blackoutpy corpus exits 0 and matches all 9 golden savers."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["corpus"])
        out = buf.getvalue()
        self.assertEqual(rc, 0, msg=out)
        self.assertIn("corpus: 9 of 9 match the golden verdicts", out)
        for sid in ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"):
            row = next((ln for ln in out.splitlines() if ln.startswith(f"{sid} ")), "")
            self.assertIn("match", row, msg=f"missing match row for {sid}: {out}")

    def test_torn_off_mutant_is_killed_by_s6_row(self):
        """Forcing torn=False in the enumerator call makes corpus report MISMATCH on S6."""
        real_check_property = explore_mod.check_property

        def _torn_always_off(log, model, observes, checker, *, torn=False, **kwargs):
            del torn
            return real_check_property(log, model, observes, checker, torn=False, **kwargs)

        buf = io.StringIO()
        with mock.patch.object(explore_mod, "check_property", side_effect=_torn_always_off):
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["corpus"])
        out = buf.getvalue()
        self.assertEqual(rc, 1, msg=out)
        s6_row = next((ln for ln in out.splitlines() if ln.startswith("S6 ")), "")
        self.assertIn("MISMATCH", s6_row, msg=out)
        self.assertIn("torn", s6_row, msg=out)


if __name__ == "__main__":
    unittest.main()
