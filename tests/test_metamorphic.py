"""Metamorphic laws over seeded random logs from tools.diff_reference."""

import copy
import random
import unittest

import blackoutpy.enumerate as prod_enum
from blackoutpy.model import ABSENT, load_oplog
from tools.diff_reference import generate_oplog


SEED = 20261221
SAMPLE_LOGS = 40


def _rename_path(path):
    if path == "":
        return ""
    return "/".join(f"p_{part}" for part in path.split("/"))


def _rename_oplog_and_observes(oplog, observes):
    """Apply _rename_path consistently to setup, calls, and observes."""
    new_setup = {
        "dirs": [_rename_path(d) for d in oplog["setup"]["dirs"]],
        "files": {_rename_path(p): copy.deepcopy(v) for p, v in oplog["setup"]["files"].items()},
    }
    new_calls = []
    for call in oplog["calls"]:
        item = dict(call)
        if "path" in item:
            item["path"] = _rename_path(item["path"])
        if "src" in item:
            item["src"] = _rename_path(item["src"])
        if "dst" in item:
            item["dst"] = _rename_path(item["dst"])
        new_calls.append(item)
    new_obs = [
        {"list": _rename_path(o["list"])} if isinstance(o, dict) else _rename_path(o)
        for o in observes
    ]
    return {"setup": new_setup, "calls": new_calls}, new_obs


def _live_state_before(oplog, pos):
    """Return (live_inodes, live_dirs) valid after the first pos calls."""
    live_dirs = {"", *oplog["setup"]["dirs"]}
    inodes = list(range(1, len(oplog["setup"]["files"]) + 1))
    entries = {d: "dir" for d in oplog["setup"]["dirs"]}
    for p in oplog["setup"]["files"]:
        entries[p] = "file"
    for call in oplog["calls"][:pos]:
        kind = call["call"]
        if kind == "create":
            entries[call["path"]] = "file"
            inodes.append(call["inode"])
        elif kind == "mkdir":
            entries[call["path"]] = "dir"
            live_dirs.add(call["path"])
        elif kind == "unlink":
            entries.pop(call["path"], None)
        elif kind == "rmdir":
            entries.pop(call["path"], None)
            live_dirs.discard(call["path"])
        elif kind == "rename":
            val = entries.pop(call["src"], "file")
            entries[call["dst"]] = val
    return sorted(inodes), sorted(live_dirs)


def _insert_call(oplog, pos, new_call):
    out = copy.deepcopy(oplog)
    out["calls"].insert(pos, new_call)
    return out


class MetamorphicTests(unittest.TestCase):
    """Verify three persistence-model laws with known-bad controls."""

    def test_law_a_adding_barrier_never_adds_observed_images(self):
        """Adding a successful fsync or fsyncdir never introduces a new observed image."""
        rng = random.Random(SEED)
        checked = 0
        for idx in range(SAMPLE_LOGS):
            profile = "namespace" if idx % 2 else "mixed"
            oplog, observes = generate_oplog(rng, profile=profile)
            pos = rng.randint(0, len(oplog["calls"]))
            inodes, live_dirs = _live_state_before(oplog, pos)
            if inodes and rng.random() < 0.5:
                barrier = {"call": "fsync", "inode": rng.choice(inodes)}
            else:
                barrier = {"call": "fsyncdir", "path": rng.choice(live_dirs)}
            aug_oplog = _insert_call(oplog, pos, barrier)
            orig_log = load_oplog(oplog)
            aug_log = load_oplog(aug_oplog)
            for model in ("strict", "relaxed"):
                for torn in (False, True):
                    for k in range(len(orig_log.calls) + 1):
                        k_aug = k if k <= pos else k + 1
                        r_orig = prod_enum.enumerate_crash_point(
                            orig_log, k, model, observes, torn=torn
                        )
                        r_aug = prod_enum.enumerate_crash_point(
                            aug_log, k_aug, model, observes, torn=torn
                        )
                        if r_orig.search_label != "exhaustive" or r_aug.search_label != "exhaustive":
                            continue
                        checked += 1
                        self.assertTrue(
                            r_aug.images <= r_orig.images,
                            msg=f"law (a) violated log={idx} model={model} torn={torn} k={k} barrier={barrier}",
                        )
        self.assertGreater(checked, 100)

        # Known-bad control: removing the fsync before rename introduces an extra empty-file image.
        without_fsync = {
            "setup": {"dirs": ["d"], "files": {"d/s": {"hex": "4f4c44"}}},
            "calls": [
                {"call": "create", "path": "d/t", "inode": 2},
                {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "4e4557"}},
                {"call": "rename", "src": "d/t", "dst": "d/s"},
            ],
        }
        with_fsync = _insert_call(without_fsync, 2, {"call": "fsync", "inode": 2})
        imgs_no = prod_enum.enumerate_crash_point(load_oplog(without_fsync), 3, "relaxed", ["d/s"]).images
        imgs_yes = prod_enum.enumerate_crash_point(load_oplog(with_fsync), 4, "relaxed", ["d/s"]).images
        self.assertFalse(imgs_no <= imgs_yes, msg="control expected missing fsync to add an image")

    def test_law_b_consistent_rename_preserves_world_counts_and_verdicts(self):
        """Renaming every path consistently keeps world counts and verdicts identical."""
        rng = random.Random(SEED + 1)
        checked = 0
        for idx in range(SAMPLE_LOGS):
            profile = "namespace" if idx % 2 else "mixed"
            oplog, observes = generate_oplog(rng, profile=profile)
            ren_oplog, ren_obs = _rename_oplog_and_observes(oplog, observes)
            orig_log = load_oplog(oplog)
            ren_log = load_oplog(ren_oplog)

            def _checker(image, _acked):
                return all(item is not ABSENT for item in image)

            for model in ("strict", "relaxed"):
                for torn in (False, True):
                    for k in range(len(orig_log.calls) + 1):
                        c1 = prod_enum.world_count(orig_log, k, model, torn=torn)
                        c2 = prod_enum.world_count(ren_log, k, model, torn=torn)
                        self.assertEqual(c1, c2, msg=f"world_count mismatch log={idx} k={k}")
                    v1 = prod_enum.check_property(orig_log, model, observes, _checker, torn=torn)
                    v2 = prod_enum.check_property(ren_log, model, ren_obs, _checker, torn=torn)
                    self.assertEqual(v1.status, v2.status, msg=f"verdict mismatch log={idx}")
                    self.assertEqual(v1.crash_point, v2.crash_point, msg=f"crash_point mismatch log={idx}")
                    checked += 1
        self.assertGreater(checked, 100)

        # Known-bad control: renaming only observes breaks verdict preservation.
        base = {
            "setup": {"dirs": ["d"], "files": {"d/s": {"hex": "41"}}},
            "calls": [{"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}}],
        }
        v_good = prod_enum.check_property(
            load_oplog(base), "strict", ["d/s"], lambda img, _a: all(x is not ABSENT for x in img)
        )
        v_bad = prod_enum.check_property(
            load_oplog(base), "strict", ["p_d/p_s"], lambda img, _a: all(x is not ABSENT for x in img)
        )
        self.assertNotEqual(v_good.status, v_bad.status, msg="control expected mismatched rename to flip verdict")

    def test_law_c_empty_write_changes_no_image(self):
        """Inserting an empty write changes no observed image at any crash point."""
        rng = random.Random(SEED + 2)
        checked = 0
        for idx in range(SAMPLE_LOGS):
            profile = "namespace" if idx % 2 else "mixed"
            oplog, observes = generate_oplog(rng, profile=profile)
            pos = rng.randint(0, len(oplog["calls"]))
            inodes, _ = _live_state_before(oplog, pos)
            if not inodes:
                continue
            empty_write = {"call": "write", "inode": rng.choice(inodes), "offset": 0, "data": {"hex": ""}}
            aug_oplog = _insert_call(oplog, pos, empty_write)
            orig_log = load_oplog(oplog)
            aug_log = load_oplog(aug_oplog)
            for model in ("strict", "relaxed"):
                for torn in (False, True):
                    for k in range(len(orig_log.calls) + 1):
                        k_aug = k if k <= pos else k + 1
                        r_orig = prod_enum.enumerate_crash_point(
                            orig_log, k, model, observes, torn=torn
                        )
                        r_aug = prod_enum.enumerate_crash_point(
                            aug_log, k_aug, model, observes, torn=torn
                        )
                        if r_orig.search_label != "exhaustive" or r_aug.search_label != "exhaustive":
                            continue
                        checked += 1
                        self.assertEqual(
                            r_aug.images, r_orig.images,
                            msg=f"law (c) violated log={idx} model={model} torn={torn} k={k}",
                        )
        self.assertGreater(checked, 100)

        # Known-bad control: inserting a non-empty write changes the observed image set.
        base = {
            "setup": {"dirs": ["d"], "files": {"d/s": {"hex": "41"}}},
            "calls": [{"call": "ack", "token": "new"}],
        }
        nonempty = _insert_call(base, 0, {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "58"}})
        imgs_base = prod_enum.enumerate_crash_point(load_oplog(base), 1, "strict", ["d/s"]).images
        imgs_bad = prod_enum.enumerate_crash_point(load_oplog(nonempty), 2, "strict", ["d/s"]).images
        self.assertNotEqual(imgs_base, imgs_bad, msg="control expected non-empty write to change images")


if __name__ == "__main__":
    unittest.main()
