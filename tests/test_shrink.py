"""Tests for ddmin shrinker, legality, brute-force minimality, controls, and cap (step 3.5)."""

import json
import os
from pathlib import Path
import unittest

from blackoutpy.enumerate import check_property
from blackoutpy.explore import explore_properties
from blackoutpy.model import load_oplog
from blackoutpy.report import build_saver_report
from blackoutpy.session import VIRTUAL_ROOT, RecordedRun
from blackoutpy.shrink import DEFAULT_SHRINK_CAP, is_legal_world, shrink_world
from blackoutpy.vfs import Vfs
from blackoutpy.worlds import World, acked_tokens, build_units, list_worlds, observe
import gallery_checkers
from tools import ref_enumerator


REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_PATH = REPO_ROOT / "tests" / "golden_verdicts.json"


def _removable_candidates(log, k, world, model, torn):
    """Yield every legal world obtained by removing one unforced unit from world."""
    units = build_units(log, k)
    by_id = {op.op_id: torn_at for op, torn_at in world.choices}
    for unit in units:
        if unit.forced:
            continue
        op_ids = {op.op_id for op in unit.ops}
        if not any(oid in by_id for oid in op_ids):
            continue
        reduced = tuple((op, ta) for op, ta in world.choices if op.op_id not in op_ids)
        cand = World(crash_point=k, choices=reduced)
        if is_legal_world(log, k, cand, model, torn=torn):
            yield cand


def _check_saver_fn(checker_spec):
    from blackoutpy.model import ABSENT

    def _fn(image, acked):
        a_ok, d_ok = gallery_checkers.check_image(checker_spec, image, acked, ABSENT)
        return a_ok, d_ok

    return _fn


class ShrinkTests(unittest.TestCase):
    """Acceptance A to E for blackoutpy.shrink and integration with explore_properties."""

    def test_A_one_minimality_and_B_brute_force_on_golden_savers(self):
        """Every failing S1..S8 model/property is 1-minimal and matches brute-force minimum."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for saver in data["savers"]:
            if saver["id"] == "S9":
                continue
            log = load_oplog(saver["oplog"])
            observes = saver["observes"]
            checker_fn = _check_saver_fn(saver["checker"])
            for model in ("strict", "relaxed"):
                for torn in (False, True):
                    for prop_idx, prop_name in enumerate(("ATOMICITY", "DURABILITY")):
                        def _prop_check(img, acked, _fn=checker_fn, _i=prop_idx):
                            return _fn(img, acked)[_i]

                        verdict = check_property(log, model, observes, _prop_check, torn=torn)
                        if verdict.status != "FAIL":
                            continue
                        k = verdict.crash_point
                        acked = acked_tokens(log, k)

                        def _still_fails(w, _l=log, _obs=observes, _pc=_prop_check, _a=acked):
                            return not _pc(observe(_l, w, _obs), _a)

                        res = shrink_world(log, k, verdict.failing_world, model, torn, _still_fails)
                        with self.subTest(saver=saver["id"], model=model, torn=torn, prop=prop_name):
                            self.assertFalse(res.hit_cap)
                            self.assertTrue(is_legal_world(log, k, res.world, model, torn=torn))
                            self.assertTrue(_still_fails(res.world))
                            # A: 1-minimality (no single unforced unit removal still fails).
                            for cand in _removable_candidates(log, k, res.world, model, torn):
                                self.assertFalse(
                                    _still_fails(cand),
                                    msg=f"not 1-minimal: removing unit left failing {cand}",
                                )
                            # B: Verify shrunk image is legal per ref_enumerator and size equals brute-force min.
                            ref_imgs = ref_enumerator.reference_images(
                                saver["oplog"], observes, model, torn
                            )[k]
                            self.assertIn(observe(log, res.world, observes), ref_imgs)
                            brute_sizes = [
                                len(w.choices)
                                for w in list_worlds(log, k, model, torn=torn)
                                if not _prop_check(observe(log, w, observes), acked)
                            ]
                            self.assertTrue(brute_sizes)
                            self.assertEqual(
                                len(res.world.choices),
                                min(brute_sizes),
                                msg=(
                                    f"shrunk size {len(res.world.choices)} != brute-force min "
                                    f"{min(brute_sizes)}"
                                ),
                            )

    def test_C_strict_legality_prefix_on_s3_and_hand_log(self):
        """Strict shrunk failing world is always a legal prefix (S3 and hand-made multi-op log)."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        s3 = next(s for s in data["savers"] if s["id"] == "S3")
        log_s3 = load_oplog(s3["oplog"])
        obs_s3 = s3["observes"]
        ck_s3 = _check_saver_fn(s3["checker"])
        v_s3 = check_property(
            log_s3, "strict", obs_s3, lambda img, ack: ck_s3(img, ack)[1], torn=False
        )
        self.assertEqual(v_s3.status, "FAIL")
        res_s3 = shrink_world(
            log_s3,
            v_s3.crash_point,
            v_s3.failing_world,
            "strict",
            False,
            lambda w: not ck_s3(observe(log_s3, w, obs_s3), v_s3.acked)[1],
        )
        self.assertTrue(is_legal_world(log_s3, v_s3.crash_point, res_s3.world, "strict", torn=False))

        # Hand-made strict log with 4 independent unforced writes; check rejects empty or non-prefix.
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "41"}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
                {"call": "write", "inode": 1, "offset": 1, "data": {"hex": "43"}},
                {"call": "write", "inode": 1, "offset": 2, "data": {"hex": "44"}},
                {"call": "write", "inode": 1, "offset": 3, "data": {"hex": "45"}},
            ],
        }
        log = load_oplog(raw)
        obs = ["d/f"]
        k = 4
        units = build_units(log, k)
        full = World(crash_point=k, choices=tuple((u.ops[0], None) for u in units))
        # Non-prefix (only op 3) must be rejected as illegal under strict.
        non_prefix = World(crash_point=k, choices=((units[2].ops[0], None),))
        self.assertFalse(is_legal_world(log, k, non_prefix, "strict", torn=False))
        self.assertTrue(is_legal_world(log, k, non_prefix, "relaxed", torn=False))

        # Failing when write index 2 (3rd op) persisted: strict must keep prefix [0, 1, 2].
        target_id = units[2].ops[0].op_id

        def _fails_if_has_3rd(w):
            return any(op.op_id == target_id for op, _ in w.choices)

        shrunk_strict = shrink_world(log, k, full, "strict", False, _fails_if_has_3rd)
        self.assertTrue(is_legal_world(log, k, shrunk_strict.world, "strict", torn=False))
        self.assertEqual(len(shrunk_strict.world.choices), 3)

        shrunk_relaxed = shrink_world(log, k, full, "relaxed", False, _fails_if_has_3rd)
        self.assertTrue(is_legal_world(log, k, shrunk_relaxed.world, "relaxed", torn=False))
        self.assertEqual(len(shrunk_relaxed.world.choices), 1)
        self.assertEqual(shrunk_relaxed.world.choices[0][0].op_id, target_id)

    def test_D_always_false_predicate_returns_input_unchanged(self):
        """Control: an always-False predicate returns the input world unchanged."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        s3 = next(s for s in data["savers"] if s["id"] == "S3")
        log = load_oplog(s3["oplog"])
        k = len(log.calls)
        units = build_units(log, k)
        inp = World(crash_point=k, choices=tuple((op, None) for u in units for op in u.ops))
        res = shrink_world(log, k, inp, "relaxed", False, lambda _w: False)
        self.assertEqual(res.world, inp)
        self.assertFalse(res.hit_cap)

    def test_E_cap_returns_unshrunk_world_and_report_prints_note(self):
        """Hitting max_checks returns the smallest failing world confirmed so far and prints note."""
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "4141"}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
                {"call": "write", "inode": 1, "offset": 1, "data": {"hex": "43"}},
                {"call": "write", "inode": 1, "offset": 2, "data": {"hex": "44"}},
                {"call": "write", "inode": 1, "offset": 3, "data": {"hex": "45"}},
            ],
        }
        log = load_oplog(raw)
        k = 4
        units = build_units(log, k)
        inp = World(crash_point=k, choices=tuple((u.ops[0], None) for u in units))
        res = shrink_world(log, k, inp, "relaxed", False, lambda _w: True, max_checks=1)
        self.assertTrue(res.hit_cap)
        self.assertLess(len(res.world.choices), len(inp.choices))
        self.assertEqual(DEFAULT_SHRINK_CAP, 2000)

        # Verify report prints "shrink: stopped at <cap> checks" when explore_properties hits cap.
        recorded = RecordedRun(oplog=raw, root=VIRTUAL_ROOT, vfs=Vfs(dirs=("d",)), calls=list(raw["calls"]))
        exp = explore_properties(
            recorded,
            {"ATOMICITY": lambda _r, _a: "boom"},
            model="relaxed",
            torn=False,
            max_shrink_checks=1,
        )
        # Ensure we hit the cap on a multi-unit failing crash point by testing direct shrink cap note.
        rec = exp.verdicts["ATOMICITY"]
        self.assertFalse(rec.shrink_hit_cap)  # k=0 has 0 free units so shrinking stops instantly.
        # Force a k=5 failing verdict where truncate(4) + all 4 writes are required.
        raw_k5 = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "4141"}}},
            "calls": [
                {"call": "truncate", "inode": 1, "size": 4},
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
                {"call": "write", "inode": 1, "offset": 1, "data": {"hex": "43"}},
                {"call": "write", "inode": 1, "offset": 2, "data": {"hex": "44"}},
                {"call": "write", "inode": 1, "offset": 3, "data": {"hex": "45"}},
            ],
        }
        rec_k5 = RecordedRun(
            oplog=raw_k5, root=VIRTUAL_ROOT, vfs=Vfs(dirs=("d",)), calls=list(raw_k5["calls"])
        )
        exp_k5 = explore_properties(
            rec_k5,
            {
                "ATOMICITY": lambda root, _a: (
                    "saw BCDE"
                    if open(os.path.join(root, "d", "f"), "rb").read() == b"BCDE"
                    else True
                ),
                "DURABILITY": lambda _r, _a: True,
            },
            model="relaxed",
            torn=False,
            max_shrink_checks=1,
        )
        self.assertTrue(exp_k5.verdicts["ATOMICITY"].shrink_hit_cap)
        rep = build_saver_report("f", "p, v", "path,value", "detected", "load", b"AA", exp_k5)
        self.assertIn("shrink: stopped at 1 checks (smallest failing world confirmed so far)", rep.text)


if __name__ == "__main__":
    unittest.main()
