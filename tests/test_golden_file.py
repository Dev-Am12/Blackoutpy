"""Sanity validation tests for tests/golden_verdicts.json."""

import copy
import json
from pathlib import Path
import unittest


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"
EXPECTED_SAVER_IDS = {f"S{i}" for i in range(1, 10)}
KNOWN_CHECKER_KINDS = {"replace", "log6", "log7"}
MODEL_VERDICTS = {"SAFE", "UNSAFE"}
COMBINED_VERDICTS = {"SAFE", "DEPENDS ON FILESYSTEM", "UNSAFE"}
PER_MODEL_KEYS = ("strict", "relaxed", "strict_torn", "relaxed_torn")
COMBINED_KEYS = ("verdict", "verdict_torn")
EXPECTED_PROP_KEYS = set(PER_MODEL_KEYS) | set(COMBINED_KEYS)
HEX_DIGITS = set("0123456789abcdefABCDEF")


def _combined_verdict(strict, relaxed):
    """Return the combined verdict defined by docs/MODEL.md rule M8.2."""
    if strict == "UNSAFE":
        return "UNSAFE"
    if relaxed == "UNSAFE":
        return "DEPENDS ON FILESYSTEM"
    return "SAFE"


def _check_hex_values(obj, location):
    """Recursively verify every {'hex': ...} mapping holds valid even-length hex."""
    if isinstance(obj, dict):
        if "hex" in obj:
            raw = obj["hex"]
            if not isinstance(raw, str):
                raise ValueError(f"{location}: hex value must be a string")
            if len(raw) % 2 != 0 or any(ch not in HEX_DIGITS for ch in raw):
                raise ValueError(f"{location}: invalid hex string {raw!r}")
            bytes.fromhex(raw)
        for key, value in obj.items():
            _check_hex_values(value, f"{location}.{key}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_hex_values(item, f"{location}[{idx}]")


def validate_golden(data):
    """Validate golden_verdicts.json structure, hex fields, and M8.2 verdict rules."""
    if not isinstance(data, dict):
        raise ValueError("golden file root must be a JSON object")
    if data.get("schema") != "blackoutpy-golden-1":
        raise ValueError(f"unexpected schema: {data.get('schema')!r}")

    savers = data.get("savers")
    if not isinstance(savers, list):
        raise ValueError("savers must be a list")

    ids = [entry.get("id") for entry in savers if isinstance(entry, dict)]
    if len(ids) != len(savers) or len(ids) != len(set(ids)) or set(ids) != EXPECTED_SAVER_IDS:
        raise ValueError(f"saver ids must be exactly S1..S9, got {ids!r}")

    for saver in savers:
        sid = saver["id"]
        for field in ("title", "source"):
            val = saver.get(field)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"{sid}: {field} must be a non-empty string")

        oplog = saver.get("oplog")
        if (
            not isinstance(oplog, dict)
            or not isinstance(oplog.get("setup"), dict)
            or not isinstance(oplog.get("calls"), list)
        ):
            raise ValueError(f"{sid}: oplog must contain dict setup and list calls")

        if not isinstance(saver.get("observes"), list):
            raise ValueError(f"{sid}: observes must be a list")

        checker = saver.get("checker")
        if not isinstance(checker, dict) or checker.get("kind") not in KNOWN_CHECKER_KINDS:
            kind = checker.get("kind") if isinstance(checker, dict) else None
            raise ValueError(f"{sid}: unknown checker kind {kind!r}")

        _check_hex_values(saver, sid)

        expected = saver.get("expected")
        if not isinstance(expected, dict) or not expected:
            raise ValueError(f"{sid}: expected must be a non-empty dict")

        for prop, verdicts in expected.items():
            if not isinstance(verdicts, dict):
                raise ValueError(f"{sid}.expected.{prop}: must be a dict")
            if set(verdicts.keys()) != EXPECTED_PROP_KEYS:
                raise ValueError(
                    f"{sid}.expected.{prop}: keys must be {sorted(EXPECTED_PROP_KEYS)!r}, "
                    f"got {sorted(verdicts.keys())!r}"
                )
            for key in PER_MODEL_KEYS:
                value = verdicts[key]
                if value not in MODEL_VERDICTS:
                    raise ValueError(
                        f"{sid}.expected.{prop}.{key}: invalid model verdict {value!r}"
                    )
            for key in COMBINED_KEYS:
                value = verdicts[key]
                if value not in COMBINED_VERDICTS:
                    raise ValueError(
                        f"{sid}.expected.{prop}.{key}: invalid verdict {value!r}"
                    )
            computed = _combined_verdict(verdicts["strict"], verdicts["relaxed"])
            if verdicts["verdict"] != computed:
                raise ValueError(
                    f"{sid}.expected.{prop}.verdict: got {verdicts['verdict']!r}, "
                    f"expected {computed!r} from strict={verdicts['strict']!r} "
                    f"and relaxed={verdicts['relaxed']!r}"
                )
            computed_torn = _combined_verdict(verdicts["strict_torn"], verdicts["relaxed_torn"])
            if verdicts["verdict_torn"] != computed_torn:
                raise ValueError(
                    f"{sid}.expected.{prop}.verdict_torn: got {verdicts['verdict_torn']!r}, "
                    f"expected {computed_torn!r} from strict_torn={verdicts['strict_torn']!r} "
                    f"and relaxed_torn={verdicts['relaxed_torn']!r}"
                )


class GoldenFileTests(unittest.TestCase):
    """Validate tests/golden_verdicts.json and confirm invalid copies are rejected."""

    def setUp(self):
        """Load the committed golden verdict fixture."""
        self.data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))

    def test_committed_golden_file_is_valid(self):
        """Ensure tests/golden_verdicts.json satisfies schema, hex, and M8.2 checks."""
        validate_golden(self.data)

    def test_invalid_verdict_string_fails_validation(self):
        """Ensure an invalid verdict string causes validate_golden to fail."""
        bad = copy.deepcopy(self.data)
        bad["savers"][0]["expected"]["atomicity"]["strict"] = "MAYBE"
        with self.assertRaises(ValueError):
            validate_golden(bad)

    def test_contradictory_combined_verdict_fails_validation(self):
        """Ensure a combined verdict contradicting strict/relaxed fails validation."""
        bad = copy.deepcopy(self.data)
        bad["savers"][2]["expected"]["atomicity"]["verdict"] = "SAFE"
        with self.assertRaises(ValueError):
            validate_golden(bad)

    def test_changed_torn_column_fails_validation(self):
        """Ensure altering a torn column so it contradicts verdict_torn fails validation."""
        bad = copy.deepcopy(self.data)
        s6 = next(s for s in bad["savers"] if s["id"] == "S6")
        s6["expected"]["atomicity"]["strict_torn"] = "UNSAFE"
        with self.assertRaises(ValueError):
            validate_golden(bad)

    def test_s6_torn_verdict_differs_from_untorn_M8_6(self):
        """Ensure S6 atomicity reads SAFE without torn and DEPENDS ON FILESYSTEM with torn."""
        s6 = next(s for s in self.data["savers"] if s["id"] == "S6")
        self.assertEqual(s6["expected"]["atomicity"]["verdict"], "SAFE")
        self.assertEqual(s6["expected"]["atomicity"]["verdict_torn"], "DEPENDS ON FILESYSTEM")


if __name__ == "__main__":
    unittest.main()
