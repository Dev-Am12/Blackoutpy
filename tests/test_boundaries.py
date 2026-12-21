"""Boundary tests verifying every hard cap accepts LIMIT and refuses/switches at LIMIT + 1."""

import importlib
import os
import unittest
from unittest import mock

import blackoutpy.barriers as barriers
import blackoutpy.cli as cli
import blackoutpy.enumerate as prod_enum
import blackoutpy.saver as saver
import blackoutpy.vfs as vfs_mod

explore = importlib.import_module("blackoutpy.explore")
replay = importlib.import_module("blackoutpy.replay")
from blackoutpy.errors import UsageError
from blackoutpy.model import load_oplog
from blackoutpy.session import VIRTUAL_ROOT, RecordedRun
from blackoutpy.vfs import Vfs, VfsUnsupportedError


def _make_barrier_run(num_fsyncs):
    """Build a RecordedRun with num_fsyncs redundant fsync calls on data/tmp."""
    calls = [
        {"call": "create", "path": "data/tmp", "inode": 2},
        {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "41"}},
    ]
    sites = [None, None]
    for idx in range(num_fsyncs):
        calls.append({"call": "fsync", "inode": 2})
        sites.append(("s.py", 10 + idx, "save"))
    calls.extend([
        {"call": "rename", "src": "data/tmp", "dst": "data/state.json"},
        {"call": "fsyncdir", "path": "data"},
        {"call": "ack", "token": "new"},
    ])
    sites.extend([None, ("s.py", 90, "save"), None])
    oplog = {
        "setup": {"dirs": ["data"], "files": {"data/state.json": {"hex": "40"}}},
        "calls": calls,
    }
    vfs = Vfs(dirs=("data",), files={"data/state.json": b"@"})
    return RecordedRun(oplog=oplog, root=VIRTUAL_ROOT, vfs=vfs, calls=calls, sites=tuple(sites))


class BoundaryTests(unittest.TestCase):
    """Verify exact LIMIT vs LIMIT + 1 behaviour for every hard cap."""

    def test_exhaustive_limit_boundary(self):
        """Patch EXHAUSTIVE_LIMIT to 4 (real limit is slow): 4 worlds exhaustive, 5 sampled."""
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "00000000"}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": i, "data": {"hex": "01"}}
                for i in range(4)
            ],
        }
        log = load_oplog(raw)
        with mock.patch.object(prod_enum, "EXHAUSTIVE_LIMIT", 4):
            res_at = prod_enum.enumerate_crash_point(log, 3, "strict", ["d/f"], torn=False)
            self.assertEqual(res_at.world_count, 4)
            self.assertEqual(res_at.search_label, "exhaustive")

            res_over = prod_enum.enumerate_crash_point(log, 4, "strict", ["d/f"], torn=False)
            self.assertEqual(res_over.world_count, 5)
            self.assertTrue(res_over.search_label.startswith("sampled "))

    def test_max_file_size_boundary(self):
        """Patch MAX_FILE_SIZE to 16 (real 64 MiB is slow): 16 accepted, 17 refused."""
        with (
            mock.patch.object(vfs_mod, "MAX_FILE_SIZE", 16),
            mock.patch.object(saver, "MAX_FILE_SIZE", 16),
            mock.patch.object(cli, "MAX_FILE_SIZE", 16),
        ):
            disk = Vfs(dirs=("data",), files={"data/f": b""})
            self.assertEqual(disk.write(1, 0, b"a" * 16), 16)
            with self.assertRaises(VfsUnsupportedError):
                disk.write(1, 0, b"a" * 17)
            disk.truncate(1, 16)
            with self.assertRaises(VfsUnsupportedError):
                disk.truncate(1, 17)
            saver.normalize_setup_files({"ok.bin": b"x" * 16})
            with self.assertRaises(UsageError):
                saver.normalize_setup_files({"big.bin": b"x" * 17})

    def test_max_total_written_boundary(self):
        """Patch MAX_TOTAL_WRITTEN to 16 (real 16 MiB is slow): 16 accepted, 17 refused."""
        with (
            mock.patch.object(vfs_mod, "MAX_TOTAL_WRITTEN", 16),
            mock.patch.object(saver, "MAX_TOTAL_WRITTEN", 16),
        ):
            disk = Vfs(dirs=("data",), files={"data/f": b""})
            disk.write(1, 0, b"a" * 8)
            disk.write(1, 0, b"b" * 8)
            with self.assertRaises(VfsUnsupportedError):
                disk.write(1, 0, b"c")
            saver.normalize_setup_files({"a.bin": b"x" * 8, "b.bin": b"y" * 8})
            with self.assertRaises(UsageError):
                saver.normalize_setup_files({"a.bin": b"x" * 8, "b.bin": b"y" * 9})

    def test_max_recorded_calls_boundary(self):
        """Patch MAX_RECORDED_CALLS to 5 (real 100,000 is slow): 5 accepted, 6th refused."""
        with mock.patch.object(vfs_mod, "MAX_RECORDED_CALLS", 5):
            disk = Vfs(dirs=("data",), files={"data/f": b"a"})
            for _ in range(5):
                disk.fsync(1)
            self.assertEqual(len(disk.oplog()["calls"]), 5)
            with self.assertRaises(VfsUnsupportedError):
                disk.fsync(1)

    def test_max_barriers_boundary(self):
        """Patch MAX_BARRIERS to 3 (real 40 is slow): 3 accepted, 4 truncated."""
        def _atom(root, _acked):
            with open(os.path.join(root, "data", "state.json"), "rb") as fh:
                return fh.read() in (b"@", b"A")

        with mock.patch.object(barriers, "MAX_BARRIERS", 3):
            at_limit = barriers.barrier_report(_make_barrier_run(2), {"ATOMICITY": _atom})
            self.assertFalse(at_limit["truncated"])
            self.assertEqual(at_limit["total_barriers"], 3)
            self.assertEqual(at_limit["tested_barriers"], 3)

            over = barriers.barrier_report(_make_barrier_run(3), {"ATOMICITY": _atom})
            self.assertTrue(over["truncated"])
            self.assertEqual(over["total_barriers"], 4)
            self.assertEqual(over["tested_barriers"], 3)
            self.assertIn("barriers:   tested first 3 of 4 barriers", over["lines"])

    def test_max_pairs_boundary(self):
        """Patch MAX_PAIRS to 3 (real 10 is slow): 3 pairs accepted, 6 pairs truncated."""
        def _atom(root, _acked):
            with open(os.path.join(root, "data", "state.json"), "rb") as fh:
                return fh.read() in (b"@", b"A")

        with mock.patch.object(barriers, "MAX_PAIRS", 3):
            # 2 fsync + 1 fsyncdir = 3 redundant -> C(3, 2) = 3 pairs.
            at_limit = barriers.barrier_report(_make_barrier_run(2), {"ATOMICITY": _atom})
            self.assertEqual(at_limit["total_pairs"], 3)
            self.assertFalse(at_limit["pairs_truncated"])

            # 3 fsync + 1 fsyncdir = 4 redundant -> C(4, 2) = 6 pairs.
            over = barriers.barrier_report(_make_barrier_run(3), {"ATOMICITY": _atom})
            self.assertEqual(over["total_pairs"], 6)
            self.assertTrue(over["pairs_truncated"])
            self.assertIn("barriers:   tested first 3 of 6 redundant barrier pairs", over["lines"])

    def test_max_expansion_rounds_boundary(self):
        """Patch MAX_EXPANSION_ROUNDS to 2 (real limit is 3): 2 rounds pass, 3rd fails."""
        oplog = {
            "setup": {
                "dirs": ["d"],
                "files": {
                    "d/f": {"hex": "41"},
                    "d/p1": {"hex": "31"},
                    "d/p2": {"hex": "32"},
                    "d/p3": {"hex": "33"},
                },
            },
            # Single constant image per round so _check runs once per expansion round.
            "calls": [{"call": "fsync", "inode": 1}],
        }
        rec = RecordedRun(oplog=oplog, root=VIRTUAL_ROOT, vfs=Vfs(dirs=("d",)), calls=oplog["calls"])

        def _make_chain_check(depth):
            state = {"round": 0}

            def _check(root, _acked):
                with open(os.path.join(root, "d", "f"), "rb") as fh:
                    fh.read()
                state["round"] += 1
                upto = min(state["round"], depth)
                for idx in range(1, upto + 1):
                    with open(os.path.join(root, "d", f"p{idx}"), "rb") as fh:
                        fh.read()
                return True

            return _check

        with mock.patch.object(explore, "MAX_EXPANSION_ROUNDS", 2):
            res_ok = explore.explore_properties(
                rec, {"CHECK": _make_chain_check(2)}, observes=["d/f"],
            )
            self.assertEqual(res_ok.expanded_observes, ("d/p1", "d/p2"))

            with self.assertRaises(UsageError) as ctx:
                explore.explore_properties(
                    rec, {"CHECK": _make_chain_check(3)}, observes=["d/f"],
                )
            self.assertIn("d/p3", str(ctx.exception))

    def test_max_replay_candidates_boundary(self):
        """Patch MAX_REPLAY_CANDIDATES to 8 (real 65,536 is slow): 8 accepted, 9 refused."""
        # Three 1024-byte writes -> 2**3 = 8 choices; two 1536-byte writes -> 3**2 = 9 choices.
        raw_8 = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "00" * 3072}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": i * 1024, "data": {"hex": "11" * 1024}}
                for i in range(3)
            ],
        }
        raw_9 = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "00" * 3072}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": i * 1536, "data": {"hex": "11" * 1536}}
                for i in range(2)
            ],
        }
        log_8 = load_oplog(raw_8)
        log_9 = load_oplog(raw_9)
        with mock.patch.object(replay, "MAX_REPLAY_CANDIDATES", 8):
            cands_8 = replay._candidate_worlds(log_8, 3, "relaxed", True, [0, 1, 2])  # noqa: SLF001
            self.assertEqual(len(cands_8), 8)
            with self.assertRaises(UsageError) as ctx:
                replay._candidate_worlds(log_9, 2, "relaxed", True, [0, 1])  # noqa: SLF001
            self.assertIn("too many torn-write combinations", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
