"""Real-code tests for S2, S6, S7, S8 oplogs, golden verdict columns, and bad-reader control."""

import json
import os
from pathlib import Path
import time
import unittest
import zlib

from blackoutpy import explore, is_prefix_of, old_or_new, records_acked, run_recorded
import golden_savers


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"


def _combine_verdict(strict_v, relaxed_v):
    if strict_v == "UNSAFE":
        return "UNSAFE"
    if relaxed_v == "UNSAFE":
        return "DEPENDS ON FILESYSTEM"
    return "SAFE"


def _read_log6(path):
    """Length-prefixed reader with no checksum; stops on length 0 or short record."""
    with open(path, "rb") as fh:
        data = fh.read()
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        length = int.from_bytes(data[pos : pos + 4], "big")
        pos += 4
        if length == 0 or total - pos < length:
            break
        records.append(data[pos : pos + length])
        pos += length
    return records


def _read_log7(path):
    """Length-prefixed CRC32 reader; stops on length 0, short record, or bad CRC32."""
    with open(path, "rb") as fh:
        data = fh.read()
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        raw_len = data[pos : pos + 4]
        length = int.from_bytes(raw_len, "big")
        pos += 4
        if length == 0 or total - pos < length + 4:
            break
        payload = data[pos : pos + length]
        expected_crc = int.from_bytes(data[pos + length : pos + length + 4], "big")
        actual_crc = zlib.crc32(raw_len + payload) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            break
        records.append(payload)
        pos += length + 4
    return records


def _read_log7_buggy_accepts_zero_tail(path):
    """Known-bad control reader for S7: ignores CRC32 so a zero-filled tail is accepted."""
    with open(path, "rb") as fh:
        data = fh.read()
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        length = int.from_bytes(data[pos : pos + 4], "big")
        pos += 4
        if length == 0 or total - pos < length + 4:
            break
        records.append(data[pos : pos + length])
        pos += length + 4
    return records


def _run_matrix(save_fn, setup, checks):
    actual = {"atomicity": {}, "durability": {}}
    for torn, suffix in ((False, ""), (True, "_torn")):
        res = explore(save_fn, checks, setup=setup, model="both", torn=torn)
        # Re-run single-model to capture strict and relaxed columns explicitly.
        res_s = explore(save_fn, checks, setup=setup, model="strict", torn=torn)
        res_r = explore(save_fn, checks, setup=setup, model="relaxed", torn=torn)
        for prop_key, name in (("atomicity", "ATOMICITY"), ("durability", "DURABILITY")):
            sv = res_s.verdicts[name].status
            rv = res_r.verdicts[name].status
            actual[prop_key][f"strict{suffix}"] = sv
            actual[prop_key][f"relaxed{suffix}"] = rv
            actual[prop_key][f"verdict{suffix}"] = _combine_verdict(sv, rv)
            expected_comb = _combine_verdict(sv, rv)
            if res.verdicts[name].text != expected_comb:
                raise AssertionError(
                    f"{name}{suffix}: explore combined {res.verdicts[name].text!r} != {expected_comb!r}"
                )
    return actual


class GoldenSaversRealCodeTests(unittest.TestCase):
    """Real Python savers S2, S6, S7, S8 reproduce golden oplogs and every verdict column."""

    def test_oplogs_match_golden_for_s2_s6_s7_s8(self):
        """run_recorded on s2_save, s6_save, s7_save, s8_save equals tests/golden_verdicts.json."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for sid in ("S2", "S6", "S7", "S8"):
            with self.subTest(saver=sid):
                entry = next(s for s in data["savers"] if s["id"] == sid)
                setup = entry["oplog"]["setup"]
                files = {p: bytes.fromhex(v["hex"]) for p, v in setup["files"].items()}
                run = run_recorded(golden_savers.SAVERS[sid], dirs=setup["dirs"], files=files)
                self.assertEqual(
                    json.dumps(run.oplog, sort_keys=True),
                    json.dumps(entry["oplog"], sort_keys=True),
                )

    def test_verdict_columns_match_golden_for_s2_s6_s7_s8(self):
        """Real savers with built-in checkers match all 6 verdict columns for S2, S6, S7, S8."""
        start = time.monotonic()
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for sid in ("S2", "S6", "S7", "S8"):
            entry = next(s for s in data["savers"] if s["id"] == sid)
            setup_raw = entry["oplog"]["setup"]
            setup = {
                "dirs": setup_raw["dirs"],
                "files": {p: bytes.fromhex(v["hex"]) for p, v in setup_raw["files"].items()},
            }
            if sid == "S2":
                def _raw_read(p):
                    with open(p, "rb") as fh:
                        return fh.read()

                def _dur_s2(root, acked):
                    if "new" not in acked:
                        return True
                    full = os.path.join(root, "d", "settings")
                    try:
                        return _raw_read(full) == golden_savers.NEW_CONTENT
                    except FileNotFoundError:
                        return "missing"

                checks = {
                    "ATOMICITY": old_or_new(
                        "d/settings",
                        golden_savers.OLD_CONTENT,
                        golden_savers.NEW_CONTENT,
                        loader=_raw_read,
                    ),
                    "DURABILITY": _dur_s2,
                }
            else:
                reader = _read_log6 if sid == "S6" else _read_log7
                recs = [golden_savers.RECORD_0, golden_savers.RECORD_1]
                checks = {
                    "ATOMICITY": is_prefix_of("d/log", reader, recs),
                    "DURABILITY": records_acked("d/log", reader, recs),
                }
            with self.subTest(saver=sid):
                actual = _run_matrix(golden_savers.SAVERS[sid], setup, checks)
                self.assertEqual(actual, entry["expected"])
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 20.0, msg=f"S2/S6/S7/S8 matrix took {elapsed:.2f}s")

    def test_known_bad_reader_control_flips_s7_to_unsafe(self):
        """A buggy S7 reader ignoring CRC32 flips S7 atomicity from SAFE to UNSAFE with torn on."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        entry = next(s for s in data["savers"] if s["id"] == "S7")
        setup_raw = entry["oplog"]["setup"]
        setup = {
            "dirs": setup_raw["dirs"],
            "files": {p: bytes.fromhex(v["hex"]) for p, v in setup_raw["files"].items()},
        }
        recs = [golden_savers.RECORD_0, golden_savers.RECORD_1]
        good = explore(
            golden_savers.s7_save,
            {"ATOMICITY": is_prefix_of("d/log", _read_log7, recs)},
            setup=setup,
            model="relaxed",
            torn=True,
        )
        bad = explore(
            golden_savers.s7_save,
            {"ATOMICITY": is_prefix_of("d/log", _read_log7_buggy_accepts_zero_tail, recs)},
            setup=setup,
            model="relaxed",
            torn=True,
        )
        self.assertEqual(good.verdicts["ATOMICITY"].status, "SAFE")
        self.assertEqual(bad.verdicts["ATOMICITY"].status, "UNSAFE")


if __name__ == "__main__":
    unittest.main()
