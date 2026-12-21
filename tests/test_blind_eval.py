"""Fast targeted tests for tools/blind_eval.py and its referee disagreement control."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import blackoutpy
from tools import blind_eval, claim_check


REPO_ROOT = Path(__file__).resolve().parent.parent
BLIND_ROOT = REPO_ROOT / "blindsets"


def _load_cases_by_name(names):
    wanted = set(names)
    found = {}
    for label, save, load, belief in blind_eval._cases(BLIND_ROOT):  # noqa: SLF001
        if label in wanted:
            found[label] = (save, load, belief)
    return found


class BlindEvalTests(unittest.TestCase):
    """Check selected blind savers, referee disagreement control, and claim_check drift."""

    def test_selected_savers_match_expected_rows(self):
        """Three representative savers across set1 and set2 give expected verdicts and agree."""
        expected = {
            "set1/savers:save_1": ("UNSAFE", "UNSAFE"),
            "set1/savers:save_7": ("SAFE", "SAFE"),
            "set2_chatgpt/saver_06": ("DEPENDS ON FILESYSTEM", "UNSAFE"),
        }
        cases = _load_cases_by_name(expected)
        self.assertEqual(set(cases.keys()), set(expected.keys()))
        for label, (exp_a, exp_d) in expected.items():
            save_fn, load_fn, _ = cases[label]
            row = blind_eval.evaluate(save_fn, load_fn, torn=False)
            with self.subTest(saver=label):
                self.assertEqual(row["outcome"], "verdict")
                self.assertEqual(row["atomicity"], exp_a)
                self.assertEqual(row["durability"], exp_d)
                self.assertEqual(row["referee"], "agrees")

    def test_tampered_tool_verdict_reports_disagreement(self):
        """Known-bad control: forcing SAFE/SAFE for save_1 makes the referee disagree."""
        save_fn, load_fn, _ = _load_cases_by_name(("set1/savers:save_1",))["set1/savers:save_1"]
        fake_verdicts = {
            "ATOMICITY": SimpleNamespace(status="SAFE"),
            "DURABILITY": SimpleNamespace(status="SAFE"),
        }
        fake_report = SimpleNamespace(verdicts=fake_verdicts)
        with mock.patch.object(blackoutpy, "check_saver", return_value=fake_report):
            row = blind_eval.evaluate(save_fn, load_fn, torn=False)
        self.assertEqual(row["outcome"], "verdict")
        self.assertEqual(row["atomicity"], "SAFE")
        self.assertEqual(row["durability"], "SAFE")
        self.assertNotEqual(row["referee"], "agrees")
        self.assertIn("tool SAFE, referee UNSAFE", row["referee"])

    def test_claim_check_catches_blind_sets_table_drift(self):
        """Known-bad control: tampering a number in the blind-sets table fails check (c)."""
        readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        ok_errors = claim_check._check_blind_sets(readme_text, REPO_ROOT)  # noqa: SLF001
        self.assertEqual(ok_errors, [])
        tampered = readme_text.replace("| **total** | 28 |", "| **total** | 27 |", 1)
        self.assertNotEqual(tampered, readme_text)
        bad_errors = claim_check._check_blind_sets(tampered, REPO_ROOT)  # noqa: SLF001
        self.assertTrue(bad_errors, msg="expected tampered blind-sets table to fail check (c)")


if __name__ == "__main__":
    unittest.main()
