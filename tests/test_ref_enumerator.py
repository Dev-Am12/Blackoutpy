"""Acceptance checks for the independent declarative reference enumerator."""

import copy
import contextlib
import importlib.util
import io
import itertools
import json
import random
import struct
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "ref_enumerator", ROOT / "tools" / "ref_enumerator.py")
ref_enumerator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ref_enumerator)


def _bytes(value):
    return bytes.fromhex(value["hex"])


def _records(image, kind):
    if image is None:
        return []
    result = []
    pos = 0
    while pos + 4 <= len(image):
        header = image[pos:pos + 4]
        size = int.from_bytes(header, "big")
        if not size:
            break
        end = pos + 4 + size
        tail = end + (4 if kind == "log7" else 0)
        if tail > len(image):
            break
        payload = image[pos + 4:end]
        if kind == "log7":
            actual = int.from_bytes(image[end:tail], "big")
            if actual != zlib.crc32(header + payload):
                break
        result.append(payload)
        pos = tail
    return result


def _check(image, checker, acked, observes):
    value = image[observes.index(checker["target"])]
    present = value is not None
    acknowledged = "new" in acked
    if checker["kind"] == "replace":
        old, new = _bytes(checker["old"]), _bytes(checker["new"])
        return (present and value in (old, new),
                not acknowledged or (present and value == new))
    records = _records(value, checker["kind"])
    expected = [_bytes(item) for item in checker["records"]]
    return (records in (expected[:1], expected),
            not acknowledged or records == expected)


def _verdict(images, oplog, checker, observes, property_name):
    failed = False
    for k, worlds in enumerate(images):
        acked = {call["token"] for call in oplog.get("calls", [])[:k]
                 if call["call"] == "ack"}
        for image in worlds:
            atomic, durable = _check(image, checker, acked, observes)
            if property_name == "atomicity" and not atomic:
                failed = True
            if property_name == "durability" and not durable:
                failed = True
    return not failed


def _expected_golden(saver, property_name, model):
    return saver["expected"][property_name][model] == "SAFE"


def _combined_verdict(strict_ok, relaxed_ok):
    if not strict_ok:
        return "UNSAFE"
    if not relaxed_ok:
        return "DEPENDS ON FILESYSTEM"
    return "SAFE"


class ReferenceGoldenTests(unittest.TestCase):
    """Check all gallery verdict columns against observed image sets."""

    def test_gallery_golden_columns(self):
        golden = json.loads((ROOT / "tests" / "golden_verdicts.json").read_text(
            encoding="utf-8"))
        for saver in golden["savers"]:
            with self.subTest(saver=saver["id"]):
                oplog = saver["oplog"]
                observes = saver["observes"]
                images = {
                    (model, torn): ref_enumerator.reference_images(
                        oplog, observes, model, torn)
                    for model, torn in (("strict", False), ("relaxed", False),
                                        ("strict", True), ("relaxed", True))
                }
                checker = saver["checker"]
                for model in ("strict", "relaxed"):
                    for torn in (False, True):
                        column = model + ("_torn" if torn else "")
                        for property_name in ("atomicity", "durability"):
                            got = _verdict(images[(model, torn)], oplog, checker,
                                           observes, property_name)
                            self.assertEqual(
                                got, _expected_golden(saver, property_name, column))
                for property_name in ("atomicity", "durability"):
                    strict = _expected_golden(saver, property_name, "strict")
                    relaxed = _expected_golden(saver, property_name, "relaxed")
                    strict_torn = _expected_golden(
                        saver, property_name, "strict_torn")
                    relaxed_torn = _expected_golden(
                        saver, property_name, "relaxed_torn")
                    self.assertEqual(
                        saver["expected"][property_name]["verdict"],
                        _combined_verdict(strict, relaxed))
                    self.assertEqual(
                        saver["expected"][property_name]["verdict_torn"],
                        _combined_verdict(strict_torn, relaxed_torn))

    def test_golden_comparison_rejects_a_flipped_torn_column(self):
        golden = json.loads((ROOT / "tests" / "golden_verdicts.json").read_text(
            encoding="utf-8"))
        self.assertTrue(ref_enumerator._evaluate_golden(golden))
        broken = copy.deepcopy(golden)
        expected = broken["savers"][0]["expected"]["atomicity"]
        expected["strict_torn"] = "SAFE" if expected["strict_torn"] == "UNSAFE" else "UNSAFE"
        self.assertFalse(ref_enumerator._evaluate_golden(broken))
        with contextlib.redirect_stdout(io.StringIO()):
            with patch.object(ref_enumerator, "_golden", return_value=golden):
                self.assertEqual(ref_enumerator.main(["--golden", "unused"]), 0)
            with patch.object(ref_enumerator, "_golden", return_value=broken):
                self.assertEqual(ref_enumerator.main(["--golden", "unused"]), 1)


def _log(setup=None, calls=()):
    return {"setup": setup or {"dirs": [], "files": {}}, "calls": list(calls)}


class ReferenceHandCases(unittest.TestCase):
    """Check small hand-derived images for the model's state rules."""

    def test_worked_example(self):
        oplog = _log({"dirs": ["d"], "files": {"d/settings": {"hex": "4f4c44"}}}, [
            {"call": "create", "path": "d/tmp", "inode": 2},
            {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "4e4557"}},
            {"call": "rename", "src": "d/tmp", "dst": "d/settings"},
            {"call": "ack", "token": "new"},
        ])
        worlds = ref_enumerator.reference_images(oplog, ["d/settings"], "relaxed", False)
        self.assertEqual(worlds[3], {(b"OLD",), (b"",), (b"\x00\x00\x00",), (b"NEW",)})

    def test_failed_fsync_loses_covered_write(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
            {"call": "fsync", "inode": 1, "fail": True},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", False)[2], {(b"A",)})

    def test_strict_torn_write_candidate(self):
        data = b"B" * 1024
        oplog = _log({"files": {"f": {"hex": (b"A" * 1024).hex()}}}, [
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": data.hex()}},
        ])
        images = ref_enumerator.reference_images(oplog, ["f"], "strict", True)[1]
        self.assertIn((b"B" * 512 + b"A" * 512,), images)

    def test_relaxed_torn_write_candidate(self):
        data = b"B" * 1024
        oplog = _log({"files": {"f": {"hex": (b"A" * 1024).hex()}}}, [
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": data.hex()}},
        ])
        images = ref_enumerator.reference_images(oplog, ["f"], "relaxed", True)[1]
        self.assertIn((b"B" * 512 + b"A" * 512,), images)

    def test_rename_over_existing_replaces_one_name_atomically(self):
        oplog = _log({"files": {"old": {"hex": "41"}, "new": {"hex": "42"}}}, [
            {"call": "rename", "src": "old", "dst": "new"},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["old", "new"], "relaxed", False)[1],
            {(b"A", b"B"), (None, b"A")})

    def test_rename_source_equal_to_destination_keeps_the_name(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "rename", "src": "f", "dst": "f"},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", False)[1], {(b"A",)})

    def test_write_and_truncate_are_legal_after_unlink(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "unlink", "path": "f"},
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
            {"call": "truncate", "inode": 1, "size": 2},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", False)[3],
            {(None,), (b"A",), (b"B",), (b"A\x00",), (b"B\x00",)})

    def test_listing_observes_names_without_contents(self):
        oplog = _log({"dirs": ["d"], "files": {"d/a": {"hex": "41"}}}, [
            {"call": "create", "path": "d/b", "inode": 2},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, [{"list": "d"}], "relaxed", False)[1],
            {(('a',),), (('a', 'b'),)})

    def test_write_extension_size_can_persist_without_data(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 1, "data": {"hex": "42"}},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", False)[1], {(b"A",), (b"A\x00",), (b"AB",)})

    def test_uncovered_write_beyond_size_is_invisible(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 4, "data": {"hex": "42"}},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", False)[1],
            {(b"A",), (b"A\x00\x00\x00\x00",), (b"A\x00\x00\x00B",)})

    def test_truncate_growth_zero_fills(self):
        oplog = _log({"files": {"f": {"hex": "4142"}}}, [
            {"call": "truncate", "inode": 1, "size": 4},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "strict", False)[1], {(b"AB",), (b"AB\x00\x00",)})

    def test_empty_write_emits_no_micro_operation(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 7, "data": {"hex": ""}},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", True)[1], {(b"A",)})

    def test_fsync_forces_data_but_not_name(self):
        oplog = _log({"dirs": ["d"]}, [
            {"call": "create", "path": "d/f", "inode": 1},
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "41"}},
            {"call": "fsync", "inode": 1},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["d/f"], "relaxed", False)[3], {(None,), (b"A",)})

    def test_directory_barrier_forces_name(self):
        oplog = _log({"dirs": ["d"]}, [
            {"call": "create", "path": "d/f", "inode": 1},
            {"call": "fsyncdir", "path": "d"},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["d/f"], "strict", False)[2], {(b"",)})

    def test_unlink_keeps_inode_bytes_but_removes_observed_name(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "unlink", "path": "f"},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "strict", False)[1], {(None,), (b"A",)})

    def test_failed_fsync_then_new_write_only_new_write_can_persist(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
            {"call": "fsync", "inode": 1, "fail": True},
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "43"}},
        ])
        self.assertEqual(ref_enumerator.reference_images(
            oplog, ["f"], "relaxed", False)[3], {(b"A",), (b"C",)})


class ReferenceMetaTests(unittest.TestCase):
    """Check model inclusions and a deliberately broken forced-unit control."""

    def test_subset_property_for_seeded_small_logs(self):
        rng = random.Random(9317)
        for case in range(200):
            initial = bytes(rng.randrange(65, 69) for _ in range(rng.randrange(1, 5)))
            calls = []
            for _ in range(rng.randrange(1, 4)):
                calls.append({"call": "write", "inode": 1,
                              "offset": rng.randrange(len(initial)),
                              "data": {"hex": bytes([rng.randrange(65, 69)]).hex()}})
            calls.append({"call": "fsync", "inode": 1})
            oplog = _log({"files": {"f": {"hex": initial.hex()}}}, calls)
            strict = ref_enumerator.reference_images(oplog, ["f"], "strict", False)
            relaxed = ref_enumerator.reference_images(oplog, ["f"], "relaxed", False)
            relaxed_torn = ref_enumerator.reference_images(oplog, ["f"], "relaxed", True)
            strict_torn = ref_enumerator.reference_images(oplog, ["f"], "strict", True)
            for k in range(len(strict)):
                with self.subTest(case=case, point=k):
                    self.assertLessEqual(strict[k], relaxed[k])
                    self.assertLessEqual(relaxed[k], relaxed_torn[k])
                    self.assertLessEqual(strict[k], strict_torn[k])

    def test_world_count_precedes_image_deduplication(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "43"}},
        ])
        self.assertEqual(ref_enumerator.reference_world_count(
            oplog, 2, "relaxed", False), 4)

    def test_too_many_candidate_sets_raise_before_enumeration(self):
        oplog = _log({"files": {"f": {"hex": "41"}}}, [
            {"call": "write", "inode": 1, "offset": 0,
             "data": {"hex": bytes([66 + index]).hex()}}
            for index in range(17)
        ])
        with self.assertRaises(ref_enumerator.TooManyWorlds):
            ref_enumerator.reference_world_count(oplog, 17, "relaxed", False)

    def test_ignoring_forced_units_is_caught_by_golden_control(self):
        golden = json.loads((ROOT / "tests" / "golden_verdicts.json").read_text(
            encoding="utf-8"))
        original = ref_enumerator._enumerate_choices

        def ignoring_forced(units, torn, model):
            if model != "relaxed":
                return original(units, torn, model)
            choices = []
            for unit in units:
                options = [None, "full"]
                if torn and unit["tear"]:
                    options.extend(ref_enumerator._tear_points(unit["members"][0]))
                choices.append(options)
            return list(itertools.product(*choices))

        found_wrong_golden_column = False
        with patch.object(ref_enumerator, "_enumerate_choices", ignoring_forced):
            for saver in golden["savers"]:
                if not any(call["call"] in ("fsync", "fdatasync", "fsyncdir")
                           for call in saver["oplog"]["calls"]):
                    continue
                images = ref_enumerator.reference_images(
                    saver["oplog"], saver["observes"], "relaxed", False)
                verdict = _verdict(images, saver["oplog"], saver["checker"],
                                   saver["observes"],
                                   "atomicity")
                expected = _expected_golden(saver, "atomicity", "relaxed")
                if verdict != expected:
                    found_wrong_golden_column = True
                    break
        self.assertTrue(found_wrong_golden_column)


if __name__ == "__main__":
    unittest.main()
