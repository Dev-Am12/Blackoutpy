"""Tests for blackoutpy.verdicts (M8.2, M8.3, M8.7)."""

import json
from pathlib import Path
import unittest

from blackoutpy.enumerate import PropertyVerdict, check_property
from blackoutpy.model import ABSENT, load_oplog
from blackoutpy.verdicts import VerdictRecord, combine, single
import gallery_checkers


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"


class VerdictTests(unittest.TestCase):
    """Verify combine(), single(), golden table parity, and sampled SAFE guards."""

    def test_A_combine_reproduces_all_golden_verdict_and_verdict_torn_cells(self):
        """Ensure combine() matches verdict and verdict_torn for S1..S9 and both properties."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for saver in data["savers"]:
            log = load_oplog(saver["oplog"])
            observes = saver["observes"]
            checker = saver["checker"]
            for prop_name, prop_idx in (("atomicity", 0), ("durability", 1)):
                def make_pred(idx=prop_idx, chk=checker):
                    return lambda img, ack: gallery_checkers.check_image(chk, img, ack, ABSENT)[idx]

                for torn, expected_key in ((False, "verdict"), (True, "verdict_torn")):
                    with self.subTest(saver=saver["id"], prop=prop_name, torn=torn):
                        sv = check_property(log, "strict", observes, make_pred(), torn=torn)
                        rv = check_property(log, "relaxed", observes, make_pred(), torn=torn)
                        combined = combine(sv, rv)
                        self.assertEqual(combined.text, saver["expected"][prop_name][expected_key])
                        self.assertTrue(combined.exhaustive)

    def test_A_single_and_sampled_wording_never_emit_safe(self):
        """Ensure single(), sampled combine(), and M8.7 wording match spec and forbid SAFE."""
        p_strict = PropertyVerdict("PASS-exhaustive", "SAFE under strict", "strict", False, True, 5, 5, ())
        f_relaxed = PropertyVerdict("FAIL", "UNSAFE under relaxed", "relaxed", False, True, 4, 8, ())
        s_strict = PropertyVerdict(
            "PASS-sampled",
            "NO FAILURE FOUND in 50 sampled worlds (not a proof)",
            "strict",
            False,
            False,
            50,
            100000,
            ((1, 50, 100000),),
        )
        s_relaxed = PropertyVerdict(
            "PASS-sampled",
            "NO FAILURE FOUND in 60 sampled worlds (not a proof)",
            "relaxed",
            False,
            False,
            60,
            200000,
            ((1, 60, 200000),),
        )
        sf_relaxed = PropertyVerdict(
            "FAIL", "UNSAFE under relaxed", "relaxed", False, False, 10, 200000, ((1, 10, 200000),)
        )

        self.assertEqual(single(p_strict).text, "SAFE under strict")
        self.assertEqual(single(f_relaxed).text, "UNSAFE under relaxed")
        self.assertEqual(
            single(s_strict).text, "NO FAILURE FOUND in 50 sampled worlds (not a proof)"
        )
        self.assertEqual(single(sf_relaxed).text, "UNSAFE under relaxed (found by sampling)")

        both_sampled = combine(s_strict, s_relaxed)
        self.assertEqual(
            both_sampled.text, "NO FAILURE FOUND in 110 sampled worlds (not a proof)"
        )
        self.assertNotIn("SAFE", both_sampled.text)
        self.assertFalse(both_sampled.exhaustive)

        strict_sampled_relaxed_fails = combine(s_strict, f_relaxed)
        self.assertEqual(
            strict_sampled_relaxed_fails.text,
            "fails under relaxed; no failure found under strict in 50 sampled worlds (not a proof)",
        )

        # Control: VerdictRecord refuses SAFE on a sampled search.
        with self.assertRaises(ValueError):
            VerdictRecord(text="SAFE", status="SAFE", exhaustive=False)


if __name__ == "__main__":
    unittest.main()
