"""Tests for observation contract, read trap, taint, auto-expansion, and pruning (step 3.8)."""

import json
import ntpath
import os
import unittest

from blackoutpy import check_saver, explore
from blackoutpy.enumerate import check_property
from blackoutpy.errors import UsageError
from blackoutpy.explore import explore_properties
from blackoutpy.model import ABSENT, load_oplog
from blackoutpy.observe import classify_pruning
from blackoutpy.patch import map_path
from blackoutpy.session import VIRTUAL_ROOT, run_recorded
import gallery_checkers


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _save_s5_with_unrelated_log(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    log_path = os.path.join(dirpath, "audit.log")
    for idx in range(50):
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
        try:
            os.write(fd, f"{idx}\n".encode("ascii"))
        finally:
            os.close(fd)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _save_s1_with_bak(path, value):
    dirpath = os.path.dirname(path)
    bak = os.path.join(dirpath, "state.json.bak")
    if os.path.exists(path):
        with open(path, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
            dst.flush()
            os.fsync(dst.fileno())
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _load_with_bak_fallback(path):
    try:
        return _load_json(path)
    except Exception:
        bak = path + ".bak"
        return _load_json(bak)


def _save_s5_payload(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _save_s3_payload(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
    os.replace(tmp, path)


class ObservationContractTests(unittest.TestCase):
    """Acceptance A to F for observation contract, read trap, taint, and pruning."""

    def test_A_pruner_mutants_killed(self):
        """Mutants (prune everything, prune reachable, ignore taint) break golden/fallback checks."""
        from pathlib import Path

        golden = json.loads(
            (Path(__file__).resolve().parent / "golden_verdicts.json").read_text(encoding="utf-8")
        )
        s3 = next(s for s in golden["savers"] if s["id"] == "S3")
        log_s3 = load_oplog(s3["oplog"])
        obs_s3 = s3["observes"]
        ck_s3 = lambda img, ack: gallery_checkers.check_image(s3["checker"], img, ack, ABSENT)[0]

        real_v = check_property(log_s3, "relaxed", obs_s3, ck_s3, torn=False, pruner=classify_pruning)
        self.assertEqual(real_v.status, "FAIL")

        # Mutant 1: prune everything.
        def _prune_all(log, k, observes, *, has_recovery=False):
            del observes, has_recovery
            all_ids = frozenset(op.op_id for op in log.micro_ops if op.call_index < k)
            all_inos = frozenset(op.inode for op in log.micro_ops if op.call_index < k and op.inode is not None)
            return frozenset(), all_ids, all_inos

        m1 = check_property(log_s3, "relaxed", obs_s3, ck_s3, torn=False, pruner=_prune_all)
        self.assertNotEqual(m1.status, real_v.status)

        # Mutant 2: prune inodes reachable from an observed name (flips S5 SAFE -> FAIL).
        s5 = next(s for s in golden["savers"] if s["id"] == "S5")
        log_s5 = load_oplog(s5["oplog"])
        obs_s5 = s5["observes"]
        ck_s5 = lambda img, ack: gallery_checkers.check_image(s5["checker"], img, ack, ABSENT)[0]
        real_s5 = check_property(log_s5, "relaxed", obs_s5, ck_s5, torn=False, pruner=classify_pruning)
        self.assertEqual(real_s5.status, "PASS-exhaustive")

        def _prune_reachable(log, k, observes, *, has_recovery=False):
            reachable, prunable, tainted = classify_pruning(log, k, observes, has_recovery=has_recovery)
            bad = frozenset(
                op.op_id
                for op in log.micro_ops
                if op.call_index < k and op.kind in ("W", "S") and op.inode in reachable
            )
            return reachable, prunable | bad, tainted | reachable

        m2 = check_property(log_s5, "relaxed", obs_s5, ck_s5, torn=False, pruner=_prune_reachable)
        self.assertNotEqual(m2.status, real_s5.status)

        # Mutant 3: ignore taint (returns empty tainted_inodes).
        def _ignore_taint(log, k, observes, *, has_recovery=False):
            reachable, prunable, _ = classify_pruning(log, k, observes, has_recovery=has_recovery)
            return reachable, prunable, frozenset()

        # Verify mutant 3 hides taint that classify_pruning reports when bak is unobserved.
        s6 = next(s for s in golden["savers"] if s["id"] == "S6")
        log_s6 = load_oplog(s6["oplog"])
        _, _, real_tainted = classify_pruning(log_s6, 1, ["d/other"])
        _, _, mutant_tainted = _ignore_taint(log_s6, 1, ["d/other"])
        self.assertTrue(real_tainted)
        self.assertFalse(mutant_tainted)

    def test_B_fallback_load_expands_observes_and_matches_unpruned(self):
        """A load falling back to .bak triggers expansion and matches observes=None verdict."""
        old = {"k": 1}
        new = {"k": 2}
        rep_pruned = check_saver(_save_s1_with_bak, _load_with_bak_fallback, old, new)
        self.assertIn("observation: expanded to include data/state.json.bak", rep_pruned.text)

        def _run_main(root):
            dirpath = os.path.join(root, "data")
            _save_s1_with_bak(os.path.join(dirpath, "state.json"), new)
            from blackoutpy import ack

            ack("new")

        recorded = run_recorded(
            _run_main,
            dirs=("data",),
            files={"data/state.json": json.dumps(old).encode("utf-8")},
        )
        unpruned = explore_properties(
            recorded,
            {
                "ATOMICITY": lambda r, _a: _load_with_bak_fallback(os.path.join(r, "data", "state.json")) in (old, new),
                "DURABILITY": lambda r, a: ("new" not in a) or _load_with_bak_fallback(os.path.join(r, "data", "state.json")) == new,
            },
            observes=None,
        )
        self.assertEqual(rep_pruned.verdicts["ATOMICITY"].text, unpruned.verdicts["ATOMICITY"].text)
        self.assertEqual(rep_pruned.verdicts["DURABILITY"].text, unpruned.verdicts["DURABILITY"].text)

    def test_C_listing_only_load_does_not_expand(self):
        """A load that calls os.listdir expands nothing and keeps exhaustive SAFE."""
        def _listing_load(path):
            _ = os.listdir(os.path.dirname(path))
            return _load_json(path)

        rep = check_saver(_save_s5_with_unrelated_log, _listing_load, {"k": 1}, {"k": 2})
        self.assertNotIn("observation:", rep.text)
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "SAFE")

    def test_D_large_200kb_payload_and_unrelated_log_pruning(self):
        """200 KB S5 SAFE, 200 KB S3 UNSAFE; 50 unrelated appends exhaustive only with pruning."""
        big_old = {"blob": "a" * 200_000}
        big_new = {"blob": "b" * 200_000}

        rep_s5 = check_saver(_save_s5_payload, _load_json, big_old, big_new)
        self.assertEqual(rep_s5.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep_s5.verdicts["DURABILITY"].text, "SAFE")

        rep_s3 = check_saver(_save_s3_payload, _load_json, big_old, big_new)
        self.assertEqual(rep_s3.exit_code, 1)
        self.assertEqual(rep_s3.verdicts["DURABILITY"].text, "UNSAFE")

        rep_pruned = check_saver(_save_s5_with_unrelated_log, _load_json, {"k": 1}, {"k": 2})
        self.assertEqual(rep_pruned.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep_pruned.verdicts["DURABILITY"].text, "SAFE")

        def _work(root):
            _save_s5_with_unrelated_log(os.path.join(root, "data", "state.json"), {"k": 2})

        res_unpruned = explore(
            _work,
            lambda r, _a: _load_json(os.path.join(r, "data", "state.json")) in ({"k": 1}, {"k": 2}),
            setup={"dirs": ["data"], "files": {"data/state.json": b'{"k": 1}'}},
            model="relaxed",
            observes=None,
            max_states=64,
        )
        verdict = res_unpruned.verdicts["CHECK"]
        self.assertGreater(verdict.total_world_count, 16384)
        self.assertIn("NO FAILURE FOUND", verdict.text)
        self.assertIn("(not a proof)", verdict.text)

    def test_E_non_convergence_exits_2_with_exact_message(self):
        """A load reading a fresh dynamic path each round fails convergence with exit 2."""
        counter = [0]

        def _work(root):
            dirpath = os.path.join(root, "data")
            _save_s5_payload(os.path.join(dirpath, "state.json"), {"k": 2})

        def _dynamic_check(root, _acked):
            counter[0] += 1
            extra = os.path.join(root, "data", f"dyn_{counter[0]}")
            try:
                with open(extra, "rb") as fh:
                    fh.read()
            except FileNotFoundError:
                pass
            return True

        with self.assertRaises(UsageError) as ctx:
            explore(
                _work,
                _dynamic_check,
                setup={"dirs": ["data"], "files": {"data/state.json": b'{"k": 1}'}},
                observes=["data/state.json"],
            )
        self.assertEqual(ctx.exception.exit_code, 2)
        self.assertIn("the check reads files Blackoutpy cannot predict", str(ctx.exception))
        self.assertIn("observes=[...]", str(ctx.exception))

    def test_ntpath_mapping_uses_virtual_root(self):
        """Read-trap path normalization works identically for Windows paths via ntpath."""
        win_root = r"Z:\__blackoutpy__\root"
        self.assertEqual(
            map_path(r"z:\__blackoutpy__\root\data\state.json.bak", win_root, path_mod=ntpath),
            "data/state.json.bak",
        )
        # Ensure current platform VIRTUAL_ROOT maps cleanly with os.path.
        self.assertEqual(
            map_path(os.path.join(VIRTUAL_ROOT, "data", "state.json"), VIRTUAL_ROOT),
            "data/state.json",
        )


if __name__ == "__main__":
    unittest.main()
