"""Tests for built-in checkers in blackoutpy.checks and explore() dict support."""

import json
import os
import unittest

import blackoutpy
from blackoutpy import (
    explore,
    is_prefix_of,
    no_zero_filled_tail,
    old_or_new,
    records_acked,
    valid_json,
)


class BuiltinChecksTests(unittest.TestCase):
    """Verify return/exception semantics for all built-in checkers and explore(check=dict)."""

    def test_exports_present_on_package_root(self):
        """All built-in checkers are exported from blackoutpy."""
        for name in ("old_or_new", "valid_json", "is_prefix_of", "no_zero_filled_tail", "records_acked"):
            self.assertTrue(hasattr(blackoutpy, name), msg=f"missing export {name}")

    def test_old_or_new_and_valid_json(self):
        """old_or_new accepts old/new and rejects other/missing; valid_json checks syntax."""
        def save_good(root):
            d = os.path.join(root, "d")
            tmp = os.path.join(d, "tmp")
            target = os.path.join(d, "state.json")
            with open(tmp, "wb") as fh:
                fh.write(json.dumps({"v": 2}).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            dfd = os.open(d, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        def _load_json(path):
            with open(path, "rb") as fh:
                return json.loads(fh.read().decode("utf-8"))

        setup = {"dirs": ["d"], "files": {"d/state.json": json.dumps({"v": 1}).encode("utf-8")}}
        res = explore(
            save_good,
            {
                "OLD_OR_NEW": old_or_new("d/state.json", {"v": 1}, {"v": 2}, loader=_load_json),
                "VALID_JSON": valid_json("d/state.json"),
                "NO_TAIL": no_zero_filled_tail("d/state.json"),
                "WRONG_VAL": old_or_new("d/state.json", {"v": 1}, {"v": 99}, loader=_load_json),
            },
            setup=setup,
        )
        self.assertEqual(res.verdicts["OLD_OR_NEW"].text, "SAFE")
        self.assertEqual(res.verdicts["VALID_JSON"].text, "SAFE")
        self.assertEqual(res.verdicts["NO_TAIL"].text, "SAFE")
        self.assertEqual(res.verdicts["WRONG_VAL"].text, "UNSAFE")

    def test_no_zero_filled_tail_and_valid_json_reject_bad_bytes(self):
        """no_zero_filled_tail and valid_json report violation strings on bad contents."""
        def write_bad(root):
            with open(os.path.join(root, "bad"), "wb") as fh:
                fh.write(b"{bad\x00\x00")

        res = explore(
            write_bad,
            {
                "JSON": valid_json("bad"),
                "TAIL": no_zero_filled_tail("bad", min_run=2),
            },
            setup={"files": {"bad": b"{bad\x00\x00"}},
        )
        self.assertEqual(res.verdicts["JSON"].status, "UNSAFE")
        self.assertIsInstance(res.violation_messages["JSON"], str)
        self.assertTrue(res.violation_messages["JSON"])
        self.assertEqual(res.verdicts["TAIL"].status, "UNSAFE")
        self.assertIn("zero", res.violation_messages["TAIL"].lower())

    def test_is_prefix_of_and_records_acked_direct(self):
        """is_prefix_of checks prefixes; records_acked enforces acknowledged records."""
        def _fake_reader_ok(_p):
            return [b"r0"]

        def _fake_reader_full(_p):
            return [b"r0", b"r1"]

        def _fake_reader_bad(_p):
            return [b"r0", b"corrupt"]

        pref_ok = is_prefix_of("log", _fake_reader_ok, [b"r0", b"r1"])
        pref_bad = is_prefix_of("log", _fake_reader_bad, [b"r0", b"r1"])
        self.assertIs(pref_ok("/unused", frozenset()), True)
        self.assertIsInstance(pref_bad("/unused", frozenset()), str)

        dur_ok = records_acked("log", _fake_reader_ok, [b"r0", b"r1"])
        self.assertIs(dur_ok("/unused", frozenset()), True)
        self.assertIsInstance(dur_ok("/unused", frozenset(["new"])), str)
        dur_full = records_acked("log", _fake_reader_full, [b"r0", b"r1"])
        self.assertIs(dur_full("/unused", frozenset(["new"])), True)


if __name__ == "__main__":
    unittest.main()
